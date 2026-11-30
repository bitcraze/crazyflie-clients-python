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
The Wifi of the camera deck: scanning for networks, joining one, leaving it and what state it is in.

This is the layer between the UI and cf.wifi of cflib, which does the exchange with the deck. It turns what comes
back into what the UI shows (text instead of bytes, messages for the user instead of exceptions), and has no Qt in it.
The calls block, so a UI has to make them from a thread of its own.

The network is joined with a name and a password that the deck keeps in its RAM only: it rejoins the network by itself
when it loses it, until it is powered off or told to leave.
"""

import logging
from collections import namedtuple

from cfclient.utils.camera_deck import ENDPOINT_PATH, CameraDeckError, _translate

__author__ = 'Bitcraze AB'
__all__ = ['CameraWifi', 'AccessPoint', 'WifiStatus', 'security_name', 'WIFI_API_AVAILABLE', 'JOIN_TIMEOUT',
           'SCAN_TIMEOUT']

logger = logging.getLogger(__name__)

try:
    from cflib.crazyflie.wifi import (WifiConnectError, WifiError, WifiFailReason, WifiNotAvailableError,
                                      WifiScanError, WifiState)
    WIFI_API_AVAILABLE = True
except ImportError:
    # A cflib without cf.wifi: the Wifi of the deck cannot be set up from here, nothing else is affected
    WIFI_API_AVAILABLE = False
    WifiConnectError = WifiError = WifiNotAvailableError = WifiScanError = Exception
    WifiFailReason = WifiState = None

SCAN_TIMEOUT = 15.0
JOIN_TIMEOUT = 30.0

SECURITY_NAMES = {0: 'open', 1: 'WEP', 2: 'WPA-PSK', 3: 'WPA2-PSK', 4: 'WPA/WPA2-PSK', 5: 'WPA-Enterprise',
                  6: 'WPA3-SAE', 7: 'WPA2/WPA3', 0xff: 'unknown'}
# Why a join failed, as the user is told. Never with the password in it.
FAIL_MESSAGES = {
    'AP_NOT_FOUND': 'The network was not found. Is it in range, and is the name right?',
    'AUTHENTICATION_FAILED': 'The network did not accept the password.',
    'NO_IP_ADDRESS': 'The camera deck joined the network, but it did not give it an address.',
    'OTHER': 'The camera deck could not join the network.',
}

# state is 'disconnected', 'connecting', 'connected' (joined, no address yet), 'got_ip' or 'failed'. ssid is the name
# of the network the deck was told to join, or '' for none, and ip, netmask, gateway and dns are text.
WifiStatus = namedtuple('WifiStatus', 'state ssid ip netmask gateway dns')
AccessPoint = namedtuple('AccessPoint', 'ssid rssi channel security bssid')

NO_ADDRESS = '0.0.0.0'


def security_name(code):
    return SECURITY_NAMES.get(code, 'unknown (%d)' % code)


def _state_name(state):
    return state.name.lower() if hasattr(state, 'name') else 'unknown'


def _fail_message(reason):
    return FAIL_MESSAGES.get(getattr(reason, 'name', ''), FAIL_MESSAGES['OTHER'])


class CameraWifi:
    """wifi is cf.wifi of cflib, endpoint the API service endpoint of the deck, which tells the name of the network"""

    # The name of the network that a join is going on for, None when there is none. While a join goes on the state the
    # deck reports jumps between the states of the attempt, so what the UI shows follows this instead. It is kept for
    # the class, as the dialog that joins and the tab that shows it have a CameraWifi each.
    joining = None

    def __init__(self, wifi, endpoint=None):
        self._wifi = wifi
        self._endpoint = endpoint

    @classmethod
    def from_crazyflie(cls, cf):
        """The Wifi of the deck of a connected Crazyflie, None if cflib or the firmware has none"""
        wifi = getattr(cf, 'wifi', None)
        if wifi is None or not WIFI_API_AVAILABLE:
            return None
        try:
            endpoint = cf.apiservice.endpoint(ENDPOINT_PATH)
        except Exception:
            endpoint = None
        return cls(wifi, endpoint)

    def scan(self, timeout=SCAN_TIMEOUT):
        """The networks the deck finds, as AccessPoint, the strongest first. Blocks for the seconds of the scan.
        Raises CameraDeckError."""
        try:
            found = self._wifi.scan(timeout=timeout)
        except Exception as e:
            raise self._error(e, 'The scan failed')
        return [AccessPoint(ap.ssid.decode('utf-8', errors='replace'), ap.rssi, ap.channel, int(ap.auth), ap.bssid)
                for ap in found]

    def join(self, ssid, password, timeout=JOIN_TIMEOUT):
        """Tell the deck the network and join it. Returns the WifiStatus when it has an address. Blocks, for up to the
        timeout. Raises CameraDeckError with a message that does not contain the password."""
        CameraWifi.joining = ssid
        try:
            self._wifi.set_credentials(ssid, password)
            self._wifi.connect(timeout=timeout)
        except Exception as e:
            raise self._error(e, 'The camera deck could not join the network')
        finally:
            CameraWifi.joining = None
        return self.status()

    def leave(self):
        """Make the deck leave the network, it does not rejoin it. Raises CameraDeckError."""
        try:
            self._wifi.disconnect()
        except Exception as e:
            raise self._error(e, 'The camera deck could not leave the network')

    def status(self):
        """What the deck's Wifi is doing, a WifiStatus. Raises CameraDeckError."""
        try:
            state = self._wifi.state()
            ssid = self._ssid()
            if state != getattr(WifiState, 'GOT_IP', None):
                return WifiStatus(_state_name(state), ssid, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS)
            info = self._wifi.ip_info()
        except Exception as e:
            raise self._error(e, 'Could not read the Wifi of the camera deck')
        return WifiStatus(_state_name(state), ssid, *(str(address) for address in info))

    def _ssid(self):
        if self._endpoint is None:
            return ''
        try:
            return bytes(self._endpoint.get('wifi.ssid')).decode('utf-8', errors='replace')
        except Exception:
            logger.debug('Could not read the name of the network', exc_info=True)
            return ''

    @staticmethod
    def _error(error, fallback):
        """What went wrong, as a CameraDeckError for the user"""
        if isinstance(error, CameraDeckError):
            return error
        if isinstance(error, WifiConnectError) and WifiConnectError is not Exception:
            return CameraDeckError('rejected', _fail_message(getattr(error, 'reason', None)))
        if isinstance(error, WifiNotAvailableError) and WifiNotAvailableError is not Exception:
            return CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
        if isinstance(error, TimeoutError):
            return CameraDeckError('timeout', 'The camera deck did not answer in time')
        if isinstance(error, WifiError) and WifiError is not Exception:
            return CameraDeckError('error', fallback)
        translated = _translate(error)
        if translated.kind == 'error':
            logger.warning('%s: %s', fallback, error)
            return CameraDeckError('error', fallback)
        return translated
