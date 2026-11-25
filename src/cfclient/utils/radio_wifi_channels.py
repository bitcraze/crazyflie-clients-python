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
Helps to pick a radio channel for the Crazyflie and a Wifi channel for the camera deck that do not
disturb each other. Both use the 2.4 GHz band, so the channels have to be a bit apart.

NOTE: not tested on real hardware yet. The widths and the margin are estimates, see the TODOs below.
"""

__author__ = 'Bitcraze AB'
__all__ = ['RADIO_CHANNEL_MAX', 'DEFAULT_RADIO_CHANNEL', 'DEFAULT_RADIO_SPEED', 'WIFI_CHANNELS',
           'WIFI_CHANNELS_ALLOWED', 'radio_frequency', 'wifi_frequency', 'conflicts',
           'compatible_radio_channels', 'compatible_wifi_channels', 'radio_ranges', 'format_ranges']

# The radio channel is at 2400 MHz + the channel number. The client's user guide says channels 0 to 80
# are OK to use in most countries, higher ones may not be allowed, so never suggest those.
RADIO_CHANNEL_MAX = 80
DEFAULT_RADIO_CHANNEL = 80
# Same numbering as the radio speed in Configure 2.x: 0 = 250 Kbit/s, 1 = 1 Mbit/s, 2 = 2 Mbit/s
DEFAULT_RADIO_SPEED = 2

# Wifi channel 1 to 13 are at 2412 to 2472 MHz, 5 MHz apart. The deck's region decides which are allowed:
# 12 and 13 only in some regions (deck settings reference S89), and the board file sets "US" for now.
# TODO: use the region of the deck when it can be read or set, and then allow 12 and 13 where they are.
WIFI_CHANNELS = list(range(1, 14))
WIFI_CHANNELS_ALLOWED = list(range(1, 12))

# TODO(hardware test): all the numbers below are estimates and have to be tested with a real camera deck
# and Crazyradio, then changed. The deck's Wifi antenna sits right next to the Crazyflie's radio, so a
# strong Wifi signal can disturb the radio even when the channels do not overlap, which would need a
# larger margin. Test different combinations and check the packet loss and the video.
# Half the width of a Wifi channel: 20 MHz wide, plus the tails of the signal.
# TODO: the width is not known yet (20 or 40 MHz, set by the network), 20 MHz is the most common.
WIFI_HALF_WIDTH_MHZ = 11
# Free space wanted between the two signals
GUARD_MHZ = 4
# Half the width of the radio signal per radio speed, the faster speeds are wider
RADIO_HALF_WIDTH_MHZ = {0: 0.5, 1: 0.5, 2: 1.0}


def radio_frequency(channel):
    """The frequency of a radio channel, in MHz"""
    return 2400 + channel


def wifi_frequency(channel):
    """The center frequency of a Wifi channel, in MHz"""
    return 2407 + 5 * channel


def conflicts(radio_channel, radio_speed, wifi_channel):
    """If the radio channel is so close to the Wifi channel that they can disturb each other"""
    reach = WIFI_HALF_WIDTH_MHZ + GUARD_MHZ + RADIO_HALF_WIDTH_MHZ.get(radio_speed, RADIO_HALF_WIDTH_MHZ[2])
    return abs(radio_frequency(radio_channel) - wifi_frequency(wifi_channel)) <= reach


def compatible_radio_channels(wifi_channel, radio_speed=DEFAULT_RADIO_SPEED):
    """The radio channels, within the allowed ones, that work with the Wifi channel"""
    return [c for c in range(RADIO_CHANNEL_MAX + 1) if not conflicts(c, radio_speed, wifi_channel)]


def compatible_wifi_channels(radio_channel, radio_speed=DEFAULT_RADIO_SPEED, allowed=None):
    """The Wifi channels that work with the radio channel"""
    allowed = WIFI_CHANNELS_ALLOWED if allowed is None else allowed
    return [c for c in allowed if not conflicts(radio_channel, radio_speed, c)]


def radio_ranges(channels):
    """Group a sorted list of channels into (first, last) ranges"""
    ranges = []
    for channel in channels:
        if ranges and channel == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], channel)
        else:
            ranges.append((channel, channel))
    return ranges


def format_ranges(channels):
    """Channels as text, ranges with an en dash: [1, 2, 3, 7, 9, 10] becomes "1\u20133, 7 and 9\u201310" """
    parts = ['%d' % first if first == last else '%d\u2013%d' % (first, last) for first, last in radio_ranges(channels)]
    if len(parts) <= 1:
        return ''.join(parts)
    return ', '.join(parts[:-1]) + ' and ' + parts[-1]
