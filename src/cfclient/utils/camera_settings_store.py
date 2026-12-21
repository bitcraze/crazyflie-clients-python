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
Keeping the settings of the camera deck: applying a set of settings, storing them in the Crazyflie so that it sets
them each time the deck comes up, and going back to the defaults. It has no Qt in it.

Storing is done by cf.camera of cflib: store_settings() reads every setting the deck has and stores them as the default
script of the camera contract (bcCam.camera) in the API storage of the Crazyflie, which runs it on the camera deck each
time the deck comes up. Scripts stored by others that set camera settings run after it, and so win: cflib tells which
(overridden_settings()) and can delete them with the stored settings (unstore_all_settings()).

The Wifi of the deck is not in it. A network can be remembered in a script of its own, see camera_wifi.py, which the
settings leave alone: it sets no camera setting, so cflib leaves it alone too.
"""

import logging
from collections import namedtuple

from cflib.crazyflie.apiservice_codec import ContractTarget, parse_contract_spec

from cfclient.utils.camera_deck import (AE_DEFAULTS, CAMERA_CONTRACT, DEFAULT_FRAMING, LIB_ERRORS, PICTURE_DEFAULTS,
                                        CameraDeckError, store_call)

__author__ = 'Bitcraze AB'
__all__ = ['DEFAULTS', 'SETTING_NAMES', 'ApplyResult', 'StoreStatus', 'apply_values', 'in_order', 'reset_to_defaults',
           'save_to_store', 'script_label', 'store_status']

logger = logging.getLogger(__name__)

CAMERA_CONTRACT_ID = parse_contract_spec(CAMERA_CONTRACT).contract_id

# The order the settings are set in when they are applied. The framing is first, as the exposure is kept in rows of
# the sensor and so depends on it, the tuning of auto exposure goes before the mode, as the deck takes it in any mode
# but is known to take it in auto, and the manual values of a mode go after the mode.
SETTING_NAMES = (
    'framing', 'mirror', 'flip', 'color_mode',
    'ae_target', 'ae_detect_range', 'ae_converge_range', 'ae_speed', 'ae_max_periods', 'ae_zones',
    'auto_exposure', 'exposure_time', 'gain', 'gain_digital',
    'anti_flicker', 'anti_flicker_force_min', 'max_frame_rate',
    'auto_white_balance', 'wb_gain_red', 'wb_gain_blue',
    'awb_speed', 'awb_fine_speed', 'awb_tolerance', 'awb_min_brightness', 'awb_max_brightness',
    'jpeg_quality', 'saturation', 'sharpness', 'noise_reduction', 'noise_reduction_strength', 'lens_shading',
    'lens_shading_gains', 'color_matrix', 'gamma',
)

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


class StoreStatus(namedtuple('StoreStatus', 'stored overridden free')):
    """What the Crazyflie has stored for the camera deck.

    stored are the scripts of the stored settings (ScriptInfo of cflib), overridden what Camera.overridden_settings()
    of cflib gives (the scripts that set camera settings after the stored ones, by setting name), or None when it could
    not be read, and free the bytes left in the store."""

    @property
    def size(self):
        return sum(info.size for info in self.stored)

    @property
    def foreign(self):
        """The scripts of others that set camera settings after the stored ones, once each"""
        found = {}
        for infos in (self.overridden or {}).values():
            for info in infos:
                found.setdefault((info.target, info.name), info)
        return list(found.values())

    def settings_of(self, info):
        """The names (of cflib) of the camera settings that a script of foreign sets"""
        return [name for name, infos in (self.overridden or {}).items() if info in infos]


ApplyResult = namedtuple('ApplyResult', 'applied failed')


def script_label(info):
    """A script of the store as the user can tell it: its name, or what it is for when it is a default script"""
    if info.name:
        return info.name
    if isinstance(info.target, ContractTarget):
        return 'the default script of %s@%d.%d' % (info.target.contract_id, info.target.major, info.target.minor)
    return 'the default script of %s' % info.target


def in_order(values, current=None):
    """The settings to set, in the order to set them: [(setting, value)].

    values is a dict of the setting names of camera_deck.py, it can have only some of them. The settings of a manual
    mode are left out when the mode is automatic, which is the mode in values, and else the one in current, and else
    they are kept."""
    modes = dict(current or {})
    modes.update(values)
    items = []
    for name in SETTING_NAMES:
        if name not in values:
            continue
        if name in ONLY_WHEN:
            mode, manual = ONLY_WHEN[name]
            if mode in modes and modes[mode] != manual:
                continue
        items.append((name, values[name]))
    return items


def apply_values(deck, values):
    """Set the values on the deck now, and carry on after a setting that is refused. Returns an ApplyResult of the
    names that were set and the CameraDeckErrors of those that were not. It stops if the deck does not answer."""
    try:
        current = {mode: deck.get(mode) for mode in ('auto_exposure', 'auto_white_balance')
                   if mode not in values}
    except CameraDeckError:
        current = {}
    applied, failed = [], {}
    for name, value in in_order(values, current=current):
        try:
            deck.set(name, value)
            applied.append(name)
        except CameraDeckError as e:
            failed[name] = e
            if e.kind in ('timeout', 'disconnected'):
                return ApplyResult(applied, failed)
    return ApplyResult(applied, failed)


def _is_stored_settings(info):
    """If a script is the settings that cf.camera stores: the default script of the camera contract, for one deck"""
    target = info.target
    return (isinstance(target, ContractTarget) and target.contract_id == CAMERA_CONTRACT_ID and not target.every
            and info.name == '')


def store_status(deck):
    """What the Crazyflie has stored for the deck, a StoreStatus. Raises CameraDeckError when the store cannot be
    read. What overrides the stored settings is only known while the deck answers, overridden is None otherwise."""
    scripts = store_call(deck.storage.scripts)
    free = store_call(deck.storage.free)
    try:
        overridden = deck.camera.overridden_settings()
    except LIB_ERRORS as e:
        logger.info('Could not read what overrides the stored camera settings: %s', e)
        overridden = None
    return StoreStatus([i for i in scripts if _is_stored_settings(i)], overridden, free)


def save_to_store(deck):
    """Store every setting the deck has now in the Crazyflie (cf.camera.store_settings()), in place of what was stored
    before. Returns the StoreStatus afterwards. Raises CameraDeckError, and nothing is stored then."""
    store_call(deck.camera.store_settings)
    return store_status(deck)


def reset_to_defaults(deck, remove_foreign=False):
    """Delete what this client stored, and with remove_foreign the other scripts that set only camera settings too, and
    set the defaults on the deck now. Returns an ApplyResult of setting the defaults. Raises CameraDeckError when what
    is stored cannot be deleted.

    Only the stored settings can be deleted while the deck does not answer: cflib needs the deck to know the scripts
    of others."""
    if remove_foreign:
        result = store_call(deck.camera.unstore_all_settings)
        for info in result.kept:
            logger.info('Kept %s, which sets other things than camera settings too', script_label(info))
    else:
        store_call(deck.camera.unstore_settings)
    return apply_values(deck, dict(DEFAULTS))
