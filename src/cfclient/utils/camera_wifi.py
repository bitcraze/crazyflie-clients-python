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

from cfclient.utils.camera_deck import (NO_ANSWER_MESSAGE, WIFI_SCRIPT, CameraDeckError, _translate,
                                        no_answer)
from cfclient.utils.radio_wifi_channels import WifiChannel

__author__ = 'Bitcraze AB'
__all__ = ['CameraWifi', 'AccessPoint', 'WifiStatus', 'NetworkSetup', 'StaticAddress', 'Remembered', 'security_name',
           'WIFI_API_AVAILABLE', 'JOIN_TIMEOUT', 'SCAN_TIMEOUT', 'AP_ADDRESS', 'AP_PREFIX_LENGTH', 'station',
           'access_point', 'steps_of', 'COUNTRIES', 'DEFAULT_COUNTRY', 'country_name', 'country_channels',
           'ap_channels']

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
    # The deck only looks for a network that takes what it has: a secured one without a password, or an open one with
    # a password, is not found either
    'AP_NOT_FOUND': ('The network was not found. Is it switched on and in range, and are the name and the password '
                     'right? A network with a password is not found without one, and an open network not with one.'),
    'AUTHENTICATION_FAILED': 'The network did not accept the password.',
    'AP_START_FAILED': 'The camera deck could not start its network. Try another channel.',
    'OTHER': 'The camera deck could not join the network.',
    'LOST': 'The camera deck lost the network. It tries to join it again.',
}
# Why the deck cannot join again a network it had joined and lost. The name and the password were right then, so it is
# the network to check. The other reasons get the one of LOST.
LOST_MESSAGES = {
    'AP_NOT_FOUND': ('The camera deck lost the network and does not find it again. Is the network switched on and in '
                     'range? The camera deck keeps looking for it.'),
    'AUTHENTICATION_FAILED': ('The camera deck lost the network, and the network no longer accepts the password. Was '
                              'the password of the network changed?'),
}
NO_ADDRESS_MESSAGE = ('The camera deck joined the network but did not get an address in time. Does the network have '
                      'a DHCP server?')
NO_NETWORK_MESSAGE = 'The camera deck did not start its network in time.'
SCAN_WHILE_AP_MESSAGE = 'The camera deck cannot scan while it runs its own network. Disconnect it first.'
SCAN_ON_NETWORK_MESSAGE = ('The camera deck is on a network, or joining one. Disconnect it first: a scan then can make '
                           'it stop answering.')
COUNTRY_REJECTED_MESSAGE = 'The camera deck does not know the country %s.'

# The countries the deck takes for the country setting of bitcraze.wifi 1.0, with the Wifi channels it may use there,
# from the contract in the firmware docs (docs/functional-areas/apiservice-contracts/wifi.md). The country decides the
# channels the deck scans, joins a network on and makes its own network on. WW, the default, is the channels allowed
# everywhere, and leaves out 12 and 13 in most countries. A later version may add codes: one that is not here is shown
# as it is.
DEFAULT_COUNTRY = 'WW'
_EU_CHANNELS = tuple(range(1, 14))
_US_CHANNELS = tuple(range(1, 12))
COUNTRIES = {
    'AT': ('Austria', _EU_CHANNELS),
    'AU': ('Australia', _EU_CHANNELS),
    'BE': ('Belgium', _EU_CHANNELS),
    'BG': ('Bulgaria', _EU_CHANNELS),
    'BR': ('Brazil', _EU_CHANNELS),
    'CA': ('Canada', _US_CHANNELS),
    'CH': ('Switzerland', _EU_CHANNELS),
    'CN': ('China', _EU_CHANNELS),
    'CY': ('Cyprus', _EU_CHANNELS),
    'CZ': ('Czechia', _EU_CHANNELS),
    'DE': ('Germany', _EU_CHANNELS),
    'DK': ('Denmark', _EU_CHANNELS),
    'EE': ('Estonia', _EU_CHANNELS),
    'ES': ('Spain', _EU_CHANNELS),
    'EU': ('European Union', _EU_CHANNELS),
    'FI': ('Finland', _EU_CHANNELS),
    'FR': ('France', _EU_CHANNELS),
    'GB': ('United Kingdom', _EU_CHANNELS),
    'GR': ('Greece', _EU_CHANNELS),
    'HR': ('Croatia', _EU_CHANNELS),
    'HU': ('Hungary', _EU_CHANNELS),
    'IE': ('Ireland', _EU_CHANNELS),
    'IN': ('India', _EU_CHANNELS),
    'IT': ('Italy', _EU_CHANNELS),
    'JP': ('Japan', tuple(range(1, 15))),
    'KR': ('South Korea', _EU_CHANNELS),
    'LT': ('Lithuania', _EU_CHANNELS),
    'LU': ('Luxembourg', _EU_CHANNELS),
    'LV': ('Latvia', _EU_CHANNELS),
    'MT': ('Malta', _EU_CHANNELS),
    'NL': ('Netherlands', _EU_CHANNELS),
    'NZ': ('New Zealand', _EU_CHANNELS),
    'PL': ('Poland', _EU_CHANNELS),
    'PT': ('Portugal', _EU_CHANNELS),
    'RO': ('Romania', _EU_CHANNELS),
    'SE': ('Sweden', _EU_CHANNELS),
    'SI': ('Slovenia', _EU_CHANNELS),
    'SK': ('Slovakia', _EU_CHANNELS),
    'TH': ('Thailand', _EU_CHANNELS),
    'TW': ('Taiwan', _US_CHANNELS),
    'US': ('United States', _US_CHANNELS),
    # The doc calls it World
    'WW': ('World-wide', _US_CHANNELS),
}
# The deck's own network stays within these, also where a station may use more (channel 14 in JP)
AP_CHANNEL_MAX = 13

