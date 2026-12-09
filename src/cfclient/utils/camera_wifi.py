#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
#     ||          ____  _ __
#  +------+      / __ )(_) /_______________ _____  ___
#  | 0xBC |     / __  / / __/ ___/ ___/ __ `/_  / / _ \
#  +------+    / /_/ / / /_/ /__/ /  / /_/ / / /_/  __/
#   ||  ||    /_____/_/\__/\___/_/   \__,_/ /___/\___/
#
#  Copyright (C) 2011-2026 Bitcraze AB
#
#  Crazyflie Nano Quadcopter Client
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.

#  You should have received a copy of the GNU General Public License along with
#  this program; if not, write to the Free Software Foundation, Inc.,
#  51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.


"""
The Wifi of the camera deck: scanning for networks, joining one or making one, leaving it, what state it is in, and
remembering the network in the Crazyflie.

This is the layer between the UI and cf.wifi of cflib, which does the exchange with the deck. It turns what comes
back into what the UI shows (text instead of bytes, messages for the user instead of exceptions), and has no Qt in it.
The calls block, so a UI has to make them from a thread of its own.

The deck serves two contracts, bitcraze.wifi (the link: station or access point, name, password, scan, state) and
bitcraze.network (the address: DHCP client, static or DHCP server). Both can only be changed over USB, the Crazyflie
refuses the radio, see the API Service contracts of the firmware docs. cf.wifi does the station with an address from
DHCP, the rest is set here on the contracts of the Crazyflie (cf.apiservice.contract) and applied by cf.wifi's connect.

The deck keeps nothing: a network is gone when it is powered off. A network can be remembered in the Crazyflie, in a
script of its own (WIFI_SCRIPT, with the password as a secret step) that the Crazyflie runs each time the deck comes
up. That is written over USB too.
"""

import ipaddress
import logging
from collections import namedtuple

from cfclient.utils.camera_deck import (ENDPOINT_PATH, WIFI_SCRIPT, CameraDeckError, _translate)

__author__ = 'Bitcraze AB'
__all__ = ['CameraWifi', 'AccessPoint', 'WifiStatus', 'NetworkSetup', 'StaticAddress', 'Remembered', 'security_name',
           'WIFI_API_AVAILABLE', 'JOIN_TIMEOUT', 'SCAN_TIMEOUT', 'AP_ADDRESS', 'AP_PREFIX_LENGTH', 'station',
           'access_point', 'steps_of']

logger = logging.getLogger(__name__)

try:
    from cflib.crazyflie.apiservice import ApiserviceError, ApiserviceErrorCode, EndpointError, ValueType
    from cflib.crazyflie.apiservice import AmbiguousContractError, ContractNotFoundError
    from cflib.crazyflie.wifi import (NETWORK_CONTRACT, WIFI_CONTRACT, WifiConnectError, WifiError, WifiFailReason,
                                      WifiNotAvailableError, WifiScanError, WifiState)
    WIFI_API_AVAILABLE = True
except ImportError:
    # A cflib without cf.wifi: the Wifi of the deck cannot be set up from here, nothing else is affected
    WIFI_API_AVAILABLE = False
    WifiConnectError = WifiError = WifiNotAvailableError = WifiScanError = Exception
    ApiserviceError = EndpointError = AmbiguousContractError = ContractNotFoundError = Exception
    WifiFailReason = WifiState = ApiserviceErrorCode = ValueType = None
    NETWORK_CONTRACT = WIFI_CONTRACT = ''

SCAN_TIMEOUT = 15.0
JOIN_TIMEOUT = 30.0

# The values of the contracts: the link mode, and how the deck gets its address
MODE_STATION = 0
MODE_ACCESS_POINT = 1
IPV4_AUTO = 1
IPV4_STATIC = 2
IPV4_SERVER = 3
# The network of the deck when it is an access point: its own address, and it hands out the rest
AP_ADDRESS = '192.168.4.1'
AP_PREFIX_LENGTH = 24

SECURITY_NAMES = {0: 'open', 1: 'WEP', 2: 'WPA-PSK', 3: 'WPA2-PSK', 4: 'WPA/WPA2-PSK', 5: 'WPA-Enterprise',
                  6: 'WPA3-SAE', 7: 'WPA2/WPA3', 0xff: 'unknown'}
