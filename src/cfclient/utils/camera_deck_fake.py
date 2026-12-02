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
The gains and the auto exposure settings follow the firmware of December 2026 (camera.gain_*, camera.auto_exposure_*).
"""

import struct
import time
from ipaddress import IPv4Address
from types import SimpleNamespace

from cflib.crazyflie.apiservice import ApiserviceErrorCode, EndpointError, ValueType
from cflib.crazyflie.apiservice_codec import TypedValue, build_set, check_script_name, encode_step
from cflib.crazyflie.apiservice_storage import ScriptInfo, StoreFullError, TargetOfflineError
from cflib.crazyflie.camera import Camera, CameraFraming, Factor, Rect
from cflib.crazyflie.wifi import (AccessPoint, IpInfo, WifiAuth, WifiConnectError, WifiFailReason, WifiScanError,
                                  WifiState)

from cfclient.utils.camera_deck import (AE_PERIODS_MAX, AE_PERIODS_MIN, AE_RANGE_MAX, AE_SPEED_MAX, AE_ZONE_COUNT,
                                        AE_ZONE_WEIGHT_MAX, DEFAULT_FRAMING, ENDPOINT_PATH, EXPOSURE_MAX_US,
                                        GAIN_ANALOG_MAX, GAIN_ANALOG_MIN, GAIN_DIGITAL_VALUES, GAIN_MAX_RAW, CameraDeck,
                                        check_framing)

__author__ = 'Bitcraze AB'
__all__ = ['FakeCameraEndpoint', 'FakeCrazyflie', 'FakeStorage', 'FakeWifi', 'DEFAULT_ACCESS_POINTS', 'fake_deck']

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


# The camera.framing of the deck on the wire: crop x, y, width, height as u16, then skip, binning and scale x and y as
# u8, little endian. It is what cflib sends, written here as the deck would read it.
_FRAMING_FORMAT = '<4H6B'
FRAMING_BYTES = struct.calcsize(_FRAMING_FORMAT)


def _pack_framing(framing):
    return struct.pack(_FRAMING_FORMAT, *framing.crop, *framing.skip, *framing.binning, *framing.scale)


def _unpack_framing(data):
    v = struct.unpack(_FRAMING_FORMAT, bytes(data))
    return CameraFraming(Rect(*v[0:4]), Factor(*v[4:6]), Factor(*v[6:8]), Factor(*v[8:10]))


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
            'camera.framing': _pack_framing(DEFAULT_FRAMING),
            'camera.mirror': False,
            'camera.flip': False,
            'camera.auto_exposure': True,
            'camera.gain_analog': 24,
            'camera.gain_digital': 1,
            'camera.auto_exposure_target': 64,
            'camera.auto_exposure_detect_range': 8,
            'camera.auto_exposure_converge_range': 4,
            'camera.auto_exposure_speed': 8,
            'camera.auto_exposure_zone_weights': bytes([1] * AE_ZONE_COUNT),
            'camera.auto_exposure_max_periods': 16,
            'camera.auto_exposure_brightness': 68,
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
            'camera.mirror': ValueType.BOOL,
            'camera.flip': ValueType.BOOL,
            'camera.auto_exposure': ValueType.BOOL,
            'camera.gain_analog': ValueType.U16,
            'camera.gain_digital': ValueType.U8,
            'camera.auto_exposure_target': ValueType.U8,
            'camera.auto_exposure_detect_range': ValueType.U8,
            'camera.auto_exposure_converge_range': ValueType.U8,
            'camera.auto_exposure_speed': ValueType.U8,
            'camera.auto_exposure_zone_weights': ValueType.BYTES,
            'camera.auto_exposure_max_periods': ValueType.U8,
            'camera.auto_exposure_brightness': ValueType.U8,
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

    def is_ready(self, timeout=None):
        return True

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

    def set(self, path, value, value_type=None, timeout=None, *, stored=False):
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
            'camera.auto_exposure_brightness': self._set_read_only,
            'camera.gain_analog': self._set_gain_analog,
            'camera.gain_digital': self._set_gain_digital,
            'camera.auto_exposure_detect_range': self._set_ae_range,
            'camera.auto_exposure_converge_range': self._set_ae_range,
            'camera.auto_exposure_speed': self._set_ae_speed,
            'camera.auto_exposure_zone_weights': self._set_ae_zones,
            'camera.auto_exposure_max_periods': self._set_ae_periods,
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
        framing = _unpack_framing(value)
        reason = check_framing(framing)
        if reason:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, reason)
        self._state[path] = bytes(value)

    def _set_exposure(self, path, value):
        if self._state['camera.auto_exposure']:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'auto exposure is on, turn it off first')
        if self._rows:
            self._state[path] = value
            return
        if value > EXPOSURE_MAX_US:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'exposure %d > max %d us' % (value, EXPOSURE_MAX_US))
        self._state[path] = max(1, round(value / ROW_US))

    def _need_auto_exposure_off(self):
        if self._state['camera.auto_exposure']:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'auto exposure is on, turn it off first')

    def _set_gain_analog(self, path, value):
        if not GAIN_ANALOG_MIN <= value <= GAIN_ANALOG_MAX:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'analog gain must be %d to %d' % (
                GAIN_ANALOG_MIN, GAIN_ANALOG_MAX))
        self._need_auto_exposure_off()
        self._state[path] = value

    def _set_gain_digital(self, path, value):
        if value not in GAIN_DIGITAL_VALUES:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'digital gain must be 1, 2 or 4')
        self._need_auto_exposure_off()
        self._state[path] = value

    def _set_ae_range(self, path, value):
        if value > AE_RANGE_MAX:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'range max %d' % AE_RANGE_MAX)
        self._state[path] = value

    def _set_ae_speed(self, path, value):
        if value > AE_SPEED_MAX:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'speed max %d' % AE_SPEED_MAX)
        self._state[path] = value

    def _set_ae_periods(self, path, value):
        if not AE_PERIODS_MIN <= value <= AE_PERIODS_MAX:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'max periods must be %d to %d' % (
                AE_PERIODS_MIN, AE_PERIODS_MAX))
        self._state[path] = value

    def _set_ae_zones(self, path, value):
        if len(value) != AE_ZONE_COUNT:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'zone weights take %d bytes' % AE_ZONE_COUNT)
        if any(weight > AE_ZONE_WEIGHT_MAX for weight in value):
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'zone weight max %d' % AE_ZONE_WEIGHT_MAX)
        if not any(value):
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'all zones at 0')
        self._state[path] = bytes(value)

    def _set_gain(self, path, value):
        if value > GAIN_MAX_RAW:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'gain max %d' % GAIN_MAX_RAW)
        if self._state['camera.auto_white_balance']:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'auto white balance is on, turn it off first')
        self._state[path] = value


class FakeScript:
    """A script that is being recorded for FakeStorage, like the StoredScript of cflib"""

    def __init__(self, storage, endpoint, name):
        check_script_name(name)
        self._storage = storage
        self._endpoint = endpoint
        self.name = name
        self.steps = []
        self.size = 0

    def set(self, path, value, value_type=None, *, secret=False):
        # The size of a step is what it is on the wire, so that the limits are the ones of the Crazyflie
        encoded = encode_step(build_set(0, path, value, value_type))
        if self.size + len(encoded) > self._storage.max_script_size:
            raise EndpointError(ApiserviceErrorCode.INVALID_VALUE, 'the script is too long')
        self.size += len(encoded)
        self.steps.append((path, value, value_type))

    def commit(self, timeout=None):
        self._storage.write(self.name, self.steps, self.size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.commit()
        return False


class FakeStorage:
    """The store of the Crazyflie for the scripts of the camera deck, with the limits it has: a few slots, a budget of
    bytes, and no writing while the deck is not up. replay() does what the Crazyflie does when the deck comes up."""

    SCRIPT_OVERHEAD = 8

    def __init__(self, endpoint, slots=8, budget=1024, max_script_size=180):
        self._endpoint = endpoint
        self.slots = slots
        self.budget = budget
        self.max_script_size = max_script_size
        self.online = True
        self.version_ok = True
        self._scripts = {}      # name -> (steps, size)

    def stored(self, endpoint, name=''):
        return FakeScript(self, endpoint, name)

    def write(self, name, steps, size):
        if not steps:
            self._scripts.pop(name, None)
            return
        if not self.online:
            raise TargetOfflineError(ApiserviceErrorCode.COMMAND_REJECTED, 'target offline', ENDPOINT_PATH)
        others = {k: v for k, v in self._scripts.items() if k != name}
        used = sum(v[1] + self.SCRIPT_OVERHEAD for v in others.values())
        if len(others) >= self.slots or used + size + self.SCRIPT_OVERHEAD > self.budget:
            raise StoreFullError(ApiserviceErrorCode.COMMAND_REJECTED, 'storage full')
        self._scripts[name] = (list(steps), size)

    def delete(self, target, name='', timeout=None):
        self._scripts.pop(name, None)

    def scripts(self, timeout=None):
        return [ScriptInfo(ENDPOINT_PATH, name, 0, size) for name, (_, size) in sorted(self._scripts.items())]

    def free(self, timeout=None):
        return self.budget - sum(size + self.SCRIPT_OVERHEAD for _, size in self._scripts.values())

    def max_script(self, timeout=None):
        return self.max_script_size

    def names(self):
        return sorted(self._scripts)

    def put(self, name, path='camera.mirror', value=True, value_type=ValueType.BOOL):
        """A script that someone else stored"""
        script = FakeScript(self, None, name)
        script.set(path, value, value_type)
        script.commit()

    def replay(self):
        """Run the scripts in the order of their names, as the Crazyflie does when the deck comes up. A script stops
        at its first step that fails. Returns the names of the steps that failed."""
        failed = []
        for name in sorted(self._scripts):
            for path, value, value_type in self._scripts[name][0]:
                try:
                    self._endpoint.set(path, value, value_type)
                except EndpointError:
                    failed.append(path)
                    break
        return failed


class FakeCrazyflie:
    """What a connected Crazyflie is to the client, with the camera of cflib (cf.camera) on a fake endpoint, so that
    the client runs the real cflib code against the fake deck"""

    def __init__(self, endpoint):
        self.storage = FakeStorage(endpoint)
        self.apiservice = SimpleNamespace(endpoint=lambda path, timeout=None: endpoint, storage=self.storage)
        self.camera = Camera(self)


def fake_deck(endpoint=None):
    """A CameraDeck of the client over cf.camera of cflib over a fake endpoint"""
    return CameraDeck(FakeCrazyflie(endpoint or FakeCameraEndpoint()).camera)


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