# state is 'disconnected', 'connecting', 'connected' (joined or the access point runs, no address yet), 'got_ip' or
# 'failed' (the deck keeps trying to join). ssid is the name of the network the deck was told to join or to make, or ''
# for none, and ip, netmask, gateway and dns are text. mode is 'station' or 'access_point', reason says why it
# failed, and country is the code of the country the deck is set to, '' when it is not known. channel is the Wifi
# channel the deck is on, and clients the number of devices that have joined its own network, both None when not known
# (or not on a network, or not running its own). channel is a WifiChannel, which also has the width of the channel when
# the deck says. fail is the name of the WifiFailReason, '' for none. It is 'LOST' for a network the deck had joined and
# lost, also when the deck then fails to join it again for another reason, which reason then says.
WifiStatus = namedtuple('WifiStatus', 'state ssid ip netmask gateway dns mode reason country channel clients fail',
                        defaults=('station', '', '', None, None, ''))
# channel is a WifiChannel, with the width of the channel when the deck says
AccessPoint = namedtuple('AccessPoint', 'ssid rssi channel security bssid')
# The address the deck is told to have in a network it joins: all text, the netmask like 255.255.255.0, and the gateway
# and the DNS server '' for none
StaticAddress = namedtuple('StaticAddress', 'address netmask gateway dns')
# What the deck is set up with. access_point makes its own network on channel, and is the DHCP server of it, else the
# deck joins ssid, with the address of static or from DHCP when that is None. country is the code of the country the
# deck is used in, which decides the channels it may use.
NetworkSetup = namedtuple('NetworkSetup', 'ssid password access_point channel static country',
                          defaults=(False, None, None, DEFAULT_COUNTRY))
# The network that is remembered in the Crazyflie, country is '' when the script does not set it
Remembered = namedtuple('Remembered', 'ssid access_point country', defaults=('',))

NO_ADDRESS = '0.0.0.0'


def station(ssid, password, static=None, country=DEFAULT_COUNTRY):
    """The setup to join a network"""
    return NetworkSetup(ssid, password, False, None, static, country)


def access_point(ssid, password, channel, country=DEFAULT_COUNTRY):
    """The setup to make a network, open when the password is empty"""
    return NetworkSetup(ssid, password, True, channel, None, country)


def country_name(code):
    """The name of a country code, the code itself for one that is not known"""
    return COUNTRIES[code][0] if code in COUNTRIES else code


def country_channels(code):
    """The Wifi channels the deck may use in a country, the ones of the world for one that is not known"""
    return list(COUNTRIES.get(code, COUNTRIES[DEFAULT_COUNTRY])[1])


