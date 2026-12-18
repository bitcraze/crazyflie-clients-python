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

NOTE: not tested on real hardware yet. The margins are estimates, see the TODOs below.
"""

__author__ = 'Bitcraze AB'
__all__ = ['RADIO_CHANNEL_MAX', 'DEFAULT_RADIO_CHANNEL', 'DEFAULT_RADIO_SPEED', 'WIFI_CHANNELS', 'WifiChannel',
           'WIFI_CHANNELS_ALLOWED', 'radio_frequency', 'wifi_frequency', 'conflicts',
           'compatible_radio_channels', 'compatible_wifi_channels', 'radio_ranges', 'format_ranges',
           'radio_of_uri', 'overlap_text']

# The radio channel is at 2400 MHz + the channel number. The client's user guide says channels 0 to 80
# are OK to use in most countries, higher ones may not be allowed, so never suggest those.
RADIO_CHANNEL_MAX = 80
DEFAULT_RADIO_CHANNEL = 80
# Same numbering as the radio speed in Configure 2.x: 0 = 250 Kbit/s, 1 = 1 Mbit/s, 2 = 2 Mbit/s
DEFAULT_RADIO_SPEED = 2

# Wifi channel 1 to 13 are at 2412 to 2472 MHz, 5 MHz apart, and channel 14 (Japan only) at 2484 MHz. The country of
# the deck decides which it may use, see COUNTRIES in camera_wifi.py. The allowed ones here are the ones of every
# country, for when the country is not known.
WIFI_CHANNELS = list(range(1, 15))
WIFI_CHANNELS_ALLOWED = list(range(1, 12))
WIFI_CHANNEL_14_MHZ = 2484

# TODO(hardware test): all the numbers below are estimates and have to be tested with a real camera deck
# and Crazyradio, then changed. The deck's Wifi antenna sits right next to the Crazyflie's radio, so a
# strong Wifi signal can disturb the radio even when the channels do not overlap, which would need a
# larger margin. Test different combinations and check the packet loss and the video.
# The width of a Wifi channel when the deck does not say (20 or 40 MHz, set by the network), 20 MHz is the most common.
# The deck reports it since the firmware of Dec 17 2026, see WifiChannel.
DEFAULT_WIFI_WIDTH_MHZ = 20
# The tails of the Wifi signal, on each side of the channel
WIFI_TAIL_MHZ = 1
# Free space wanted between the two signals
GUARD_MHZ = 4
# Half the width of the radio signal per radio speed, the faster speeds are wider
RADIO_HALF_WIDTH_MHZ = {0: 0.5, 1: 0.5, 2: 1.0}


class WifiChannel(int):
    """A Wifi channel number that also says how wide the channel is, as the deck reports it: width in MHz (20 or 40),
    and center, the centre frequency of the whole channel in MHz. For a 40 MHz channel the number is its primary 20 MHz
    channel, and the centre is 10 MHz above or below it. Both are 0 when not known, and the channel is then taken to be
    DEFAULT_WIFI_WIDTH_MHZ wide around its own frequency. Everywhere else it is the plain channel number."""

    def __new__(cls, number, width=0, center=0):
        channel = super().__new__(cls, number)
        channel.width = width or 0
        channel.center = center or 0
        return channel

    def __reduce__(self):
        return WifiChannel, (int(self), self.width, self.center)


def radio_frequency(channel):
    """The frequency of a radio channel, in MHz"""
    return 2400 + channel


def wifi_frequency(channel):
    """The center frequency of a Wifi channel, in MHz"""
    if channel == 14:
        return WIFI_CHANNEL_14_MHZ
    return 2407 + 5 * channel


def wifi_width(wifi_channel):
    """The width of a Wifi channel (a number or a WifiChannel) in MHz, DEFAULT_WIFI_WIDTH_MHZ when it is not known"""
    return getattr(wifi_channel, 'width', 0) or DEFAULT_WIFI_WIDTH_MHZ


def wifi_center(wifi_channel):
    """The centre frequency of the whole Wifi channel (a number or a WifiChannel) in MHz"""
    return getattr(wifi_channel, 'center', 0) or wifi_frequency(wifi_channel)


def conflicts(radio_channel, radio_speed, wifi_channel):
    """If the radio channel is so close to the Wifi channel (a number or a WifiChannel) that they can disturb each
    other"""
    reach = (wifi_width(wifi_channel) / 2 + WIFI_TAIL_MHZ + GUARD_MHZ +
             RADIO_HALF_WIDTH_MHZ.get(radio_speed, RADIO_HALF_WIDTH_MHZ[2]))
    return abs(radio_frequency(radio_channel) - wifi_center(wifi_channel)) <= reach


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
    """Channels to choose from as text, ranges with an en dash: [1, 2, 3, 7, 9, 10] becomes "1\u20133, 7 or 9\u201310"
    """
    parts = ['%d' % first if first == last else '%d\u2013%d' % (first, last) for first, last in radio_ranges(channels)]
    if len(parts) <= 1:
        return ''.join(parts)
    return ', '.join(parts[:-1]) + ' or ' + parts[-1]


# The speed in a radio address, as in radio://0/80/2M, in the numbering of Configure 2.x
_URI_SPEEDS = {'250K': 0, '1M': 1, '2M': 2}


def radio_of_uri(uri):
    """The radio channel and speed of a radio address like radio://0/80/2M/E7E7E7E7E7, None when it is not one or
    does not say. A Crazyradio has to be on the channel of the Crazyflie, so it is the channel in use."""
    if not isinstance(uri, str) or not uri.startswith('radio://'):
        return None
    parts = uri[len('radio://'):].split('/')
    if len(parts) < 3:
        return None
    try:
        channel = int(parts[1])
    except ValueError:
        return None
    speed = _URI_SPEEDS.get(parts[2].upper())
    return (channel, speed) if speed is not None else None


def overlap_text(wifi_channel, radio_channel, radio_speed):
    """What to do about a Wifi channel that may disturb the radio link, as (headline, advice), None when it does not.
    The advice is for the radio, as the Wifi channel is the one of the network."""
    if not conflicts(radio_channel, radio_speed, wifi_channel):
        return None
    working = format_ranges(compatible_radio_channels(wifi_channel, radio_speed)) or 'none'
    # Only a wider channel than usual is worth telling, as it is why a channel further away disturbs too
    wide = ' (%d MHz wide)' % wifi_width(wifi_channel) if wifi_width(wifi_channel) > DEFAULT_WIFI_WIDTH_MHZ else ''
    headline = 'Wifi channel %d%s may disturb the radio link on radio channel %d.' % (
        wifi_channel, wide, radio_channel)
    advice = 'Use radio channel %s instead (change it in Configure 2.x).' % working
    if radio_speed == 0:
        advice += ' A faster radio speed (1 or 2 Mbit/s) also lowers the risk.'
    return headline, advice
