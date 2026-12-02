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
From a box drawn on the video to the numbers of the crop window of the camera deck.

The video shows the crop window that the deck has now, so a box on it is a part of that window: it is turned into the
window to ask for, in the 1280 x 720 view of the deck, snapped to what the deck accepts. The picture can be smaller
than the window when the deck scales it down, which is taken into account. Everything here is plain numbers, with no Qt.
"""

import math

from cfclient.utils.camera_deck import (CROP_HEIGHT_STEP, CROP_POSITION_STEP, CROP_WIDTH_STEP, MIN_OUTPUT_SIZE,
                                        VIEW_HEIGHT, VIEW_WIDTH)

__author__ = 'Bitcraze AB'
__all__ = ['MIN_CROP_WIDTH', 'MIN_CROP_HEIGHT', 'min_crop', 'snap_crop', 'selection_to_crop', 'crop_to_selection']

# The smallest window that gives a picture of the smallest size the deck sends, in steps of the window
MIN_CROP_WIDTH = -(-MIN_OUTPUT_SIZE[0] // CROP_WIDTH_STEP) * CROP_WIDTH_STEP
MIN_CROP_HEIGHT = -(-MIN_OUTPUT_SIZE[1] // CROP_HEIGHT_STEP) * CROP_HEIGHT_STEP


def min_crop(steps=(CROP_WIDTH_STEP, CROP_HEIGHT_STEP)):
    """The smallest window for steps of the width and the height (more than the base ones when the picture is skipped
    or binned): it gives a picture of the least size the deck sends"""
    return (-(-MIN_OUTPUT_SIZE[0] // CROP_WIDTH_STEP) * steps[0], -(-MIN_OUTPUT_SIZE[1] // CROP_HEIGHT_STEP) * steps[1])


def _snap(value, step):
    return math.floor(value / step + 0.5) * step      # halves go up, as when numbers are typed in the panel


def _clamp(value, low, high):
    return max(low, min(value, high))


def snap_crop(x, y, width, height, steps=(CROP_WIDTH_STEP, CROP_HEIGHT_STEP)):
    """The window that the deck accepts that is nearest to this one: the position in steps of 2, the size in the
    steps (16 and 8, more when the picture is skipped or binned), not smaller than the least size, and inside the
    view. Returns (x, y, width, height)."""
    least_width, least_height = min_crop(steps)
    width = _clamp(_snap(width, steps[0]), least_width, VIEW_WIDTH // steps[0] * steps[0])
    height = _clamp(_snap(height, steps[1]), least_height, VIEW_HEIGHT // steps[1] * steps[1])
    x = _clamp(_snap(x, CROP_POSITION_STEP), 0, VIEW_WIDTH - width)
    y = _clamp(_snap(y, CROP_POSITION_STEP), 0, VIEW_HEIGHT - height)
    return x, y, width, height


def selection_to_crop(rect, picture_size, current_crop, steps=(CROP_WIDTH_STEP, CROP_HEIGHT_STEP)):
    """The crop window for a box on the picture.

    rect is (x, y, width, height) in pixels of the picture as the deck sent it, picture_size its (width, height),
    and current_crop the window that picture is of. The box is kept inside the picture. steps are those of the
    width and the height of the window, see snap_crop()."""
    picture_width, picture_height = picture_size
    crop_x, crop_y, crop_width, crop_height = current_crop
    x, y, width, height = rect
    left, top = _clamp(x, 0, picture_width), _clamp(y, 0, picture_height)
    right, bottom = _clamp(x + width, 0, picture_width), _clamp(y + height, 0, picture_height)
    scale_x, scale_y = crop_width / picture_width, crop_height / picture_height
    return snap_crop(crop_x + left * scale_x, crop_y + top * scale_y, (right - left) * scale_x,
                     (bottom - top) * scale_y, steps)


def crop_to_selection(crop, picture_size, current_crop):
    """The box on the picture (x, y, width, height, in pixels of the picture) that a crop window is. The other way
    round of selection_to_crop(), to show the box as the deck will make it."""
    picture_width, picture_height = picture_size
    crop_x, crop_y, crop_width, crop_height = current_crop
    scale_x, scale_y = picture_width / crop_width, picture_height / crop_height
    x, y, width, height = crop
    return ((x - crop_x) * scale_x, (y - crop_y) * scale_y, width * scale_x, height * scale_y)