# Why a join failed, as the user is told. Never with the password in it.
FAIL_MESSAGES = {
    'AP_NOT_FOUND': 'The network was not found. Is it in range, and is the name right?',
    'AUTHENTICATION_FAILED': 'The network did not accept the password.',
    'AP_START_FAILED': 'The camera deck could not start its network. Try another channel.',
    'OTHER': 'The camera deck could not join the network.',
}
NO_ADDRESS_MESSAGE = ('The camera deck joined the network but did not get an address in time. Does the network have '
                      'a DHCP server?')
NO_NETWORK_MESSAGE = 'The camera deck did not start its network in time.'
SCAN_WHILE_AP_MESSAGE = 'The camera deck cannot scan while it runs its own network. Disconnect it first.'

# state is 'disconnected', 'connecting', 'connected' (joined or the access point runs, no address yet), 'got_ip' or
# 'failed' (the deck keeps trying to join). ssid is the name of the network the deck was told to join or to make, or ''
# for none, and ip, netmask, gateway and dns are text. mode is 'station' or 'access_point', reason says why it
# failed.
WifiStatus = namedtuple('WifiStatus', 'state ssid ip netmask gateway dns mode reason', defaults=('station', ''))
AccessPoint = namedtuple('AccessPoint', 'ssid rssi channel security bssid')
# The address the deck is told to have in a network it joins: all text, the netmask like 255.255.255.0, and the gateway
# and the DNS server '' for none
StaticAddress = namedtuple('StaticAddress', 'address netmask gateway dns')
# What the deck is set up with. access_point makes its own network on channel, and is the DHCP server of it, else the
# deck joins ssid, with the address of static or from DHCP when that is None.
NetworkSetup = namedtuple('NetworkSetup', 'ssid password access_point channel static',
                          defaults=(False, None, None))
# The network that is remembered in the Crazyflie
Remembered = namedtuple('Remembered', 'ssid access_point')

NO_ADDRESS = '0.0.0.0'


def station(ssid, password, static=None):
    """The setup to join a network"""
    return NetworkSetup(ssid, password, False, None, static)


def access_point(ssid, password, channel):
    """The setup to make a network, open when the password is empty"""
    return NetworkSetup(ssid, password, True, channel, None)


def security_name(code):
    return SECURITY_NAMES.get(code, 'unknown (%d)' % code)


def _state_name(state):
    return state.name.lower() if hasattr(state, 'name') else 'unknown'


def _fail_message(reason):
    return FAIL_MESSAGES.get(getattr(reason, 'name', ''), FAIL_MESSAGES['OTHER'])


def _address(text):
    """An IPv4 address of the contract, 4 bytes, from text where '' is none"""
    return ipaddress.IPv4Address(text or NO_ADDRESS).packed


def prefix_length(netmask):
    """The length of the prefix of a netmask like 255.255.255.0"""
    return ipaddress.IPv4Network('0.0.0.0/%s' % netmask).prefixlen


def steps_of(setup):
    """The steps that set up the deck, as (contract, path, value, value type, secret) in the order they are made in. The
    paths are relative to the namespace of the contract, which the Crazyflie says. Everything is set, so that nothing
    of an earlier setup is left."""
    if setup.access_point:
        steps = [('wifi', 'mode', MODE_ACCESS_POINT, ValueType.U8, False)]
    else:
        steps = [('wifi', 'mode', MODE_STATION, ValueType.U8, False)]
    ssid = setup.ssid.encode('utf-8') if isinstance(setup.ssid, str) else bytes(setup.ssid)
    steps.append(('wifi', 'ssid', ssid, ValueType.BYTES, False))
    steps.append(('wifi', 'password', setup.password or '', ValueType.STRING, True))
    if setup.access_point:
        steps.append(('wifi', 'ap_channel', int(setup.channel), ValueType.U8, False))
        static = StaticAddress(AP_ADDRESS, '', '', '')
        prefix, mode = AP_PREFIX_LENGTH, IPV4_SERVER
    elif setup.static is not None:
        static = setup.static
        prefix, mode = prefix_length(static.netmask), IPV4_STATIC
    else:
        steps.append(('network', 'ipv4.mode', IPV4_AUTO, ValueType.U8, False))
        return steps
    steps += [('network', 'ipv4.mode', mode, ValueType.U8, False),
              ('network', 'ipv4.static_address', _address(static.address), ValueType.BYTES, False),
              ('network', 'ipv4.static_prefix_len', prefix, ValueType.U8, False),
              ('network', 'ipv4.static_gateway', _address(static.gateway), ValueType.BYTES, False),
              ('network', 'ipv4.static_dns', _address(static.dns), ValueType.BYTES, False)]
    return steps


