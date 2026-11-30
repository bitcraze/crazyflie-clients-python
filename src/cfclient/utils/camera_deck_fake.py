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
A fake camera deck endpoint, for trying the UI and testing without hardware.

DEV AND TEST ONLY: it follows the rules of the camera deck firmware as they are read from its source
(camera_api.c, camera.c, camera_sensor.c). The settings have since been checked against a real deck.
Remove it together with the dev panel before merging, or keep it with the tests.
Still to compare with a real deck: the smallest output size and the gain scale.
"""

import time
from ipaddress import IPv4Address

from cflib.crazyflie.apiservice import ApiserviceErrorCode, EndpointError, ValueType
from cflib.crazyflie.apiservice_codec import TypedValue
from cflib.crazyflie.wifi import (AccessPoint, IpInfo, WifiAuth, WifiConnectError, WifiFailReason, WifiScanError,
                                  WifiState)

from cfclient.utils.camera_deck import EXPOSURE_MAX_US, FRAMING_BYTES, GAIN_MAX_RAW, Framing, check_framing

__author__ = 'Bitcraze AB'
__all__ = ['FakeCameraEndpoint', 'FakeWifi', 'DEFAULT_ACCESS_POINTS']

# The time of one sensor row at the default framing: a line of 1660 clocks at 37 MHz
ROW_US = 1660 / 37.0

# The networks of a scan: (name, signal, channel, security, address). Security is a WifiAuth value.
DEFAULT_ACCESS_POINTS = (
    ('QuatroGansos', -26, 8, 3, '50:d4:f7:09:ae:26'),
    ('DIRECT-UpC48x Series', -51, 11, 3, '32:cd:a7:b4:89:70'),
    ('QuatroGansos', -76, 8, 3, '50:d4:f7:09:a0:4e'),
    ('Guest', -80, 1, 0, '50:d4:f7:09:ad:ca'),
)


def _error(code, detail):
    return EndpointError(code, detail)


class FakeCameraEndpoint:
    """Has the get, get_typed and set of an ApiserviceEndpoint, and the settings the firmware has so far.

    without is the paths to leave out, to try a firmware that does not have them yet. With exposure_rows the
    exposure is in sensor rows (16 bit), like in the first firmware, and not in microseconds (32 bit): the client
    has to refuse to use it then.

    The Wifi of the deck is in FakeWifi, which keeps the name of the network in 'wifi.ssid' of this endpoint.
    """

    def __init__(self, without=(), exposure_rows=False):
        self._without = set(without)
        self._rows = exposure_rows
        self.calls = []
        self._state = {
            'camera.color': True,
            'camera.framing': Framing.default().pack(),
            'camera.auto_exposure': True,
            # Kept as whole rows, like the sensor does
            'camera.exposure': round(10000 / ROW_US),  # whole rows at the default framing
            'camera.anti_flicker': True,
            'camera.mains_frequency': 50,
            'camera.anti_flicker_force_min': False,
            'camera.max_frame_rate': 65535,
            'camera.auto_white_balance': True,
            'camera.red_gain': 0x188,
            'camera.blue_gain': 0x171,
            'wifi.ssid': b'',
        }
        self._state['camera.frame_rate'] = 0
        self._types = {
            'camera.color': ValueType.BOOL,
            'camera.framing': ValueType.BYTES,
            'camera.auto_exposure': ValueType.BOOL,
            'camera.exposure': ValueType.U16 if exposure_rows else ValueType.U32,
            'camera.anti_flicker': ValueType.BOOL,
            'camera.mains_frequency': ValueType.U8,
            'camera.anti_flicker_force_min': ValueType.BOOL,
            'camera.max_frame_rate': ValueType.U16,
            'camera.frame_rate': ValueType.U16,
            'camera.auto_white_balance': ValueType.BOOL,
            'camera.red_gain': ValueType.U16,
            'camera.blue_gain': ValueType.U16,
            'wifi.ssid': ValueType.BYTES,
        }

    def _check_path(self, path):
        if path not in self._state or path in self._without:
            raise _error(ApiserviceErrorCode.UNKNOWN_PATH, path)

    def get_typed(self, path, timeout=None):
        self.calls.append(('get', path))
        self._check_path(path)
        value = self._state[path]
        if path == 'camera.exposure' and not self._rows:
            value = round(value * ROW_US)
        if path == 'camera.frame_rate':
            value = self._frame_rate()
        return TypedValue(self._types[path], value)

    def get(self, path, timeout=None):
        return self.get_typed(path, timeout).value

    def set(self, path, value, value_type=None, timeout=None):
        self.calls.append(('set', path, value))
        self._check_path(path)
        if isinstance(value, int) and not isinstance(value, bool) and value_type is None:
            raise TypeError('an int needs its value type')
        if value_type is not None and value_type != self._types[path]:
            raise _error(ApiserviceErrorCode.UNSUPPORTED_VALUE_TYPE, 'expected %s, got %s' % (
                self._types[path].name, ValueType(value_type).name))
        setter = {
            'camera.framing': self._set_framing,
            'camera.exposure': self._set_exposure,
            'camera.mains_frequency': self._set_mains_frequency,
            'camera.max_frame_rate': self._set_max_frame_rate,
            'camera.frame_rate': self._set_read_only,
            'camera.red_gain': self._set_gain,
            'camera.blue_gain': self._set_gain,
            'camera.auto_white_balance': self._set_plain,
        }.get(path, self._set_plain)
        setter(path, value)

    def _frame_rate(self):
        """What the sensor runs at: 30 frames per second at most, less under the ceiling and when the exposure is
        longer than a frame. Close to the firmware, not the same."""
        rate = min(30, self._state['camera.max_frame_rate'])
        if not self._state['camera.auto_exposure']:
            exposure_s = self._state['camera.exposure'] * ROW_US / 1e6
            rate = min(rate, 1 / max(exposure_s, 1 / 30))
        return max(1, round(rate))

    def _set_mains_frequency(self, path, value):
        if value not in (50, 60):
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'mains frequency must be 50 or 60')
        self._state[path] = value

    def _set_max_frame_rate(self, path, value):
        if value < 2:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'max frame rate must be at least 2')
        self._state[path] = value

    def _set_read_only(self, path, value):
        raise _error(ApiserviceErrorCode.INVALID_VALUE, 'read only')

    def _set_plain(self, path, value):
        self._state[path] = value

    def _set_framing(self, path, value):
        if len(value) != FRAMING_BYTES:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'framing takes %d bytes, got %d' % (
                FRAMING_BYTES, len(value)))
        framing = Framing.unpack(value)
        reason = check_framing(framing)
        if reason:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, reason)
        self._state[path] = bytes(value)

    def _set_exposure(self, path, value):
        if self._state['camera.auto_exposure']:
            raise _error(ApiserviceErrorCode.BUSY, 'auto exposure is on, turn it off first')
        if self._rows:
            self._state[path] = value
            return
        if value > EXPOSURE_MAX_US:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'exposure %d > max %d us' % (value, EXPOSURE_MAX_US))
        self._state[path] = max(1, round(value / ROW_US))

    def _set_gain(self, path, value):
        if value > GAIN_MAX_RAW:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'gain max %d' % GAIN_MAX_RAW)
        if self._state['camera.auto_white_balance']:
            raise _error(ApiserviceErrorCode.BUSY, 'auto white balance is on, turn it off first')
        self._state[path] = value


class FakeWifi:
    """Has the scan, set_credentials, connect, disconnect, state and ip_info of cf.wifi of cflib, and fails in the
    ways the real one does.

    access_points are the networks a scan finds. A network is joined with the password in passwords (by name), any
    network that is not in it is joined with PASSWORD, and an open network without one. A name that is not among the
    access points is not found. scan_fails makes the scan fail, scan_seconds and join_seconds how long they take.
    """

    PASSWORD = 'correct-password'
    IP_INFO = IpInfo(IPv4Address('192.168.68.126'), IPv4Address('255.255.255.0'), IPv4Address('192.168.68.1'),
                     IPv4Address('83.233.79.36'))
    NO_ADDRESS = IpInfo(*[IPv4Address('0.0.0.0')] * 4)

    def __init__(self, endpoint=None, access_points=DEFAULT_ACCESS_POINTS, passwords=None, scan_fails=False,
                 scan_seconds=0.15, join_seconds=0.2, join_state=None):
        self.endpoint = endpoint
        self._access_points = list(access_points)
        self._passwords = dict(passwords or {})
        self._scan_fails = scan_fails
        self._scan_seconds = scan_seconds
        self._join_seconds = join_seconds
        self._state = join_state if join_state is not None else WifiState.DISCONNECTED
        self._ssid = b''
        self._password = ''
        self.calls = []

    def scan(self, timeout=15.0):
        self.calls.append(('scan',))
        if self._scan_seconds > timeout:
            time.sleep(timeout)
            raise TimeoutError('The scan did not finish within %s s' % timeout)
        time.sleep(self._scan_seconds)
        if self._scan_fails:
            raise WifiScanError('The scan failed on the deck')
        found = [AccessPoint(name.encode(), rssi, channel, WifiAuth(security), bytes(int(part, 16) for part in
                                                                                     address.split(':')))
                 for name, rssi, channel, security, address in self._access_points]
        return sorted(found, key=lambda ap: ap.rssi, reverse=True)

    def set_credentials(self, ssid, password):
        # The password is not recorded, like on the deck, which never gives it back
        self.calls.append(('set_credentials', ssid))
        ssid = ssid.encode('utf-8') if isinstance(ssid, str) else bytes(ssid)
        if not 1 <= len(ssid) <= 32:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'SSID must be 1 to 32 bytes')
        if password and not 8 <= len(password) <= 63:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'password must be empty or 8 to 63 bytes')
        self._ssid, self._password = ssid, password
        if self.endpoint is not None:
            self.endpoint._state['wifi.ssid'] = ssid

    def connect(self, timeout=30.0):
        self.calls.append(('connect',))
        if not self._ssid:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'no SSID set')
        self._state = WifiState.CONNECTING
        if self._join_seconds > timeout:
            time.sleep(timeout)
            self._state = WifiState.DISCONNECTED
            raise TimeoutError('No IP address within %s s' % timeout)
        time.sleep(self._join_seconds)
        known = [ap for ap in self._access_points if ap[0].encode() == self._ssid]
        reason = None
        if not known:
            reason = WifiFailReason.AP_NOT_FOUND
        else:
            needed = '' if known[0][3] == WifiAuth.OPEN else self._passwords.get(self._ssid.decode(), self.PASSWORD)
            if self._password != needed:
                reason = WifiFailReason.AUTHENTICATION_FAILED
        if reason is not None:
            self._state = WifiState.DISCONNECTED       # the real one stops the join after a failure
            raise WifiConnectError(reason)
        self._state = WifiState.GOT_IP
        return self.IP_INFO.ip

    def disconnect(self):
        self.calls.append(('disconnect',))
        self._state = WifiState.DISCONNECTED

    def state(self):
        return self._state

    def ip_info(self):
        return self.IP_INFO if self._state == WifiState.GOT_IP else self.NO_ADDRESS
