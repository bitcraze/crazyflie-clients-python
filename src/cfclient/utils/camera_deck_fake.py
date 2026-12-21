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

import ipaddress
import struct
import time
from ipaddress import IPv4Address
from types import SimpleNamespace

from cflib.crazyflie.apiservice import (ApiserviceErrorCode, ContractBinding, ContractNotFoundError, EndpointError,
                                        TrustedLinkRequiredError, ValueType)
from cflib.crazyflie.apiservice_codec import (NO_ARG, Contract, ContractTarget, MessageKind, Step, TypedValue,
                                              build_cmd, build_set, check_script_name, encode_step,
                                              parse_contract_spec)
from cflib.crazyflie.apiservice_storage import ScriptInfo, StoreFullError, TargetOfflineError
from cflib.crazyflie.camera import CAMERA_CONTRACT, Camera, CameraFraming, Factor, Rect
from cflib.crazyflie.wifi import (AccessPoint, IpInfo, WifiAuth, WifiConnectError, WifiFailReason, WifiScanError,
                                  WifiState)

from cfclient.utils.camera_deck import (AE_PERIODS_MAX, AE_PERIODS_MIN, AE_RANGE_MAX, AE_SPEED_MAX, AE_ZONE_COUNT,
                                        AE_ZONE_WEIGHT_MAX, AWB_FINE_SPEED_MAX, AWB_MIN_BRIGHTNESS_MAX,
                                        AWB_TOLERANCE_MAX, DEFAULT_FRAMING,
                                        EXPOSURE_MAX_US,
                                        GAIN_ANALOG_MAX, GAIN_ANALOG_MIN, GAIN_DIGITAL_VALUES, GAIN_MAX_RAW,
                                        JPEG_QUALITY_MAX, JPEG_QUALITY_MIN,
                                        NOISE_REDUCTION_STRENGTH_MAX, SHARPNESS_MAX, CameraDeck,
                                        check_framing)
from cfclient.utils.camera_wifi import COUNTRIES, ap_channels, country_channels
from cfclient.utils.radio_wifi_channels import wifi_frequency
from cfclient.utils.stream_health import COUNTER_PATHS

__author__ = 'Bitcraze AB'
__all__ = ['CAMERA_TARGET', 'FakeCameraEndpoint', 'FakeCrazyflie', 'FakeStorage', 'FakeWifi', 'DEFAULT_ACCESS_POINTS',
           'fake_deck']

# The path of the deck in the catalog of the Crazyflie
ENDPOINT_PATH = 'deck:bcCam'
# The camera contract as the deck serves it, at the namespace camera
CAMERA_SERVED = Contract('camera', *parse_contract_spec(CAMERA_CONTRACT))
# The target of the scripts of the camera contract, as the store lists the stored settings of cf.camera
CAMERA_TARGET = ContractTarget(*parse_contract_spec(CAMERA_CONTRACT))

# The time of one sensor row at the default framing: a line of 1660 clocks at 37 MHz
ROW_US = 1660 / 37.0

# The networks of a scan: (name, signal, channel, security, address) and the width of the channel in MHz, 20 when left
# out. Security is a WifiAuth value. A 40 MHz channel here has its second half below the primary channel.
DEFAULT_ACCESS_POINTS = (
    ('QuatroGansos', -26, 8, 3, '50:d4:f7:09:ae:26'),
    ('DIRECT-UpC48x Series', -51, 11, 3, '32:cd:a7:b4:89:70', 40),
    ('QuatroGansos', -76, 8, 3, '50:d4:f7:09:a0:4e'),
    ('Guest', -80, 1, 0, '50:d4:f7:09:ad:ca'),
)


def _error(code, detail):
    return EndpointError(code, detail)