class Contracts:
    """The contracts of the Wifi of the deck on a Crazyflie, and its storage. They are looked up each time, as they are
    only valid for the connection they were found on, and cflib keeps the lookup."""

    def __init__(self, crazyflie):
        self._cf = crazyflie

    @property
    def wifi(self):
        return self._cf.apiservice.contract(WIFI_CONTRACT)

    @property
    def network(self):
        return self.wifi.endpoint.contract(NETWORK_CONTRACT)

    @property
    def storage(self):
        return self._cf.apiservice.storage


class CameraWifi:
    """wifi is cf.wifi of cflib, contracts has the wifi and network contracts of the deck and the storage of the
    Crazyflie (Contracts)"""

    # The name of the network that a join is going on for, None when there is none. While a join goes on the state the
    # deck reports jumps between the states of the attempt, so what the UI shows follows this instead. It is kept for
    # the class, as the dialog that joins and the tab that shows it have a CameraWifi each.
    joining = None

    def __init__(self, wifi, contracts=None):
        self._wifi = wifi
        self._contracts = contracts

    @classmethod
    def from_crazyflie(cls, cf):
        """The Wifi of the deck of a connected Crazyflie, None if cflib or the firmware has none"""
        wifi = getattr(cf, 'wifi', None)
        if wifi is None or not WIFI_API_AVAILABLE:
            return None
        return cls(wifi, Contracts(cf))

    def scan(self, timeout=SCAN_TIMEOUT):
        """The networks the deck finds, as AccessPoint, the strongest first. Blocks for the seconds of the scan.
        Raises CameraDeckError."""
        try:
            found = self._wifi.scan(timeout=timeout)
        except EndpointError as e:
            if getattr(e, 'code', None) == ApiserviceErrorCode.COMMAND_REJECTED:
                raise CameraDeckError('busy', SCAN_WHILE_AP_MESSAGE)
            raise self._error(e, 'The scan failed')
        except Exception as e:
            raise self._error(e, 'The scan failed')
        return [AccessPoint(ap.ssid.decode('utf-8', errors='replace'), ap.rssi, ap.channel, int(ap.auth), ap.bssid)
                for ap in found]

    def join(self, ssid, password, static=None, timeout=JOIN_TIMEOUT):
        """Tell the deck the network and join it, with the address of static (a StaticAddress) or from DHCP. Returns
        the WifiStatus when it has an address. Blocks, for up to the timeout. Raises CameraDeckError with a message
        that does not contain the password."""
        return self.start(station(ssid, password, static), timeout)

    def create(self, ssid, password, channel, timeout=JOIN_TIMEOUT):
        """Make the network of the deck, open with an empty password, and give out the addresses of it. Returns the
        WifiStatus when it runs. Raises CameraDeckError."""
        return self.start(access_point(ssid, password, channel), timeout)

    def start(self, setup, timeout=JOIN_TIMEOUT):
        """Set the deck up with a NetworkSetup and bring the network up"""
        CameraWifi.joining = setup.ssid
        try:
            self._apply(setup)
            self._wifi.connect(timeout=timeout)
        except WifiConnectError as e:
            self._stop_retrying()
            raise self._error(e, 'The camera deck could not join the network')
        except Exception as e:
            if isinstance(e, TimeoutError) and not isinstance(e, ApiserviceError):
                raise CameraDeckError('timeout', NO_NETWORK_MESSAGE if setup.access_point else NO_ADDRESS_MESSAGE)
            raise self._error(e, 'The camera deck could not join the network')
        finally:
            CameraWifi.joining = None
        return self.status()

    def _apply(self, setup):
        """Stage the settings of a setup on the deck, connect applies them"""
        try:
            bindings = {'wifi': self._contracts.wifi, 'network': self._contracts.network}
            for contract, path, value, value_type, _ in steps_of(setup):
                bindings[contract].set(path, value, value_type)
        except (ValueError, TypeError) as e:
            raise CameraDeckError('rejected', 'The network settings are not valid: %s' % e)

    def leave(self):
        """Make the deck leave the network, it does not rejoin it. Raises CameraDeckError."""
        try:
            self._wifi.disconnect()
        except Exception as e:
            raise self._error(e, 'The camera deck could not leave the network')

    def _stop_retrying(self):
        """After a join that failed the deck keeps trying, for ever with a wrong password, so tell it to stop"""
        try:
            self._wifi.disconnect()
        except Exception:
            logger.warning('Could not stop the camera deck from retrying the network', exc_info=True)

    def status(self):
        """What the deck's Wifi is doing, a WifiStatus. Raises CameraDeckError."""
        try:
            state = self._wifi.state()
            wifi = self._contracts.wifi if self._contracts is not None else None
            ssid = self._ssid(wifi)
            mode = 'access_point' if wifi is not None and wifi.get('mode') == MODE_ACCESS_POINT else 'station'
            reason = ''
            if state == getattr(WifiState, 'FAILED', None) and wifi is not None:
                reason = _fail_message(_fail_reason(wifi.get('fail_reason')))
            if state != getattr(WifiState, 'CONNECTED', None):
                return WifiStatus(_state_name(state), ssid, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, mode,
                                  reason)
            info = self._wifi.ip_info()
        except Exception as e:
            raise self._error(e, 'Could not read the Wifi of the camera deck')
        address = [str(part) for part in info]
        # The link is up first, and the deck has an address a moment after
        return WifiStatus('connected' if address[0] == NO_ADDRESS else 'got_ip', ssid, *address, mode, reason)

    def _ssid(self, wifi):
        if wifi is None:
            return ''
        try:
            return bytes(wifi.get('ssid')).decode('utf-8', errors='replace')
        except Exception:
            logger.debug('Could not read the name of the network', exc_info=True)
            return ''

    # ---- remembering the network in the Crazyflie

    def remember(self, setup):
        """Remember the setup in the Crazyflie, which sets the deck up again each time it comes up. The password is a
        secret step. Written over USB only. Raises CameraDeckError."""
        from cfclient.utils.camera_settings_store import _store_call
        try:
            bindings = {'wifi': self._contracts.wifi, 'network': self._contracts.network}
            storage = self._contracts.storage
            endpoint = bindings['wifi'].endpoint
            script = _store_call(storage.stored, endpoint, WIFI_SCRIPT)
            for contract, path, value, value_type, secret in steps_of(setup):
                script.set(bindings[contract].path(path), value, value_type, secret=secret)
            script.cmd(bindings['wifi'].path('connect'))
            _store_call(script.commit)
        except (ValueError, TypeError) as e:
            raise CameraDeckError('rejected', 'The network settings are not valid: %s' % e)
        except Exception as e:
            raise self._error(e, 'The network could not be remembered')

    def forget(self):
        """Delete the remembered network. The deck stays on the network it is on until it is switched off."""
        from cfclient.utils.camera_settings_store import _store_call
        try:
            _store_call(self._contracts.storage.delete, ENDPOINT_PATH, WIFI_SCRIPT)
        except Exception as e:
            raise self._error(e, 'The network could not be forgotten')

    def remembered(self):
        """The network that is remembered in the Crazyflie, a Remembered, or None. Works over any link, the password is
        never given back."""
        from cfclient.utils.camera_settings_store import _store_call
        try:
            wifi = self._contracts.wifi
            steps = _store_call(self._contracts.storage.read, ENDPOINT_PATH, WIFI_SCRIPT)
            by_path = {step.path: step.value for step in steps}
            ssid = by_path.get(wifi.path('ssid'))
            if ssid is None:
                return None
            return Remembered(bytes(ssid).decode('utf-8', errors='replace'),
                              by_path.get(wifi.path('mode')) == MODE_ACCESS_POINT)
        except Exception as e:
            raise self._error(e, 'Could not look for a remembered network')

    @staticmethod
    def _error(error, fallback):
        """What went wrong, as a CameraDeckError for the user"""
        if isinstance(error, CameraDeckError):
            return error
        if isinstance(error, WifiConnectError) and WifiConnectError is not Exception:
            return CameraDeckError('rejected', _fail_message(getattr(error, 'reason', None)))
        if isinstance(error, (WifiNotAvailableError, ContractNotFoundError, AmbiguousContractError)) \
                and WifiNotAvailableError is not Exception:
            return CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
        if isinstance(error, TimeoutError) and not isinstance(error, ApiserviceError):
            return CameraDeckError('timeout', 'The camera deck did not answer in time')
        if isinstance(error, WifiError) and WifiError is not Exception:
            return CameraDeckError('error', fallback)
        translated = _translate(error)
        if translated.kind == 'error':
            logger.warning('%s: %s', fallback, error)
            return CameraDeckError('error', fallback)
        return translated


def _fail_reason(value):
    try:
        return WifiFailReason(value)
    except (ValueError, TypeError):
        return value