def ap_channels(code):
    """The Wifi channels the deck's own network can be on in a country"""
    return [channel for channel in country_channels(code) if channel <= AP_CHANNEL_MAX]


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
    steps.append(('wifi', 'country', setup.country or DEFAULT_COUNTRY, ValueType.STRING, False))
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
    # If the deck was on a network, and then if it lost it: the deck reports the loss with the fail reason LOST, which a
    # join that fails after it replaces, and from then on only a client that remembers knows the network was lost. Kept
    # for the class, like joining.
    _was_on_network = False
    _lost = False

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

    def scan(self, country=None, timeout=SCAN_TIMEOUT):
        """The networks the deck finds, as AccessPoint, the strongest first. Blocks for the seconds of the scan. The
        deck scans the channels of its country: country, when given, is set first, which the deck takes for the scan
        while it is not on a network. Raises CameraDeckError."""
        # Asked each time, as what a UI showed can be old or not known yet: a scan while the deck is on a network, or
        # joining one, can make it stop answering until it is switched off and on
        try:
            state = self._wifi.state()
        except Exception as e:
            raise self._error(e, 'The scan failed')
        if state != WifiState.DISCONNECTED:
            raise CameraDeckError('busy', SCAN_ON_NETWORK_MESSAGE)
        if country:
            self.set_country(country)
        try:
            found = self._wifi.scan(timeout=timeout)
        except EndpointError as e:
            if getattr(e, 'code', None) == ApiserviceErrorCode.COMMAND_REJECTED:
                raise CameraDeckError('busy', SCAN_WHILE_AP_MESSAGE)
            raise self._error(e, 'The scan failed')
        except Exception as e:
            raise self._error(e, 'The scan failed')
        # A deck from before Dec 17 2026 does not send the width, cflib gives 0 then
        return [AccessPoint(ap.ssid.decode('utf-8', errors='replace'), ap.rssi,
                            WifiChannel(ap.channel, getattr(ap, 'channel_width', 0), getattr(ap, 'center_freq', 0)),
                            int(ap.auth), ap.bssid)
                for ap in found]

    def join(self, ssid, password, static=None, timeout=JOIN_TIMEOUT, country=DEFAULT_COUNTRY):
        """Tell the deck the network and join it, with the address of static (a StaticAddress) or from DHCP. Returns
        the WifiStatus when it has an address. Blocks, for up to the timeout. Raises CameraDeckError with a message
        that does not contain the password."""
        return self.start(station(ssid, password, static, country), timeout)

    def create(self, ssid, password, channel, timeout=JOIN_TIMEOUT, country=DEFAULT_COUNTRY):
        """Make the network of the deck, open with an empty password, and give out the addresses of it. Returns the
        WifiStatus when it runs. Raises CameraDeckError."""
        return self.start(access_point(ssid, password, channel, country), timeout)

    def set_country(self, country):
        """Stage the country on the deck: a scan takes it while the deck is not on a network, a connect applies it.
        Over USB only. Raises CameraDeckError."""
        try:
            self._wifi.set_country(country)
        except EndpointError as e:
            if getattr(e, 'code', None) == ApiserviceErrorCode.INVALID_VALUE:
                raise CameraDeckError('rejected', COUNTRY_REJECTED_MESSAGE % country)
            raise self._error(e, 'The country could not be set')
        except Exception as e:
            raise self._error(e, 'The country could not be set')

    def start(self, setup, timeout=JOIN_TIMEOUT):
        """Set the deck up with a NetworkSetup and bring the network up"""
        CameraWifi.joining = setup.ssid
        # A new network, or the same one again: a failure now is one of the join
        CameraWifi.forget_network_history()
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
        except EndpointError as e:
            if getattr(e, 'code', None) == ApiserviceErrorCode.INVALID_VALUE and setup.country not in COUNTRIES:
                raise CameraDeckError('rejected', COUNTRY_REJECTED_MESSAGE % setup.country)
            raise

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
            country = self._country()
            mode = 'access_point' if wifi is not None and wifi.get('mode') == MODE_ACCESS_POINT else 'station'
            reason = fail = ''
            if state == getattr(WifiState, 'FAILED', None) and wifi is not None:
                fail_reason = _fail_reason(wifi.get('fail_reason'))
                fail = getattr(fail_reason, 'name', '')
                if fail == 'LOST' or CameraWifi._was_on_network:
                    CameraWifi._lost = True
                if CameraWifi._lost:
                    reason = LOST_MESSAGES.get(fail, FAIL_MESSAGES['LOST'])
                    fail = 'LOST'
                else:
                    reason = _fail_message(fail_reason)
            self._remember_network(state)
            if state != getattr(WifiState, 'CONNECTED', None):
                return WifiStatus(_state_name(state), ssid, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, mode,
                                  reason, country, fail=fail)
            info = self._wifi.ip_info()
            channel = self._channel(wifi)
            clients = self._count(wifi, 'ap_clients') if mode == 'access_point' else None
        except Exception as e:
            raise self._error(e, 'Could not read the Wifi of the camera deck')
        address = [str(part) for part in info]
        # The link is up first, and the deck has an address a moment after
        return WifiStatus('connected' if address[0] == NO_ADDRESS else 'got_ip', ssid, *address, mode, reason,
                          country, channel, clients)

    @staticmethod
    def forget_network_history():
        """Forget whether the deck was on a network, for another Crazyflie or deck"""
        CameraWifi._was_on_network = CameraWifi._lost = False

    @staticmethod
    def _remember_network(state):
        """Follow the state of the deck, to know if a failure later is a lost network"""
        if state == getattr(WifiState, 'CONNECTED', None):
            CameraWifi._was_on_network, CameraWifi._lost = True, False
        elif state != getattr(WifiState, 'FAILED', None):
            CameraWifi._was_on_network = CameraWifi._lost = False
        else:
            CameraWifi._was_on_network = False

    @classmethod
    def _channel(cls, wifi):
        """The WifiChannel the deck is on, None when it is on none. The width can change while it is on the network,
        so it is read each time."""
        number = cls._count(wifi, 'channel')      # 0 when not connected
        if not number:
            return None
        # Not in a firmware from before Dec 17 2026, and 0 when the deck does not know
        return WifiChannel(number, cls._count(wifi, 'channel_width') or 0, cls._count(wifi, 'center_freq') or 0)

    @staticmethod
    def _count(wifi, path):
        """A number of the status of the Wifi contract, None when it cannot be read, as for an older firmware"""
        if wifi is None:
            return None
        try:
            value = wifi.get(path)
        except Exception:
            logger.debug('Could not read %s of the camera deck', path, exc_info=True)
            return None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def rssi(self):
        """The signal of the network the deck has joined, in dBm, None when it has joined none (as for its own
        network) or it cannot be read. Works over any link."""
        try:
            dbm = self._contracts.wifi.get('rssi')
        except Exception:
            logger.debug('Could not read the signal of the camera deck', exc_info=True)
            return None
        # 0 when the deck is not on a network
        return dbm if isinstance(dbm, int) and dbm < 0 else None

    def _ssid(self, wifi):
        if wifi is None:
            return ''
        try:
            return bytes(wifi.get('ssid')).decode('utf-8', errors='replace')
        except Exception:
            logger.debug('Could not read the name of the network', exc_info=True)
            return ''

    def _country(self):
        """The country the deck is set to, '' when it is not known, as for a firmware without it"""
        try:
            return str(self._wifi.country()).strip()
        except Exception:
            logger.debug('Could not read the country of the camera deck', exc_info=True)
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
            _store_call(self._contracts.storage.delete, self._contracts.wifi.endpoint.path, WIFI_SCRIPT)
        except Exception as e:
            raise self._error(e, 'The network could not be forgotten')

    def remembered(self):
        """The network that is remembered in the Crazyflie, a Remembered, or None. Works over any link, the password is
        never given back."""
        from cfclient.utils.camera_settings_store import _store_call
        try:
            wifi = self._contracts.wifi
            steps = _store_call(self._contracts.storage.read, wifi.endpoint.path, WIFI_SCRIPT)
            by_path = {step.path: step.value for step in steps}
            ssid = by_path.get(wifi.path('ssid'))
            if ssid is None:
                return None
            return Remembered(bytes(ssid).decode('utf-8', errors='replace'),
                              by_path.get(wifi.path('mode')) == MODE_ACCESS_POINT,
                              str(by_path.get(wifi.path('country')) or ''))
        except Exception as e:
            raise self._error(e, 'Could not look for a remembered network')

    @staticmethod
    def _error(error, fallback):
        """What went wrong, as a CameraDeckError for the user"""
        if isinstance(error, CameraDeckError):
            return error
        if no_answer(error):
            return CameraDeckError('no_answer', NO_ANSWER_MESSAGE)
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
