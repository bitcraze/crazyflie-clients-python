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
The file the camera settings are exported to and imported from (YAML, like the lighthouse configuration).

    type: camera_settings
    version: 1
    settings:
      color_mode: color
      framing: {crop: [0, 0, 1280, 720], skip: [1, 1], binning: [1, 1], scale: [1, 1]}
      ...

The values are the ones of the panel (a gain as a multiplier, the exposure in microseconds). A file can have only some
of the settings. Everything is checked before anything is sent to the deck, with the rules of the deck, so that a file
that is wrong is refused as a whole and says what is wrong. It has no Qt in it.
"""

import yaml

from cfclient.utils.camera_deck import (AE_PERIODS_MAX, AE_PERIODS_MIN, AE_RANGE_MAX, AE_SPEED_MAX, AE_TARGET_MAX,
                                        AE_ZONE_COLUMNS, AE_ZONE_COUNT, AE_ZONE_WEIGHT_MAX, AWB_FINE_SPEED_MAX,
                                        AWB_MAX_BRIGHTNESS_MAX, AWB_MIN_BRIGHTNESS_MAX, AWB_SPEED_MAX,
                                        AWB_TOLERANCE_MAX, COLOR_MATRIX_MAX, COLOR_MATRIX_MIN, COLOR_MATRIX_SIZE,
                                        EXPOSURE_MAX_US, EXPOSURE_MIN_US, FRAME_RATE_MIN, GAIN_ANALOG_MAX,
                                        GAIN_ANALOG_MIN, GAIN_ANALOG_UNIT, GAIN_DIGITAL_VALUES, GAIN_MAX, GAMMA_INPUTS,
                                        GAMMA_MAX, JPEG_QUALITY_MAX, JPEG_QUALITY_MIN, LENS_SHADING_GAIN_MAX,
                                        LENS_SHADING_QUADRANTS,
                                        NOISE_REDUCTION_STRENGTH_MAX, SATURATION_MAX, SHARPNESS_MAX, CameraFraming,
                                        Factor, LensShadingGains, Rect, check_framing)
from cfclient.utils.camera_settings_store import SETTING_NAMES

__author__ = 'Bitcraze AB'
__all__ = ['FILE_TYPE', 'FILE_VERSION', 'SettingsFileError', 'dump_settings', 'parse_settings',
           'read_file', 'write_file']

FILE_TYPE = 'camera_settings'
FILE_VERSION = 1


class SettingsFileError(Exception):
    """The file cannot be used. The message says why and can be shown to the user."""


def _bool(raw):
    if not isinstance(raw, bool):
        raise ValueError('must be true or false')
    return raw


def _number(raw, low, high):
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError('must be a number')
    if not low <= raw <= high:
        raise ValueError('must be %g to %g' % (low, high))
    return raw


def _integer(low, high):
    def check(raw):
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError('must be a whole number')
        return _number(raw, low, high)
    return check


def _choice(*options):
    def check(raw):
        if raw not in options:
            raise ValueError('must be %s' % ' or '.join(str(option) for option in options))
        return raw
    return check


def _pair(raw, count, what):
    if (not isinstance(raw, (list, tuple)) or len(raw) != count
            or any(isinstance(v, bool) or not isinstance(v, int) for v in raw)):
        raise ValueError('%s must be %d whole numbers' % (what, count))
    return tuple(raw)


def _framing(raw):
    if not isinstance(raw, dict):
        raise ValueError('must have crop, skip, binning and scale')
    extra = set(raw) - {'crop', 'skip', 'binning', 'scale'}
    if extra:
        raise ValueError('does not know %s' % ', '.join(sorted(extra)))
    framing = CameraFraming(Rect(*_pair(raw.get('crop', (0, 0, 1280, 720)), 4, 'crop')),
                            Factor(*_pair(raw.get('skip', (1, 1)), 2, 'skip')),
                            Factor(*_pair(raw.get('binning', (1, 1)), 2, 'binning')),
                            Factor(*_pair(raw.get('scale', (1, 1)), 2, 'scale')))
    reason = check_framing(framing)
    if reason:
        raise ValueError(reason)
    return framing


def _zones(raw):
    rows = raw
    if (isinstance(raw, (list, tuple)) and len(raw) == AE_ZONE_COUNT // AE_ZONE_COLUMNS
            and all(isinstance(row, (list, tuple)) for row in raw)):
        rows = [weight for row in raw for weight in row]
    if not isinstance(rows, (list, tuple)) or len(rows) != AE_ZONE_COUNT:
        raise ValueError('must be %d rows of %d weights' % (AE_ZONE_COUNT // AE_ZONE_COLUMNS, AE_ZONE_COLUMNS))
    weights = tuple(_integer(0, AE_ZONE_WEIGHT_MAX)(weight) for weight in rows)
    if not any(weights):
        raise ValueError('at least one zone must have a weight')
    return weights


def _integers(raw, count, low, high, what):
    if not isinstance(raw, (list, tuple)) or len(raw) != count:
        raise ValueError('%s must be %d whole numbers' % (what, count))
    return tuple(_integer(low, high)(value) for value in raw)


def _color_matrix(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) != COLOR_MATRIX_SIZE:
        raise ValueError('must be %d rows' % COLOR_MATRIX_SIZE)
    return tuple(_integers(row, COLOR_MATRIX_SIZE, COLOR_MATRIX_MIN, COLOR_MATRIX_MAX, 'each row') for row in raw)


def _gamma(raw):
    return _integers(raw, len(GAMMA_INPUTS), 0, GAMMA_MAX, 'the curve')


def _lens_shading_gains(raw):
    colors = LensShadingGains._fields
    if not isinstance(raw, dict) or set(raw) != set(colors):
        raise ValueError('must have %s' % ', '.join(colors))
    return LensShadingGains(*(_integers(raw[color], LENS_SHADING_QUADRANTS, 0, LENS_SHADING_GAIN_MAX, color)
                              for color in colors))


def _max_frame_rate(raw):
    if raw is None:
        return None
    return _integer(FRAME_RATE_MIN, 1000)(raw)


_CHECKS = {
    'framing': _framing,
    'mirror': _bool,
    'flip': _bool,
    'color_mode': _choice('color', 'grayscale'),
    'ae_target': _integer(0, AE_TARGET_MAX),
    'ae_detect_range': _integer(0, AE_RANGE_MAX),
    'ae_converge_range': _integer(0, AE_RANGE_MAX),
    'ae_speed': _integer(0, AE_SPEED_MAX),
    'ae_max_periods': _integer(AE_PERIODS_MIN, AE_PERIODS_MAX),
    'ae_zones': _zones,
    'auto_exposure': _bool,
    'exposure_time': _integer(EXPOSURE_MIN_US, EXPOSURE_MAX_US),
    'gain': lambda raw: float(_number(raw, GAIN_ANALOG_MIN / GAIN_ANALOG_UNIT, GAIN_ANALOG_MAX / GAIN_ANALOG_UNIT)),
    'gain_digital': _choice(*GAIN_DIGITAL_VALUES),
    'anti_flicker': _choice('off', '50hz', '60hz'),
    'anti_flicker_force_min': _bool,
    'max_frame_rate': _max_frame_rate,
    'auto_white_balance': _bool,
    'wb_gain_red': lambda raw: float(_number(raw, 0, GAIN_MAX)),
    'wb_gain_blue': lambda raw: float(_number(raw, 0, GAIN_MAX)),
    'awb_speed': _integer(0, AWB_SPEED_MAX),
    'awb_fine_speed': _integer(0, AWB_FINE_SPEED_MAX),
    'awb_tolerance': _integer(0, AWB_TOLERANCE_MAX),
    'awb_min_brightness': _integer(0, AWB_MIN_BRIGHTNESS_MAX),
    'awb_max_brightness': _integer(0, AWB_MAX_BRIGHTNESS_MAX),
    'color_matrix': _color_matrix,
    'saturation': lambda raw: float(_number(raw, 0, SATURATION_MAX)),
    'jpeg_quality': _integer(JPEG_QUALITY_MIN, JPEG_QUALITY_MAX),
    'sharpness': _integer(0, SHARPNESS_MAX),
    'noise_reduction': _bool,
    'noise_reduction_strength': _integer(0, NOISE_REDUCTION_STRENGTH_MAX),
    'gamma': _gamma,
    'lens_shading': _bool,
    'lens_shading_gains': _lens_shading_gains,
}


def _to_plain(name, value):
    """A value of the panel as something YAML keeps as it is"""
    if name == 'framing':
        return {'crop': list(value.crop), 'skip': list(value.skip), 'binning': list(value.binning),
                'scale': list(value.scale)}
    if name == 'ae_zones':
        return [list(value[row:row + AE_ZONE_COLUMNS]) for row in range(0, AE_ZONE_COUNT, AE_ZONE_COLUMNS)]
    if name == 'color_matrix':
        return [list(row) for row in value]
    if name == 'gamma':
        return list(value)
    if name == 'lens_shading_gains':
        return {color: list(gains) for color, gains in zip(LensShadingGains._fields, value)}
    if name in ('gain', 'wb_gain_red', 'wb_gain_blue', 'saturation'):
        return round(float(value), 4)
    return value


def dump_settings(values):
    """The text of a file with the settings of values (a dict of the setting names of camera_deck.py). Only the
    settings that can be set are in it, the others (the frame rate and brightness it measures) are not."""
    settings = {name: _to_plain(name, values[name]) for name in SETTING_NAMES if name in values}
    return yaml.safe_dump({'type': FILE_TYPE, 'version': FILE_VERSION, 'settings': settings},
                          default_flow_style=None, sort_keys=False)


def parse_settings(text):
    """The settings in the text of a file: (values, warnings). Raises SettingsFileError, with all that is wrong."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise SettingsFileError('This is not a YAML file')
    if not isinstance(data, dict) or data.get('type') != FILE_TYPE:
        raise SettingsFileError('This is not a camera settings file')
    version = data.get('version')
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SettingsFileError('The file has no version')
    if version > FILE_VERSION:
        raise SettingsFileError('The file is from a newer version of the client, update it to read the file')
    settings = data.get('settings')
    if not isinstance(settings, dict) or not settings:
        raise SettingsFileError('The file has no settings')

    values, warnings, problems = {}, [], []
    for name, raw in settings.items():
        check = _CHECKS.get(name)
        if check is None:
            warnings.append('Ignored %s, which this version does not know' % name)
            continue
        try:
            values[name] = check(raw)
        except (ValueError, TypeError) as e:
            problems.append('%s %s' % (name, e))
    if problems:
        raise SettingsFileError('\n'.join(problems))
    if not values:
        raise SettingsFileError('The file has no settings this version knows')
    return values, warnings


def write_file(path, values):
    with open(path, 'w', encoding='utf-8') as file:
        file.write(dump_settings(values))


def read_file(path):
    """The settings in a file: (values, warnings). Raises SettingsFileError, and OSError if it cannot be read."""
    try:
        with open(path, encoding='utf-8') as file:
            text = file.read()
    except UnicodeDecodeError:
        raise SettingsFileError('This is not a text file')
    return parse_settings(text)
