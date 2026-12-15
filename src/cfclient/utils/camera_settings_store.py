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
Keeping the settings of the camera deck: applying a set of settings, storing it in the Crazyflie so that it is applied
each time the deck comes up, and going back to the defaults. It has no Qt in it.

The Crazyflie keeps scripts of steps in its EEPROM and runs them when the deck comes up (API storage, see cflib). The
store is small, 8 scripts and 1 to 2 kB, and a step carries the whole path of its setting, so the settings are split
into a few scripts of ours, named 'cfc.1_view' and so on:

 * Settings that depend on each other are in one script, in the order they must be set: a script stops at the first
   step that fails. The exposure and the gains of the manual mode are only stored when the mode is manual, the deck
   refuses them otherwise, and the same goes for the white balance.
 * The scripts run in the order of their names. The framing is first, as the exposure is kept in rows of the sensor
   and so depends on it, and the tuning of auto exposure goes before the mode, as the deck takes it in any mode but
   is known to take it in auto.
 * Only what is not the default is stored, so a setting that was never touched follows the firmware.
 * An older Crazyflie firmware takes only 180 bytes in a script, a script that is larger is split in parts there.

The Wifi of the deck is not in it. A network can be remembered in a script of its own, see camera_wifi.py, which the
settings leave alone.
"""

import logging
from collections import namedtuple

from cflib.crazyflie.apiservice import ApiserviceError, UnknownEndpointError
from cflib.crazyflie.apiservice_storage import (ScriptNotFoundError, StoreFullError, StoreVersionError,
                                                TargetOfflineError)

from cfclient.utils.camera_deck import (AE_DEFAULTS, DEFAULT_FRAMING, PICTURE_DEFAULTS, SETTINGS,
                                        WIFI_SCRIPT, CameraDeckError, _translate)

__author__ = 'Bitcraze AB'
__all__ = ['DEFAULTS', 'GROUPS', 'SCRIPT_PREFIX', 'SETTING_NAMES', 'ApplyResult', 'StoreStatus', 'apply_values',
           'groups_of', 'reset_to_defaults', 'save_to_store', 'store_status']

logger = logging.getLogger(__name__)

SCRIPT_PREFIX = 'cfc.'

# The scripts, in the order they run: (name after the prefix, the settings in the order they are set)
GROUPS = (
    ('1_view', ('framing', 'mirror', 'flip', 'color_mode')),
    ('2_tuning', ('ae_target', 'ae_detect_range', 'ae_converge_range', 'ae_speed', 'ae_max_periods')),
    ('3_zones', ('ae_zones',)),
    ('4_exposure', ('auto_exposure', 'exposure_time', 'gain', 'gain_digital')),
    ('5_flicker', ('anti_flicker', 'anti_flicker_force_min', 'max_frame_rate')),
    ('6_white', ('auto_white_balance', 'wb_gain_red', 'wb_gain_blue')),
    ('7_white_tuning', ('awb_speed', 'awb_fine_speed', 'awb_tolerance', 'awb_min_brightness', 'awb_max_brightness')),
    ('8_picture', ('jpeg_quality', 'saturation', 'sharpness', 'noise_reduction', 'noise_reduction_strength',
                   'lens_shading', 'lens_shading_gains', 'color_matrix', 'gamma')),
)
SETTING_NAMES = tuple(name for _, names in GROUPS for name in names)

# The deck takes these in the manual mode only: setting -> (the setting of the mode, the value of the mode)
ONLY_WHEN = {
    'exposure_time': ('auto_exposure', False),
    'gain': ('auto_exposure', False),
    'gain_digital': ('auto_exposure', False),
    'wb_gain_red': ('auto_white_balance', False),
    'wb_gain_blue': ('auto_white_balance', False),
}

# What a camera deck starts with, for going back to it. The settings of the manual modes are not in it: the modes are
# automatic, which picks them.
DEFAULTS = {
    'framing': DEFAULT_FRAMING,
    'mirror': False,
    'flip': False,
    'color_mode': 'color',
    'auto_exposure': True,
    'anti_flicker': '50hz',
    'anti_flicker_force_min': False,
    'max_frame_rate': None,
    'auto_white_balance': True,
}
DEFAULTS.update(AE_DEFAULTS)
DEFAULTS.update(PICTURE_DEFAULTS)


class StoreStatus(namedtuple('StoreStatus', 'ours foreign free')):
    """What the Crazyflie has stored for the camera deck: our scripts and other scripts for it (ScriptInfo), and the
    bytes left in the store"""

    @property
    def size(self):
        return sum(info.size for info in self.ours)


ApplyResult = namedtuple('ApplyResult', 'applied failed')


def _same(name, first, second):
    """Whether two values are the same setting for the deck, which is not the same as equal: a gain is whole steps"""
    if name == 'anti_flicker':
        return first == second
    return SETTINGS[name].to_lib(first) == SETTINGS[name].to_lib(second)


def groups_of(values, only_changes=False, current=None):
    """The settings to set or store, in groups in the order they run: [(name of the script, [(setting, value)])].

    values is a dict of the setting names of camera_deck.py, it can have only some of them. The settings of a manual
    mode are left out when the mode is automatic, which is the mode in values, and else the one in current, and else
    they are kept. With only_changes, what is the default is left out too."""
    modes = dict(current or {})
    modes.update(values)
    result = []
    for suffix, names in GROUPS:
        items = []
        for name in names:
            if name not in values:
                continue
            if name in ONLY_WHEN:
                mode, manual = ONLY_WHEN[name]
                if mode in modes and modes[mode] != manual:
                    continue
            elif only_changes and name in DEFAULTS and _same(name, values[name], DEFAULTS[name]):
                continue
            items.append((name, values[name]))
        if items:
            result.append((SCRIPT_PREFIX + suffix, items))
    return result


def apply_values(deck, values):
    """Set the values on the deck now, the way the stored scripts would, and carry on after a setting that is
    refused. Returns an ApplyResult of the names that were set and the CameraDeckErrors of those that were not. It
    stops if the deck does not answer."""
    try:
        current = {mode: deck.get(mode) for mode in ('auto_exposure', 'auto_white_balance')
                   if mode not in values}
    except CameraDeckError:
        current = {}
    applied, failed = [], {}
    for _, items in groups_of(values, current=current):
        for name, value in items:
            try:
                deck.set(name, value)
                applied.append(name)
            except CameraDeckError as e:
                failed[name] = e
                if e.kind in ('timeout', 'disconnected'):
                    return ApplyResult(applied, failed)
    return ApplyResult(applied, failed)


def _translate_store(error):
    """Turn what cflib raises for the store into a CameraDeckError with a message for the user"""
    if isinstance(error, StoreFullError):
        return CameraDeckError('rejected', 'There is not enough room in the Crazyflie to store all the settings. '
                                           'Delete the other stored scripts, or use fewer changes from the defaults.')
    if isinstance(error, TargetOfflineError):
        return CameraDeckError('busy', 'The camera deck has to be powered and up to store settings, it can take a '
                                       'moment after it is switched on')
    if isinstance(error, (StoreVersionError, UnknownEndpointError)):
        return CameraDeckError('unavailable', 'This Crazyflie firmware cannot store settings, update it')
    if isinstance(error, ScriptNotFoundError):
        return CameraDeckError('error', 'The stored settings were not found')
    return _translate(error)


def _store_call(function, *args):
    try:
        return function(*args)
    except CameraDeckError:
        raise
    except ApiserviceError as e:
        raise _translate_store(e)


def _is_ours(info, target):
    # The Wifi network that is remembered has its own script, which is not for the settings to replace
    return info.target == target and info.name.startswith(SCRIPT_PREFIX) and info.name != WIFI_SCRIPT


def store_status(deck):
    """What the Crazyflie has stored for the deck, a StoreStatus. Works without the deck being up."""
    storage = deck.storage
    target = deck.endpoint_path
    scripts = _store_call(storage.scripts)
    free = _store_call(storage.free)
    return StoreStatus([i for i in scripts if _is_ours(i, target)],
                       [i for i in scripts if i.target == target and not _is_ours(i, target) and i.name != WIFI_SCRIPT],
                       free)


def _delete(deck, infos):
    for info in infos:
        _store_call(deck.storage.delete, deck.endpoint_path, info.name)


def save_to_store(deck, values):
    """Store the settings in the Crazyflie, in place of what was stored by this client before. values is a dict of
    the setting names of camera_deck.py. Returns the StoreStatus afterwards. Raises CameraDeckError.

    If it cannot be written all, for example the store is full, our scripts are left deleted and not half written, so
    that the deck does not come up with a part of the settings."""
    _delete(deck, store_status(deck).ours)
    try:
        limit = _store_call(deck.storage.max_script)
        for group, items in groups_of(values, only_changes=True):
            for name, part in _parts(deck, group, items, limit):
                with _store_script(deck, name) as script:
                    for setting, value in part:
                        deck.record(script, setting, value)
    except ApiserviceError as e:
        _remove_what_was_written(deck)
        raise _translate_store(e)
    except CameraDeckError:
        _remove_what_was_written(deck)
        raise
    return store_status(deck)


def _parts(deck, name, items, limit):
    """The items of a script, in as many scripts as it takes for each to be at most limit bytes:
    [(name, [(setting, value)])]. The names of the parts sort in the order the parts must run."""
    parts, size = [], 0
    for setting, value in items:
        probe = _store_script(deck, name)       # never written, only for the size of the step
        deck.record(probe, setting, value)
        if not parts or size + probe.size > limit:
            parts.append([])
            size = 0
        parts[-1].append((setting, value))
        size += probe.size
    return [(name if index == 0 else '%s.%d' % (name, index + 1), part) for index, part in enumerate(parts)]


def _remove_what_was_written(deck):
    try:
        _delete(deck, store_status(deck).ours)
    except CameraDeckError as e:
        logger.warning('Could not remove a part of the settings: %s', e)


def _store_script(deck, name):
    return _store_call(deck.stored, name)


def reset_to_defaults(deck, remove_foreign=False):
    """Delete what this client stored, and the other scripts for the deck too with remove_foreign, and set the
    defaults on the deck now. Returns an ApplyResult of setting the defaults."""
    status = store_status(deck)
    _delete(deck, status.ours + (status.foreign if remove_foreign else []))
    return apply_values(deck, dict(DEFAULTS))
