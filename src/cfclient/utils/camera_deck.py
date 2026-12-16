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
The settings of the camera deck, as the UI has them, on top of cf.camera of cflib.

cflib (cflib.crazyflie.camera) does the exchange with the deck: the paths, the types on the wire and the framing and
zones as bytes. This is the part between it and the UI: it turns the values of the UI into what the deck wants (a gain
as a multiplier, anti-flicker as one setting, "no limit" for the frame rate), checks the rules of the deck before
anything is sent so the user gets a clear message, and turns what cflib raises into a CameraDeckError. It has no Qt
in it. The Wifi of the deck is in camera_wifi.py.

A setting that this cflib or the firmware of the deck does not have is reported as not
available, and the panel greys it out.

The rules are the ones of the camera deck firmware (src/camera/camera_api.c, camera.c, camera_sensor.c).
"""

import logging
from collections import namedtuple

from cflib.crazyflie.apiservice import (AmbiguousContractError, ApiserviceBusyError, ApiserviceDisconnectedError,
                                        ApiserviceError, ApiserviceErrorCode, ApiserviceTimeoutError,
                                        ContractNotFoundError, CrazyflieApiserviceError,
                                        EndpointError, FirmwareErrno,
                                        EndpointNotReadyError, TrustedLinkRequiredError, UnexpectedResponseError,
                                        UnknownEndpointError)
from cflib.crazyflie.apiservice import ValueType
from cflib.crazyflie.apiservice_codec import MalformedValueError
from cflib.crazyflie.camera import (CAMERA_CONTRACT, GAMMA_INPUTS, CameraFraming, CameraNotFoundError, Factor,
                                    LensShadingGains, Rect, Rgb)

from cfclient.utils.stream_health import COUNTER_PATHS, DeckCounters

__author__ = 'Bitcraze AB'
__all__ = ['CAMERA_CONTRACT', 'CAMERA_CONTRACT_0_2', 'binning_excludes_rows',
           'CameraDeck', 'CameraDeckError', 'CameraFraming', 'DEFAULT_FRAMING', 'check_framing',
           'crop_steps', 'output_size', 'WIFI_SCRIPT', 'GAMMA_INPUTS', 'LensShadingGains', 'Rgb', 'valid_scales',
           'SETTINGS', 'FRAME_RATE_MIN', 'FRAME_RATE_NO_LIMIT']

logger = logging.getLogger(__name__)

# The script that remembers a Wifi network in the Crazyflie, see camera_wifi.py. It is not one of the camera settings,
# and sorts before them, so that the deck is on the network when they are set.
WIFI_SCRIPT = 'cfc.0_wifi'
# The Crazyflie passed the request on and the deck did not answer, or could not be reached: it has stopped, and only
# restarting it helps
NO_ANSWER_ERRNOS = frozenset((FirmwareErrno.ETIMEDOUT, FirmwareErrno.EIO, FirmwareErrno.ECONNRESET,
                              FirmwareErrno.ENOTCONN))
NO_ANSWER_MESSAGE = 'The camera deck does not answer. Switch the Crazyflie off and on to restart it.'
NOT_READY_MESSAGE = ('The camera deck is not ready. Is it powered and connected to the Crazyflie? It can take a '
                     'moment after it is switched on.')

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

# The exposure is in microseconds, 0 to 800 ms as the contract has it. The deck rounds it to a whole number of sensor
# rows and makes it at least one row, so the shortest is one row, which depends on the framing.
EXPOSURE_MAX_US = 800000
EXPOSURE_MIN_US = 0

# The ceiling on the frame rate, in frames per second. The deck runs slower when the framing cannot go that fast or
# the exposure is longer than a frame, and a high value means no ceiling: 65535 is what it starts with.
FRAME_RATE_MIN = 2
FRAME_RATE_NO_LIMIT = 65535
# From here on a ceiling that the deck reports is shown as no limit
FRAME_RATE_NO_LIMIT_FROM = 1000

# White balance gains are 0x100 for 1.0 times, up to 0x3FF
GAIN_UNIT = 256
GAIN_MAX_RAW = 0x3FF
GAIN_MAX = GAIN_MAX_RAW / GAIN_UNIT

# The gain of the sensor before the picture is made, in sixteenths (16 is 1x), as camera.gain_analog has it, and the
# digital gain after it, which is 1, 2 or 4. Both are refused while auto exposure is on.
GAIN_ANALOG_UNIT = 16
GAIN_ANALOG_MIN = 17
GAIN_ANALOG_MAX = 256
GAIN_DIGITAL_VALUES = (1, 2, 4)

# What auto exposure steers to and how, see the camera.auto_exposure_* paths of the firmware. The brightness is on a
# scale of 0 to 255. The two ranges are distances from the target, up to 127. The speed is the sensor's own scale
# where 15 is the fastest. The longest exposure is in flicker periods, and the metering zones are a grid of 4 x 4
# with a weight of 0 to 3 each, row by row from the top left.
AE_TARGET_MAX = 255
AE_RANGE_MAX = 127
AE_SPEED_MAX = 15
AE_PERIODS_MIN = 1
AE_PERIODS_MAX = 32
AE_ZONE_COUNT = 16
AE_ZONE_COLUMNS = 4
AE_ZONE_WEIGHT_MAX = 3
# What a camera deck starts with, for going back to it
AE_DEFAULTS = {'ae_target': 64, 'ae_detect_range': 8, 'ae_converge_range': 4, 'ae_speed': 8, 'ae_max_periods': 16,
               'ae_zones': (1,) * AE_ZONE_COUNT}

# What auto white balance steers by, see the camera.auto_white_balance_* paths of the firmware
AWB_SPEED_MAX = 255
AWB_FINE_SPEED_MAX = 7
AWB_TOLERANCE_MAX = 15
AWB_MIN_BRIGHTNESS_MAX = 31
AWB_MAX_BRIGHTNESS_MAX = 255

# The saturation is 128 for the color as it is, 0 for gray
SATURATION_UNIT = 128
SATURATION_MAX_RAW = 255
SATURATION_MAX = SATURATION_MAX_RAW / SATURATION_UNIT
SHARPNESS_MAX = 1023
NOISE_REDUCTION_STRENGTH_MAX = 63
# The quality of the JPEG encoder: higher is a better picture and larger frames. Setting it restarts the encoder.
JPEG_QUALITY_MIN = 1
JPEG_QUALITY_MAX = 100

# The color matrix is 3 rows (Y, Cb, Cr) of 3 factors (red, green, blue), 256 is 1. The gamma curve is the output for
# each of GAMMA_INPUTS. The lens shading gains are 4 quadrants for each of the 4 colors of the sensor.
COLOR_MATRIX_SIZE = 3
COLOR_MATRIX_MIN = -1024
COLOR_MATRIX_MAX = 1023
GAMMA_MAX = 255
LENS_SHADING_QUADRANTS = 4
LENS_SHADING_GAIN_MAX = 127

# What a camera deck starts with, for going back to it: the reset values of the sensor, read from a deck that had just
# been switched on, and the color matrix and JPEG quality of the firmware
PICTURE_DEFAULTS = {
    'jpeg_quality': 40,
    'awb_speed': 120,
    'awb_fine_speed': 2,
    'awb_tolerance': 0,
    'awb_min_brightness': 5,
    'awb_max_brightness': 208,
    'color_matrix': ((77, 150, 29), (-129, -255, 384), (384, -321, -63)),
    'saturation': 1.0,
    'sharpness': 128,
    'noise_reduction': True,
    'noise_reduction_strength': 18,
    'gamma': (0, 31, 45, 63, 78, 90, 110, 126, 142, 156, 180, 201, 221, 238, 255),
    'lens_shading': False,
    'lens_shading_gains': LensShadingGains(*((0,) * LENS_SHADING_QUADRANTS,) * 4),
}

# The whole view, nothing skipped, binned or scaled
DEFAULT_FRAMING = CameraFraming(Rect(0, 0, VIEW_WIDTH, VIEW_HEIGHT))


def output_size(framing):
    """The size of the picture that comes out, (width, height)"""
    x, y, width, height = framing.crop
    return (width // (framing.skip[0] * framing.binning[0] * framing.scale[0]),
            height // (framing.skip[1] * framing.binning[1] * framing.scale[1]))


def binning_excludes_rows(version):
    """Whether binning refuses skipping of rows too, and not only of columns, on a deck with this version of the
    camera contract (firmware faf07c5 and later, contract 0.2)"""
    return tuple(version) >= (0, 2)


def check_framing(framing, version=(0, 1)):
    """The reason the deck would not accept the framing, None if it would. The same rules as the firmware, of the
    version of the camera contract that the deck has."""
    x, y, width, height = framing.crop
    skip, binning, scale = framing.skip, framing.binning, framing.scale
    if not all(1 <= f <= MAX_SKIP for f in skip):
        return 'skip %dx%d: each must be 1 to %d' % (skip[0], skip[1], MAX_SKIP)
    if not 1 <= binning[0] <= 2 or binning[1] != 1:
        return 'binning %dx%d: x must be 1 or 2, y must be 1' % binning
    if binning_excludes_rows(version):
        if binning[0] == 2 and (skip[0] != 1 or skip[1] != 1):
            return 'binning x 2 needs skip x and y 1'
    elif binning[0] == 2 and skip[0] != 1:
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


def crop_steps(skip=(1, 1), binning=(1, 1)):
    """The steps of the width and the height of the crop window: the 16 x 8 blocks of the encoder, times what the
    sensor skips and bins. The scale is not in it, as the sizes that the scale allows are picked from these."""
    return CROP_WIDTH_STEP * skip[0] * binning[0], CROP_HEIGHT_STEP * skip[1] * binning[1]


def valid_scales(width, height, skip=(1, 1), binning=(1, 1), x=0):
    """The factors the picture can be scaled down by, the same on both axes, for a crop window of this size that
    starts x from the left"""
    return [scale for scale in range(1, MAX_SCALE + 1)
            if check_framing(CameraFraming(Rect(x, 0, width, height), Factor(*skip), Factor(*binning),
                                           Factor(scale, scale))) is None
            and width // (skip[0] * binning[0] * scale) >= MIN_OUTPUT_SIZE[0]
            and height // (skip[1] * binning[1] * scale) >= MIN_OUTPUT_SIZE[1]]


class CameraDeckError(Exception):
    """Something went wrong with a setting. The message can be shown to the user.

    kind is one of 'unavailable' (the deck does not have the setting), 'rejected' (the value was not accepted),
    'busy' (not now, for example auto exposure has to be off), 'timeout' (no answer, it may or may not have been
    applied), 'disconnected', 'usb_required' (the Wifi can only be changed over USB) and 'error'.
    """

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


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


def _analog_gain_to_wire(multiplier):
    return min(max(round(multiplier * GAIN_ANALOG_UNIT), GAIN_ANALOG_MIN), GAIN_ANALOG_MAX)


def _zones_to_lib(weights):
    """The 16 weights of the UI, row by row from the top left, as the 4 rows of 4 that cflib takes"""
    weights = tuple(int(weight) for weight in weights)
    if len(weights) != AE_ZONE_COUNT or not all(0 <= weight <= AE_ZONE_WEIGHT_MAX for weight in weights):
        raise CameraDeckError('rejected', 'the metering zones are %d weights of 0 to %d' % (
            AE_ZONE_COUNT, AE_ZONE_WEIGHT_MAX))
    if not any(weights):
        raise CameraDeckError('rejected', 'at least one metering zone has to count')
    return tuple(weights[row * AE_ZONE_COLUMNS:(row + 1) * AE_ZONE_COLUMNS]
                 for row in range(AE_ZONE_COUNT // AE_ZONE_COLUMNS))


def _zones_from_lib(rows):
    return tuple(weight for row in rows for weight in row)


def _framing_to_lib(framing):
    """The framing with the types of cflib, as the UI can give it as plain tuples"""
    crop, skip, binning, scale = framing
    return CameraFraming(Rect(*crop), Factor(*skip), Factor(*binning), Factor(*scale))


def _saturation_to_wire(multiplier):
    return min(max(round(multiplier * SATURATION_UNIT), 0), SATURATION_MAX_RAW)


def _matrix_to_lib(rows):
    return tuple(tuple(int(factor) for factor in row) for row in rows)


def _gamma_to_lib(curve):
    return tuple(int(output) for output in curve)


def _lens_gains_to_lib(gains):
    return LensShadingGains(*(tuple(int(gain) for gain in color) for color in gains))


# What the UI calls the settings of the camera deck, and which setting of cf.camera it is (the attribute), with how the
# value of the UI is turned into the one of cflib and back. The values of the UI are 'color' or 'grayscale', times for
# the gains, microseconds for the exposure, and a CameraFraming. to_lib is None for a setting that is only read.
# Anti-flicker is made of two settings of cflib, anti_flicker and mains_frequency, and the UI has them as one with the
# values 'off', '50hz' and '60hz', see CameraDeck.
# The frame rate is only read. The ceiling on it is None for no ceiling.
Setting = namedtuple('Setting', 'name attribute to_lib from_lib')

SETTINGS = {s.name: s for s in (
    Setting('color_mode', 'color', lambda value: value == 'color', lambda raw: 'color' if raw else 'grayscale'),
    Setting('framing', 'framing', _framing_to_lib, _identity),
    Setting('mirror', 'mirror', bool, bool),
    Setting('flip', 'flip', bool, bool),
    Setting('auto_exposure', 'auto_exposure', bool, bool),
    Setting('exposure_time', 'exposure', int, int),
    Setting('gain', 'gain_analog', _analog_gain_to_wire, lambda raw: raw / GAIN_ANALOG_UNIT),
    Setting('gain_digital', 'gain_digital', int, int),
    Setting('ae_target', 'auto_exposure_target', int, int),
    Setting('ae_detect_range', 'auto_exposure_detect_range', int, int),
    Setting('ae_converge_range', 'auto_exposure_converge_range', int, int),
    Setting('ae_speed', 'auto_exposure_speed', int, int),
    Setting('ae_max_periods', 'auto_exposure_max_periods', int, int),
    Setting('ae_zones', 'auto_exposure_zone_weights', _zones_to_lib, _zones_from_lib),
    Setting('ae_brightness', 'auto_exposure_brightness', None, int),
    Setting('anti_flicker_force_min', 'anti_flicker_force_min', bool, bool),
    Setting('max_frame_rate', 'max_frame_rate', _fps_to_wire, _fps_from_wire),
    Setting('frame_rate', 'frame_rate', None, int),
    Setting('auto_white_balance', 'auto_white_balance', bool, bool),
    Setting('wb_gain_red', 'white_balance_red_gain', _gain_to_wire, lambda raw: raw / GAIN_UNIT),
    Setting('wb_gain_blue', 'white_balance_blue_gain', _gain_to_wire, lambda raw: raw / GAIN_UNIT),
    Setting('awb_speed', 'auto_white_balance_speed', int, int),
    Setting('awb_fine_speed', 'auto_white_balance_fine_speed', int, int),
    Setting('awb_tolerance', 'auto_white_balance_tolerance', int, int),
    Setting('awb_min_brightness', 'auto_white_balance_min_brightness', int, int),
    Setting('awb_max_brightness', 'auto_white_balance_max_brightness', int, int),
    Setting('awb_scene_color', 'auto_white_balance_scene_color', None, _identity),
    Setting('color_matrix', 'color_matrix', _matrix_to_lib, _identity),
    Setting('saturation', 'saturation', _saturation_to_wire, lambda raw: raw / SATURATION_UNIT),
    Setting('jpeg_quality', 'jpeg_quality', int, int),
    Setting('sharpness', 'sharpness', int, int),
    Setting('noise_reduction', 'noise_reduction', bool, bool),
    Setting('noise_reduction_strength', 'noise_reduction_strength', int, int),
    Setting('gamma', 'gamma', _gamma_to_lib, _identity),
    Setting('lens_shading', 'lens_shading', bool, bool),
    Setting('lens_shading_gains', 'lens_shading_gains', _lens_gains_to_lib, _identity),
)}

# What cflib raises for a problem with a value or an answer, and not for the link or the deck
LIB_ERRORS = (ApiserviceError, MalformedValueError, ValueError, TypeError)


def _skipped(error):
    """The (endpoint, error) of the endpoints that a search for a contract could not read. cf.camera raises
    CameraNotFoundError from the ContractNotFoundError that has them."""
    skipped = getattr(error, 'skipped', None)
    if skipped is None and error.__cause__ is not None:
        return _skipped(error.__cause__)
    return skipped or ()


def no_answer(error):
    """If an error of cflib says that the deck does not answer. Looking for a contract skips an endpoint that does not
    answer, and then says that no endpoint has the contract, with why in skipped."""
    if isinstance(error, CrazyflieApiserviceError):
        return getattr(error, 'errno', None) in NO_ANSWER_ERRNOS
    return any(no_answer(skipped) for _, skipped in _skipped(error))


def _translate(error):
    """Turn what cflib raises into a CameraDeckError with a message for the user"""
    if isinstance(error, CameraDeckError):
        return error
    if no_answer(error):
        return CameraDeckError('no_answer', NO_ANSWER_MESSAGE)
    if isinstance(error, TrustedLinkRequiredError):
        return CameraDeckError('usb_required', 'Connect to the Crazyflie over USB to change the Wifi of the camera '
                                               'deck')
    if isinstance(error, EndpointError):
        detail = error.detail or str(error)
        code = error.code
        if code == ApiserviceErrorCode.UNKNOWN_PATH:
            return CameraDeckError('unavailable', 'Not available in this firmware yet')
        if code in (ApiserviceErrorCode.BUSY, ApiserviceErrorCode.COMMAND_REJECTED):
            # Not now, for example auto exposure has to be off first
            return CameraDeckError('busy', detail)
        return CameraDeckError('rejected', detail)
    if isinstance(error, UnexpectedResponseError):
        # The setting is of another type on the deck, as in an older firmware: it would be set wrong
        return CameraDeckError('unavailable', 'The camera deck has this in another way than this client, update '
                                              'the camera deck or the client')
    if isinstance(error, CameraNotFoundError) and _skipped(error):
        # The deck is there but did not answer the search, as while it starts up
        return CameraDeckError('busy', NOT_READY_MESSAGE)
    if isinstance(error, (CameraNotFoundError, UnknownEndpointError)):
        return CameraDeckError('unavailable', 'No camera deck found on this Crazyflie')
    if isinstance(error, ApiserviceTimeoutError):
        return CameraDeckError('timeout', 'No answer from the camera deck, the change may or may not have been made')
    if isinstance(error, EndpointNotReadyError):
        return CameraDeckError('busy', NOT_READY_MESSAGE)
    if isinstance(error, ApiserviceBusyError):
        return CameraDeckError('busy', 'The camera deck is busy, try again')
    if isinstance(error, ApiserviceDisconnectedError):
        return CameraDeckError('disconnected', 'Not connected to the Crazyflie')
    return CameraDeckError('error', str(error))


# TODO(lib): cflib ad51426 looks for bcCam.camera@0.1 only, and a 0.x contract matches its own minor version only, so
# it does not find a deck with firmware faf07c5 or later, which has 0.2 (binning refuses skipping of rows as well).
# Until cflib looks for 0.2 itself, the client looks for it when 0.1 is not there, and makes cf.camera use it. Remove
# this, and CAMERA_CONTRACT_0_2, when the cflib pin is bumped.
CAMERA_CONTRACT_0_2 = 'bcCam.camera@0.2'


def _find_binding(cf, camera):
    """The binding of the camera contract of the deck, 0.1 or 0.2. Raises CameraNotFoundError like cf.camera does."""
    vars(camera).pop('binding', None)       # a 0.2 lookup left from an earlier connection
    try:
        return camera.binding()
    except CameraNotFoundError as e:
        if _skipped(e):
            raise

    def binding(timeout=None):
        try:
            return cf.apiservice.contract(CAMERA_CONTRACT_0_2, timeout)
        except (ContractNotFoundError, AmbiguousContractError) as e:
            raise CameraNotFoundError(str(e)) from e

    found = binding()
    camera.binding = binding        # cf.camera finds every setting through binding()
    return found


class CameraDeck:
    """The settings of a camera deck, as the UI has them, given the Camera of cflib (cf.camera).

    The calls block, up to the timeout of the API service, and cannot be made from the callbacks of cflib, so a
    UI has to call them from a thread of its own.
    """

    def __init__(self, camera, storage=None, endpoint_path=None, contract_version=(0, 1)):
        self._camera = camera
        self._storage = storage
        self._endpoint_path = endpoint_path
        self._contract_version = tuple(contract_version)

    @classmethod
    def from_crazyflie(cls, cf):
        """The camera deck of a connected Crazyflie, None if it has none or the firmware has no API service.

        The deck is found by its contract, which it has to answer for. Raises CameraDeckError ('busy' or 'no_answer')
        when a deck is there but did not answer, as while it starts up: try again in a moment."""
        camera = getattr(cf, 'camera', None)
        if camera is None:
            return None
        try:
            binding = _find_binding(cf, camera)
        except CameraNotFoundError as e:
            if _skipped(e):
                raise _translate(e)
            return None
        except ApiserviceError as e:
            logger.warning('Could not look for the camera deck: %s', e)
            return None
        return cls(camera, cf.apiservice.storage, binding.endpoint.path, binding.version)

    @property
    def camera(self):
        return self._camera

    @property
    def contract_version(self):
        """(major, minor) of the camera contract of the deck, which some rules follow"""
        return self._contract_version

    @property
    def endpoint_path(self):
        """The path of the deck in the catalog of the Crazyflie, which is what its scripts are stored for. Kept from
        when the deck was found, so that the store can be used while the deck is not up."""
        if self._endpoint_path is None:
            try:
                self._endpoint_path = self._camera.endpoint().path
            except LIB_ERRORS as e:
                raise _translate(e)
        return self._endpoint_path

    @property
    def storage(self):
        """The API storage of the Crazyflie, where the settings can be kept for the next time the deck comes up"""
        if self._storage is None:
            raise CameraDeckError('unavailable', 'This Crazyflie cannot store settings')
        return self._storage

    def stored(self, name):
        """A script of settings to store in the Crazyflie for the deck, to record() into. Nothing is written until it
        is committed. Raises CameraDeckError."""
        try:
            return self.storage.stored(self._camera.endpoint(), name)
        except LIB_ERRORS as e:
            raise _translate(e)

    def stream_counters(self):
        """The stream counters of the deck, a DeckCounters of the frames since it booted. Raises CameraDeckError,
        'unavailable' for a firmware without them."""
        try:
            return DeckCounters(*(getattr(self._camera, path).get() for path in COUNTER_PATHS))
        except LIB_ERRORS as e:
            error = _translate(e)
            if error.kind == 'unavailable':
                raise CameraDeckError('unavailable', 'This camera deck firmware does not count the frames of the '
                                                     'stream')
            raise error

    def record(self, script, name, value):
        """Add a setting, with a value of the UI, to a script that is being recorded for the store of the Crazyflie.
        Nothing is sent to the deck. Raises CameraDeckError."""
        try:
            if name == 'anti_flicker':
                if value not in ('off', '50hz', '60hz'):
                    raise CameraDeckError('rejected', 'anti-flicker is off, 50hz or 60hz')
                if value != 'off':
                    self._record_step(script, self._camera.mains_frequency, int(value[:2]))
                self._record_step(script, self._camera.anti_flicker, value != 'off')
                return
            setting, lib = self._lib_setting(name)
            if setting.to_lib is None:
                raise CameraDeckError('rejected', 'This is only read from the camera deck')
            self._record_step(script, lib, setting.to_lib(value))
        except LIB_ERRORS as e:
            raise _translate(e)

    def _record_step(self, script, lib, value):
        """A SET of a setting of cflib in a script. cflib has no call for it, the step is made from the path, the type
        on the wire and the encoding of the setting. The path of a setting of cflib is in the namespace of the camera
        contract ('color'), and the script needs the full path on the deck ('camera.color')."""
        # TODO: ask cflib for a public way to record a setting, this uses its encoder
        if isinstance(value, bool) and lib.value_type not in (ValueType.BOOL,):
            raise TypeError('%s takes an int, not a bool' % lib.path)
        encode = getattr(lib, '_encode', None)
        script.set(self._camera.binding().path(lib.path), encode(value) if encode else value, lib.value_type)

    def _lib_setting(self, name):
        """The Setting of the UI and the setting of cflib it is. A setting that this cflib does not have yet is not
        available."""
        setting = SETTINGS.get(name)
        lib = getattr(self._camera, setting.attribute, None) if setting else None
        if lib is None:
            raise CameraDeckError('unavailable', 'Not available in this firmware yet')
        return setting, lib

    def get(self, name):
        """The value of a setting, as the UI has it"""
        if name == 'anti_flicker':
            return self._get_anti_flicker()
        setting, lib = self._lib_setting(name)
        try:
            return setting.from_lib(lib.get())
        except LIB_ERRORS as e:
            raise _translate(e)

    def set(self, name, value):
        """Change a setting, the value is the one of the UI. Raises CameraDeckError."""
        if name == 'anti_flicker':
            return self._set_anti_flicker(value)
        setting, lib = self._lib_setting(name)
        if setting.to_lib is None:
            raise CameraDeckError('rejected', 'This is only read from the camera deck')
        if name == 'exposure_time' and not EXPOSURE_MIN_US <= value <= EXPOSURE_MAX_US:
            raise CameraDeckError('rejected', 'exposure must be %d us to %d ms' % (
                EXPOSURE_MIN_US, EXPOSURE_MAX_US // 1000))
        if name == 'framing':
            reason = check_framing(value, self._contract_version)
            if reason:
                raise CameraDeckError('rejected', reason)
        if name == 'gain_digital' and value not in GAIN_DIGITAL_VALUES:
            raise CameraDeckError('rejected', 'the digital gain is 1, 2 or 4')
        try:
            lib.set(setting.to_lib(value))
        except LIB_ERRORS as e:
            raise _translate(e)

    def _get_anti_flicker(self):
        try:
            if not self._camera.anti_flicker.get():
                return 'off'
            return '%dhz' % self._camera.mains_frequency.get()
        except LIB_ERRORS as e:
            raise _translate(e)

    def _set_anti_flicker(self, value):
        if value not in ('off', '50hz', '60hz'):
            raise CameraDeckError('rejected', 'anti-flicker is off, 50hz or 60hz')
        try:
            if value != 'off':
                self._camera.mains_frequency.set(int(value[:2]))
            self._camera.anti_flicker.set(value != 'off')
        except LIB_ERRORS as e:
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

    def set_framing(self, crop=None, scale=None, skip=None, binning=None):
        """Change the crop window (x, y, width, height), the scale factor and/or the skip and binning (each an
        (x, y) pair), and keep the rest of the framing as it is on the deck. Returns the framing the deck has
        afterwards."""
        framing = self.get('framing')
        if skip is not None:
            framing = framing._replace(skip=Factor(*skip))
        if binning is not None:
            framing = framing._replace(binning=Factor(*binning))
        if crop is not None:
            framing = framing._replace(crop=Rect(*crop))
        if scale is not None:
            framing = framing._replace(scale=Factor(scale, scale))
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
