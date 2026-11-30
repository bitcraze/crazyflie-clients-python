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
The settings of the camera deck, read and written through the API service of the Crazyflie.

This is the part that knows what the camera deck's settings are called, what type they have and how the
values of the UI are turned into what the deck wants. It has no Qt in it, so it can be used from scripts and
later moved into cflib. The Qt side of it is in the client, and the rules of the deck are also checked here
before anything is sent, so the user gets a clear message.

The rules are the ones of the camera deck firmware (src/camera/camera_api.c, camera.c, camera_sensor.c).
Tested on a real camera deck (Nov 2026): reading and writing the settings, including anti-flicker and the frame rate.
What is not confirmed is marked with TODO(hardware test) below. The Wifi of the deck is in camera_wifi.py.
"""

import logging
import struct
from collections import namedtuple
from enum import IntEnum

__author__ = 'Bitcraze AB'
__all__ = ['API_SERVICE_AVAILABLE', 'ENDPOINT_PATH', 'CameraDeck', 'CameraDeckError', 'Framing', 'check_framing',
           'valid_scales', 'SETTINGS', 'FRAME_RATE_MIN', 'FRAME_RATE_NO_LIMIT']

logger = logging.getLogger(__name__)

try:
    from cflib.crazyflie.apiservice import (ApiserviceBusyError, ApiserviceDisconnectedError, ApiserviceError,
                                            ApiserviceErrorCode, ApiserviceTimeoutError, EndpointError,
                                            EndpointNotReadyError, UnknownEndpointError, ValueType)
    API_SERVICE_AVAILABLE = True
except ImportError:
    # A cflib without the API service: the camera deck settings are not available, nothing else is affected
    API_SERVICE_AVAILABLE = False

    class ApiserviceError(Exception):
        pass

    class EndpointError(ApiserviceError):
        code = None
        detail = None

    ApiserviceBusyError = ApiserviceDisconnectedError = ApiserviceTimeoutError = UnknownEndpointError = \
        EndpointNotReadyError = ApiserviceError
    ApiserviceErrorCode = None

    class ValueType(IntEnum):
        BOOL = 0x01
        U8 = 0x10
        U16 = 0x12
        U32 = 0x14
        BYTES = 0x21

# The camera deck is an endpoint of the API service of the Crazyflie
ENDPOINT_PATH = 'deck:bcCam'
ANTI_FLICKER_PATH = 'camera.anti_flicker'
MAINS_FREQUENCY_PATH = 'camera.mains_frequency'

# The view of the sensor that the picture is cut from, (0, 0) is the top left corner
VIEW_WIDTH = 1280
VIEW_HEIGHT = 720
# The position and size of the crop window are even. The encoder works on blocks of 16 x 8 pixels, so the size is
# a multiple of 16 x 8 times how much the picture is skipped, binned and scaled down.
CROP_POSITION_STEP = 2
CROP_WIDTH_STEP = 16
CROP_HEIGHT_STEP = 8
MAX_SKIP = 4
MAX_SCALE = 4
# TODO(hardware test): the smallest output size that works is not known, this is what the sensor's scaler can do
MIN_OUTPUT_SIZE = (56, 42)

# The exposure is in microseconds, the deck rounds it to a whole number of sensor rows. 800 ms is the longest the
# deck accepts, the shortest is a guess.
EXPOSURE_MAX_US = 800000
EXPOSURE_MIN_US = 100

# The ceiling on the frame rate, in frames per second. The deck runs slower when the framing cannot go that fast or
# the exposure is longer than a frame, and a high value means no ceiling: 65535 is what it starts with.
FRAME_RATE_MIN = 2
FRAME_RATE_NO_LIMIT = 65535
# From here on a ceiling that the deck reports is shown as no limit
FRAME_RATE_NO_LIMIT_FROM = 1000

# The mains frequencies that anti-flicker can work for
MAINS_FREQUENCIES = (50, 60)

# White balance gains are 0x100 for 1.0 times, up to 0x3FF
# TODO(hardware test): the scale of the gain is assumed, not confirmed
GAIN_UNIT = 256
GAIN_MAX_RAW = 0x3FF
GAIN_MAX = GAIN_MAX_RAW / GAIN_UNIT

FRAMING_BYTES = 14


class Framing(namedtuple('Framing', 'crop skip binning scale')):
    """Crop (x, y, width, height), and skip, binning and scale as (x, y) factors. They are set together."""

    @classmethod
    def default(cls):
        return cls((0, 0, VIEW_WIDTH, VIEW_HEIGHT), (1, 1), (1, 1), (1, 1))

    def pack(self):
        """The 14 bytes of camera.framing"""
        return struct.pack('<4H6B', *self.crop, *self.skip, *self.binning, *self.scale)

    @classmethod
    def unpack(cls, data):
        if len(data) != FRAMING_BYTES:
            raise ValueError('framing takes %d bytes, got %d' % (FRAMING_BYTES, len(data)))
        values = struct.unpack('<4H6B', bytes(data))
        return cls(values[0:4], values[4:6], values[6:8], values[8:10])

    def output_size(self):
        """The size of the picture that comes out"""
        x, y, width, height = self.crop
        return (width // (self.skip[0] * self.binning[0] * self.scale[0]),
                height // (self.skip[1] * self.binning[1] * self.scale[1]))


def check_framing(framing):
    """The reason the deck would not accept the framing, None if it would. The same rules as the firmware."""
    x, y, width, height = framing.crop
    skip, binning, scale = framing.skip, framing.binning, framing.scale
    if not all(1 <= f <= MAX_SKIP for f in skip):
        return 'skip %dx%d: each must be 1 to %d' % (skip[0], skip[1], MAX_SKIP)
    if not 1 <= binning[0] <= 2 or binning[1] != 1:
        return 'binning %dx%d: x must be 1 or 2, y must be 1' % binning
    if binning[0] == 2 and skip[0] != 1:
        return 'binning x 2 needs skip x 1'
    if not all(1 <= f <= MAX_SCALE for f in scale):
        return 'scale %dx%d: each must be 1 to %d' % (scale[0], scale[1], MAX_SCALE)
    if binning[0] == 2 and scale[0] == MAX_SCALE and x % (4 * MAX_SCALE) != 0:
        return 'crop x must be a multiple of %d at binning 2, scale 4' % (4 * MAX_SCALE)
    if (x | y | width | height) & 1:
        return 'crop x, y, width and height must be even'
    if width == 0 or height == 0 or x + width > VIEW_WIDTH or y + height > VIEW_HEIGHT:
        return 'crop must lie within %dx%d' % (VIEW_WIDTH, VIEW_HEIGHT)
    div_x = skip[0] * binning[0] * scale[0]
    div_y = skip[1] * binning[1] * scale[1]
    if width % (CROP_WIDTH_STEP * div_x) != 0 or height % (CROP_HEIGHT_STEP * div_y) != 0:
        return 'crop size must be multiples of %dx%d (16x8*skip*bin*scale)' % (
            CROP_WIDTH_STEP * div_x, CROP_HEIGHT_STEP * div_y)
    return None


def valid_scales(width, height, skip=(1, 1), binning=(1, 1)):
    """The factors the picture can be scaled down by, the same on both axes, for a crop window of this size"""
    return [scale for scale in range(1, MAX_SCALE + 1)
            if check_framing(Framing((0, 0, width, height), skip, binning, (scale, scale))) is None
            and width // (skip[0] * binning[0] * scale) >= MIN_OUTPUT_SIZE[0]
            and height // (skip[1] * binning[1] * scale) >= MIN_OUTPUT_SIZE[1]]


class CameraDeckError(Exception):
    """Something went wrong with a setting. The message can be shown to the user.

    kind is one of 'unavailable' (the deck does not have the setting), 'rejected' (the value was not accepted),
    'busy' (not now, for example auto exposure has to be off), 'timeout' (no answer, it may or may not have been
    applied), 'disconnected' and 'error'.
    """

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


Setting = namedtuple('Setting', 'name path type to_wire from_wire')


def _identity(value):
    return value


def _fps_to_wire(fps):
    if fps is None:
        return FRAME_RATE_NO_LIMIT
    if fps < FRAME_RATE_MIN:
        raise CameraDeckError('rejected', 'the frame rate limit must be at least %d' % FRAME_RATE_MIN)
    return min(int(fps), FRAME_RATE_NO_LIMIT)


def _fps_from_wire(raw):
    return None if raw >= FRAME_RATE_NO_LIMIT_FROM else raw


def _gain_to_wire(multiplier):
    return min(max(round(multiplier * GAIN_UNIT), 0), GAIN_MAX_RAW)


# What the UI calls the settings that the deck has so far, see camera_api.c. The values are the ones of the UI:
# 'color' or 'grayscale', times for the gains, microseconds for the exposure, a Framing.
# Anti-flicker is made of two settings of the deck, camera.anti_flicker and camera.mains_frequency, and the UI has them
# as one with the values 'off', '50hz' and '60hz', see CameraDeck.
# The frame rate is only read. The ceiling on it is None for no ceiling.
SETTINGS = {s.name: s for s in (
    Setting('color_mode', 'camera.color', ValueType.BOOL,
            lambda value: value == 'color', lambda raw: 'color' if raw else 'grayscale'),
    Setting('framing', 'camera.framing', ValueType.BYTES, lambda value: value.pack(), Framing.unpack),
    Setting('auto_exposure', 'camera.auto_exposure', ValueType.BOOL, bool, bool),
    Setting('exposure_time', 'camera.exposure', ValueType.U32, int, int),
    Setting('anti_flicker_force_min', 'camera.anti_flicker_force_min', ValueType.BOOL, bool, bool),
    Setting('max_frame_rate', 'camera.max_frame_rate', ValueType.U16, _fps_to_wire, _fps_from_wire),
    Setting('frame_rate', 'camera.frame_rate', ValueType.U16, None, int),
    Setting('auto_white_balance', 'camera.auto_white_balance', ValueType.BOOL, bool, bool),
    Setting('wb_gain_red', 'camera.red_gain', ValueType.U16, _gain_to_wire, lambda raw: raw / GAIN_UNIT),
    Setting('wb_gain_blue', 'camera.blue_gain', ValueType.U16, _gain_to_wire, lambda raw: raw / GAIN_UNIT),
)}


def _translate(error):
    """Turn what the API service raises into a CameraDeckError with a message for the user"""
    if isinstance(error, CameraDeckError):
        return error
    if isinstance(error, EndpointError):
        detail = error.detail or str(error)
        code = error.code
        if ApiserviceErrorCode is not None and code == ApiserviceErrorCode.UNKNOWN_PATH:
            return CameraDeckError('unavailable', 'Not available in this firmware yet')
        if ApiserviceErrorCode is not None and code == ApiserviceErrorCode.BUSY:
            return CameraDeckError('busy', detail)
        return CameraDeckError('rejected', detail)
    if isinstance(error, ApiserviceTimeoutError):
        return CameraDeckError('timeout', 'No answer from the camera deck, the change may or may not have been made')
    if isinstance(error, EndpointNotReadyError):
        return CameraDeckError('busy', 'The camera deck is not ready. Is it powered and connected to the Crazyflie? '
                                       'It can take a moment after it is switched on.')
    if isinstance(error, ApiserviceBusyError):
        return CameraDeckError('busy', 'The camera deck is busy, try again')
    if isinstance(error, ApiserviceDisconnectedError):
        return CameraDeckError('disconnected', 'Not connected to the Crazyflie')
    return CameraDeckError('error', str(error))


class CameraDeck:
    """The settings of a camera deck, given the API service endpoint of it (cf.apiservice.endpoint(...)).

    The calls block, up to the timeout of the API service, and cannot be made from the callbacks of cflib, so a
    UI has to call them from a thread of its own.
    """

    def __init__(self, endpoint):
        self._endpoint = endpoint
        self._exposure_ok = None

    @classmethod
    def from_crazyflie(cls, cf):
        """The camera deck of a connected Crazyflie, None if it has none or the firmware has no API service"""
        try:
            return cls(cf.apiservice.endpoint(ENDPOINT_PATH))
        except (AttributeError, UnknownEndpointError):
            return None
        except ApiserviceError as e:
            logger.warning('Could not look for the camera deck: %s', e)
            return None

    def _setting(self, name):
        try:
            return SETTINGS[name]
        except KeyError:
            raise CameraDeckError('unavailable', 'Not available in this firmware yet')

    def _check_exposure_type(self):
        """The firmware takes the exposure in microseconds, a 32 bit value. The first firmware took sensor rows, as
        a 16 bit value, and it would be set wrong."""
        if self._exposure_ok is None:
            self._exposure_ok = self._endpoint.get_typed(SETTINGS['exposure_time'].path).type == ValueType.U32
        if not self._exposure_ok:
            raise CameraDeckError('unavailable',
                                  'The exposure of this firmware is in another unit, update the camera deck')

    def get(self, name):
        """The value of a setting, as the UI has it"""
        if name == 'anti_flicker':
            return self._get_anti_flicker()
        setting = self._setting(name)
        try:
            if name == 'exposure_time':
                self._check_exposure_type()
            return setting.from_wire(self._endpoint.get(setting.path))
        except (ApiserviceError, ValueError) as e:
            raise _translate(e)

    def set(self, name, value):
        """Change a setting, the value is the one of the UI. Raises CameraDeckError."""
        if name == 'anti_flicker':
            return self._set_anti_flicker(value)
        setting = self._setting(name)
        if setting.to_wire is None:
            raise CameraDeckError('rejected', 'This is only read from the camera deck')
        if name == 'exposure_time' and not EXPOSURE_MIN_US <= value <= EXPOSURE_MAX_US:
            raise CameraDeckError('rejected', 'exposure must be %d us to %d ms' % (
                EXPOSURE_MIN_US, EXPOSURE_MAX_US // 1000))
        if name == 'framing':
            reason = check_framing(value)
            if reason:
                raise CameraDeckError('rejected', reason)
        try:
            if name == 'exposure_time':
                self._check_exposure_type()
            self._endpoint.set(setting.path, setting.to_wire(value), setting.type)
        except (ApiserviceError, ValueError) as e:
            raise _translate(e)

    def _get_anti_flicker(self):
        try:
            if not self._endpoint.get(ANTI_FLICKER_PATH):
                return 'off'
            return '%dhz' % self._endpoint.get(MAINS_FREQUENCY_PATH)
        except (ApiserviceError, ValueError) as e:
            raise _translate(e)

    def _set_anti_flicker(self, value):
        if value not in ('off', '50hz', '60hz'):
            raise CameraDeckError('rejected', 'anti-flicker is off, 50hz or 60hz')
        try:
            if value != 'off':
                self._endpoint.set(MAINS_FREQUENCY_PATH, int(value[:2]), ValueType.U8)
            self._endpoint.set(ANTI_FLICKER_PATH, value != 'off', ValueType.BOOL)
        except (ApiserviceError, ValueError) as e:
            raise _translate(e)

    def apply(self, name, value):
        """Change a setting and return the value the deck has afterwards. It can be a little different from what
        was asked for: the deck rounds the exposure to a whole number of sensor rows."""
        self.set(name, value)
        try:
            return self.get(name)
        except CameraDeckError as e:
            logger.warning('Could not read back %s: %s', name, e)
            return value

    def set_framing(self, crop=None, scale=None):
        """Change the crop window (x, y, width, height) and/or the scale factor, and keep the rest of the framing
        as it is on the deck. Returns the framing the deck has afterwards."""
        framing = self.get('framing')
        if crop is not None:
            framing = framing._replace(crop=tuple(crop))
        if scale is not None:
            framing = framing._replace(scale=(scale, scale))
        return self.apply('framing', framing)

    def read_all(self):
        """Read every setting the client knows. Returns the values and the names of the settings the deck does not
        have (yet), and the problems with the others as CameraDeckError."""
        values, unavailable, errors = {}, set(), {}
        for name in list(SETTINGS) + ['anti_flicker']:
            try:
                values[name] = self.get(name)
            except CameraDeckError as e:
                if e.kind == 'unavailable':
                    unavailable.add(name)
                else:
                    errors[name] = e
        return values, unavailable, errors