def _width_and_center(access_point):
    """The width and the centre frequency, in MHz, of the channel of one of the networks of a scan"""
    channel = access_point[2]
    width = access_point[5] if len(access_point) > 5 else 20
    # 40 MHz: the second half below the primary channel, where there is room, as on 11
    return width, wifi_frequency(channel) + (0 if width == 20 else (-10 if channel > 4 else 10))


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

    The Wifi of the deck is in FakeWifi.
    """

    path = ENDPOINT_PATH

    def __init__(self, without=(), exposure_rows=False):
        self._without = set(without)
        self._rows = exposure_rows
        self.calls = []
        # The error of an endpoint whose contracts cannot be read, as while the deck starts up or when it has stopped
        # answering: the search for the camera contract skips it then
        self.unreadable = None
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
            'camera.white_balance_red_gain': 0x188,
            'camera.white_balance_blue_gain': 0x171,
            'camera.auto_white_balance_speed': 120,
            'camera.auto_white_balance_fine_speed': 2,
            'camera.auto_white_balance_tolerance': 0,
            'camera.auto_white_balance_min_brightness': 5,
            'camera.auto_white_balance_max_brightness': 208,
            'camera.auto_white_balance_scene_color': bytes((96, 128, 80)),
            'camera.color_matrix': struct.pack('<9h', 77, 150, 29, -129, -255, 384, 384, -321, -63),
            'camera.saturation': 128,
            'camera.sharpness': 128,
            'camera.noise_reduction': True,
            'camera.noise_reduction_strength': 18,
            'camera.jpeg_quality': 50,
            'camera.gamma': bytes((0, 31, 45, 63, 78, 90, 110, 126, 142, 156, 180, 201, 221, 238, 255)),
            'camera.lens_shading': False,
            'camera.lens_shading_gains': bytes(16),
                    }
        # The stream counters, see advance_stream()
        for path in COUNTER_PATHS:
            self._state['camera.' + path] = 0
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
            'camera.white_balance_red_gain': ValueType.U16,
            'camera.white_balance_blue_gain': ValueType.U16,
            'camera.auto_white_balance_speed': ValueType.U8,
            'camera.auto_white_balance_fine_speed': ValueType.U8,
            'camera.auto_white_balance_tolerance': ValueType.U8,
            'camera.auto_white_balance_min_brightness': ValueType.U8,
            'camera.auto_white_balance_max_brightness': ValueType.U8,
            'camera.auto_white_balance_scene_color': ValueType.BYTES,
            'camera.color_matrix': ValueType.BYTES,
            'camera.saturation': ValueType.U8,
            'camera.sharpness': ValueType.U16,
            'camera.noise_reduction': ValueType.BOOL,
            'camera.noise_reduction_strength': ValueType.U8,
            'camera.jpeg_quality': ValueType.U8,
            'camera.gamma': ValueType.BYTES,
            'camera.lens_shading': ValueType.BOOL,
            'camera.lens_shading_gains': ValueType.BYTES,
        }
        for path in COUNTER_PATHS:
            self._types['camera.' + path] = ValueType.U32

    def contract(self, contract, timeout=None):
        """The binding of the camera paths, like ApiserviceEndpoint.contract of cflib"""
        if self.unreadable is not None:
            raise ContractNotFoundError(contract, [(self, self.unreadable)])
        if contract != CAMERA_CONTRACT:
            raise ContractNotFoundError(contract, [])
        return ContractBinding(self, CAMERA_SERVED, parse_contract_spec(CAMERA_CONTRACT))

    def advance_stream(self, encoded, sent=None, **dropped):
        """Count frames like the deck does while it streams: encoded made, sent of them sent (all that are not
        dropped when not given), and dropped by reason (link_stalled, no_memory, send_error, invalid)"""
        for reason, count in dropped.items():
            self._state['camera.' + getattr(COUNTER_PATHS, reason)] += count
        if sent is None:
            sent = encoded - sum(dropped.values())
        self._state['camera.frames_encoded'] += encoded
        self._state['camera.frames_sent'] += sent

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

    def set(self, path, value, value_type=None, timeout=None, *, stored=False, secret=False):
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
            'camera.white_balance_red_gain': self._set_gain,
            'camera.white_balance_blue_gain': self._set_gain,
            'camera.auto_white_balance_scene_color': self._set_read_only,
            **{'camera.' + path: self._set_read_only for path in COUNTER_PATHS},
            'camera.auto_white_balance_fine_speed': self._limited(AWB_FINE_SPEED_MAX),
            'camera.auto_white_balance_tolerance': self._limited(AWB_TOLERANCE_MAX),
            'camera.auto_white_balance_min_brightness': self._limited(AWB_MIN_BRIGHTNESS_MAX),
            'camera.sharpness': self._limited(SHARPNESS_MAX),
            'camera.noise_reduction_strength': self._limited(NOISE_REDUCTION_STRENGTH_MAX),
            'camera.jpeg_quality': self._limited(JPEG_QUALITY_MAX, JPEG_QUALITY_MIN),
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

    def _limited(self, high, low=0):
        def setter(path, value):
            if not low <= value <= high:
                raise _error(ApiserviceErrorCode.INVALID_VALUE, '%s must be %d to %d' % (path, low, high))
            self._state[path] = value
        return setter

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


def _target_of(target):
    """The target of a script, as the store of cflib has it: an endpoint path, or a ContractTarget for a script of a
    contract (of a ContractBinding)"""
    if isinstance(target, (str, ContractTarget)):
        return target
    if isinstance(target, ContractBinding):
        return ContractTarget(target.spec.contract_id, target.spec.major, target.spec.minor)
    return target.path


class FakeScript:
    """A script that is being recorded for FakeStorage, like the StoredScript of cflib. A script of a contract has its
    paths relative to the namespace of the contract, the store puts the namespace before them when it runs it."""

    def __init__(self, storage, target, name, every=False):
        check_script_name(name)
        self._storage = storage
        self.target = _target_of(target)
        if every:
            self.target = self.target._replace(every=True)
        self.name = name
        self.steps = []
        self.size = 0

    def set(self, path, value, value_type=None, *, secret=False):
        # The size of a step is what it is on the wire, so that the limits are the ones of the Crazyflie
        encoded = encode_step(build_set(0, path, value, value_type))
        if self.size + len(encoded) > self._storage.max_script_size:
            raise EndpointError(ApiserviceErrorCode.INVALID_VALUE, 'the script is too long')
        self.size += len(encoded)
        self.steps.append((MessageKind.SET, path, value, value_type, secret))

    def cmd(self, path, arg=NO_ARG, arg_type=None, *, secret=False):
        encoded = encode_step(build_cmd(0, path, arg, arg_type))
        if self.size + len(encoded) > self._storage.max_script_size:
            raise EndpointError(ApiserviceErrorCode.INVALID_VALUE, 'the script is too long')
        self.size += len(encoded)
        self.steps.append((MessageKind.CMD, path, arg, arg_type, secret))

    def commit(self, timeout=None):
        self._storage.write(self.target, self.name, self.steps, self.size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.commit()
        return False


class FakeStorage:
    """The store of the Crazyflie (cf.apiservice.storage of cflib), with the limits it has: a few slots, a budget of
    bytes, and no writing while the deck is not up. Scripts are for an endpoint path or for a contract (a
    ContractTarget). replay() does what the Crazyflie does when the deck comes up."""

    SCRIPT_OVERHEAD = 8

    def __init__(self, endpoint, slots=8, budget=1024, max_script_size=1024):
        self._endpoint = endpoint
        self.slots = slots
        self.budget = budget
        self.max_script_size = max_script_size
        self.online = True
        self._scripts = {}      # (target, name) -> (steps, size)

    def stored(self, target, name='', *, every=False):
        return FakeScript(self, target, name, every)

    def write(self, target, name, steps, size):
        key = (target, name)
        if not steps:
            self._scripts.pop(key, None)
            return
        if not self.online:
            raise TargetOfflineError(ApiserviceErrorCode.COMMAND_REJECTED, 'target not online', target)
        others = {k: v for k, v in self._scripts.items() if k != key}
        used = sum(v[1] + self.SCRIPT_OVERHEAD for v in others.values())
        if len(others) >= self.slots or used + size + self.SCRIPT_OVERHEAD > self.budget:
            raise StoreFullError(ApiserviceErrorCode.COMMAND_REJECTED, 'storage full')
        self._scripts[key] = (list(steps), size)

    def delete(self, target, name='', timeout=None):
        self._scripts.pop((_target_of(target), name), None)

    def _in_order(self):
        """The (target, name) of the scripts in the order the Crazyflie runs them: those of a contract first, by
        version and then name, and then those of an endpoint path by name"""
        def order(key):
            target, name = key
            if isinstance(target, ContractTarget):
                return (0, target.contract_id, target.major, target.minor, target.every, '', name)
            return (1, '', 0, 0, False, target, name)
        return sorted(self._scripts, key=order)

    def scripts(self, timeout=None):
        return [ScriptInfo(target, name, 0, self._scripts[(target, name)][1]) for target, name in self._in_order()]

    def free(self, timeout=None):
        return self.budget - sum(size + self.SCRIPT_OVERHEAD for _, size in self._scripts.values())

    def max_script(self, timeout=None):
        return self.max_script_size

    def names(self):
        """The names of the scripts, in the order they run. The default script of a target has the name ''."""
        return [name for _, name in self._in_order()]

    def script_ids(self):
        """The (target, name) of the scripts, in the order they run"""
        return self._in_order()

    def put(self, name, path='camera.mirror', value=True, value_type=ValueType.BOOL, target=ENDPOINT_PATH):
        """A script that someone else stored"""
        script = FakeScript(self, target, name)
        script.set(path, value, value_type)
        script.commit()

    def read(self, target, name='', timeout=None):
        """The steps of a script, the values of secret ones as None like the Crazyflie gives them"""
        steps = self._scripts.get((_target_of(target), name), ([], 0))[0]
        return [Step(kind, path, None if secret else value, secret, value_type)
                for kind, path, value, value_type, secret in steps]

    def replay(self):
        """Run the scripts in their order, as the Crazyflie does when the deck comes up. A script of a contract runs
        when the deck serves it, with the namespace before its paths. A script stops at its first step that fails.
        Returns the paths of the steps that failed."""
        failed = []
        served = self._endpoint.contract(CAMERA_CONTRACT).contract
        for target, name in self._in_order():
            prefix = ''
            if isinstance(target, ContractTarget):
                if not served.satisfies(target):
                    continue
                prefix = served.namespace + '.'
            for kind, path, value, value_type, _ in self._scripts[(target, name)][0]:
                if kind != MessageKind.SET:
                    continue
                try:
                    self._endpoint.set(prefix + path, value, value_type)
                except EndpointError:
                    failed.append(prefix + path)
                    break
        return failed


class FakeCrazyflie:
    """What a connected Crazyflie is to the client, with the camera of cflib (cf.camera) on a fake endpoint, so that
    the client runs the real cflib code against the fake deck"""

    def __init__(self, endpoint):
        self.storage = FakeStorage(endpoint)
        self.apiservice = SimpleNamespace(endpoint=lambda path, timeout=None: endpoint,
                                          contract=lambda contract, timeout=None: endpoint.contract(contract, timeout),
                                          storage=self.storage)
        self.camera = Camera(self)
        self.link_uri = 'usb://0'


def fake_deck(endpoint=None):
    """A CameraDeck of the client over cf.camera of cflib over a fake endpoint"""
    cf = FakeCrazyflie(endpoint or FakeCameraEndpoint())
    return CameraDeck(cf.camera, cf.storage)


class FakeContract:
    """A contract of the Crazyflie (ContractBinding of cflib) on the fake Wifi: the settings it has were set, and the
    ones it has not were not. The paths of the namespace are relative, like cflib has them."""

    def __init__(self, wifi, namespace, values):
        self._wifi = wifi
        self.namespace = namespace
        self.values = dict(values)
        self.endpoint = SimpleNamespace(path=ENDPOINT_PATH)

    def path(self, path):
        return '%s.%s' % (self.namespace, path)

    def get(self, path, timeout=None):
        if path == 'password':
            raise EndpointError(ApiserviceErrorCode.OPERATION_NOT_SUPPORTED, 'password is write only')
        return self.values[path]

    def set(self, path, value, value_type=None, timeout=None, *, stored=False, secret=False):
        self._wifi.check_trusted()
        self._wifi.calls.append(('set', path))
        if self.namespace == 'wifi' and path == 'country' and value not in COUNTRIES:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'unknown country')
        self.values[path] = value


class FakeContracts:
    """What camera_wifi.Contracts is on a Crazyflie: the contracts of the fake Wifi, and a store for the scripts"""

    def __init__(self, wifi):
        self.wifi = FakeContract(wifi, 'wifi', {'mode': 0, 'ssid': b'', 'ap_channel': 6, 'fail_reason': 0,
                                                'country': 'WW', 'rssi': 0, 'channel': 0, 'channel_width': 0,
                                                'center_freq': 0, 'ap_clients': 0})
        self.network = FakeContract(wifi, 'network', {'ipv4.mode': 1})
        self.storage = FakeStorage(None)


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
                 scan_seconds=0.15, join_seconds=0.2, join_state=None, has_address=False, trusted=True):
        self.endpoint = endpoint
        self.trusted = trusted
        self.contracts = FakeContracts(self)
        self._has_address = has_address
        self._access_point = False
        self._access_points = list(access_points)
        self._passwords = dict(passwords or {})
        self._scan_fails = scan_fails
        self._scan_seconds = scan_seconds
        self._join_seconds = join_seconds
        self._state = join_state if join_state is not None else WifiState.DISCONNECTED
        self._ssid = b''
        self._password = ''
        self._country = 'WW'
        self.calls = []

    def check_trusted(self):
        """The Crazyflie only takes a change of the Wifi over USB"""
        if not self.trusted:
            raise TrustedLinkRequiredError(ApiserviceErrorCode.ACCESS_DENIED, 'needs a trusted link')

    def scan(self, timeout=15.0):
        self.check_trusted()
        self.calls.append(('scan',))
        if self._access_point:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'the deck runs an AP')
        if self._scan_seconds > timeout:
            time.sleep(timeout)
            raise TimeoutError('The scan did not finish within %s s' % timeout)
        time.sleep(self._scan_seconds)
        if self._scan_fails:
            raise WifiScanError('The scan failed on the deck')
        # The deck scans the channels of its country, which a scan takes while the deck is not on a network
        self._country = self.contracts.wifi.values['country']
        found = [AccessPoint(ap[0].encode(), ap[1], ap[2], WifiAuth(ap[3]),
                             bytes(int(part, 16) for part in ap[4].split(':')), *_width_and_center(ap))
                 for ap in self._access_points if ap[2] in country_channels(self._country)]
        return sorted(found, key=lambda ap: ap.rssi, reverse=True)

    def set_credentials(self, ssid, password):
        # The password is not recorded, like on the deck, which never gives it back
        self.check_trusted()
        self.calls.append(('set_credentials', ssid))
        ssid = ssid.encode('utf-8') if isinstance(ssid, str) else bytes(ssid)
        if not 1 <= len(ssid) <= 32:
            raise _error(ApiserviceErrorCode.INVALID_VALUE, 'SSID must be 1 to 32 bytes')
        if password and not (8 <= len(password) <= 63 and all(' ' <= c <= '~' for c in password)):
            raise _error(ApiserviceErrorCode.INVALID_VALUE,
                         'password must be empty or 8 to 63 printable ASCII characters')
        self._ssid, self._password = ssid, password
        self.contracts.wifi.values['ssid'] = ssid

    def connect(self, timeout=30.0):
        self.check_trusted()
        self.calls.append(('connect',))
        wifi, network = self.contracts.wifi.values, self.contracts.network.values
        self._ssid = wifi['ssid']
        self._password = wifi.get('password', self._password)
        if not self._ssid:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'no SSID set')
        access_point = wifi['mode'] == 1
        if access_point and wifi['ap_channel'] not in ap_channels(wifi['country']):
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'the channel is not one of the country')
        self._country = wifi['country']
        # The checks the deck makes of the settings together
        if network['ipv4.mode'] == 1 and access_point:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'auto needs a DHCP server on the network')
        if network['ipv4.mode'] == 3 and not access_point:
            raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'server mode needs an access point')
        if network['ipv4.mode'] in (2, 3):
            if not network.get('ipv4.static_prefix_len'):
                raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'no prefix length set')
            address = ipaddress.IPv4Address(network['ipv4.static_address'])
            subnet = ipaddress.IPv4Network('%s/%d' % (address, network['ipv4.static_prefix_len']), strict=False)
            if address in (subnet.network_address, subnet.broadcast_address):
                raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'the address is not a host address')
            gateway = ipaddress.IPv4Address(network.get('ipv4.static_gateway', b'\0\0\0\0'))
            if int(gateway) and (gateway not in subnet or gateway == address):
                raise _error(ApiserviceErrorCode.COMMAND_REJECTED, 'the gateway is not in the subnet')
        self._state = WifiState.CONNECTING
        self._has_address = False
        if self._join_seconds > timeout:
            time.sleep(timeout)
            self._state = WifiState.DISCONNECTED
            raise TimeoutError('No IP address within %s s' % timeout)
        time.sleep(self._join_seconds)
        self._access_point = access_point
        if access_point:
            self._set_channel(wifi['ap_channel'], 20)       # the own network is 20 MHz wide
            self._state, self._has_address = WifiState.CONNECTED, True
            self._address = IpInfo(IPv4Address(network['ipv4.static_address']), IPv4Address('255.255.255.0'),
                                   IPv4Address('0.0.0.0'), IPv4Address('0.0.0.0'))
            return self._address.ip
        known = [ap for ap in self._access_points if ap[0].encode() == self._ssid
                 and ap[2] in country_channels(self._country)]
        reason = None
        if not known:
            reason = WifiFailReason.AP_NOT_FOUND
        else:
            needed = '' if known[0][3] == WifiAuth.OPEN else self._passwords.get(self._ssid.decode(), self.PASSWORD)
            if bool(self._password) != bool(needed):
                # The deck only looks for a network that takes what it has, a password or none
                reason = WifiFailReason.AP_NOT_FOUND
            elif self._password != needed:
                reason = WifiFailReason.AUTHENTICATION_FAILED
        if reason is not None:
            self._state = WifiState.FAILED     # the real one keeps retrying until it is told to disconnect
            self.contracts.wifi.values['fail_reason'] = int(reason)
            raise WifiConnectError(reason)
        self._state, self._has_address = WifiState.CONNECTED, True
        self._set_channel(known[0][2], _width_and_center(known[0])[0])
        if network['ipv4.mode'] == 2:
            self._address = IpInfo(IPv4Address(network['ipv4.static_address']),
                                   IPv4Address(ipaddress.IPv4Network(
                                       '0.0.0.0/%d' % network['ipv4.static_prefix_len']).netmask),
                                   IPv4Address(network['ipv4.static_gateway']), IPv4Address(network['ipv4.static_dns']))
        else:
            self._address = self.IP_INFO
        return self._address.ip

    def _set_channel(self, channel, width):
        self.contracts.wifi.values.update(channel=channel, channel_width=width,
                                          center_freq=_width_and_center((None, None, channel, None, None, width))[1])

    def lose_network(self):
        """The network the deck is on goes away, as the deck reports it: failed, lost, and no address"""
        self.contracts.wifi.values.update(channel=0, channel_width=0, center_freq=0, ap_clients=0,
                                          fail_reason=int(WifiFailReason.LOST))
        self._state = WifiState.FAILED
        self._has_address = False

    def disconnect(self):
        self.check_trusted()
        self.calls.append(('disconnect',))
        self.contracts.wifi.values.update(channel=0, channel_width=0, center_freq=0, ap_clients=0)
        self._state = WifiState.DISCONNECTED
        self._has_address = False
        self._access_point = False

    def set_country(self, code):
        self.contracts.wifi.set('country', code, ValueType.STRING)

    def country(self):
        return self.contracts.wifi.get('country')

    def state(self):
        return self._state

    def ip_info(self):
        if self._state != WifiState.CONNECTED or not self._has_address:
            return self.NO_ADDRESS
        return getattr(self, '_address', self.IP_INFO)
