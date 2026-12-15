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
How well the video of the camera deck gets through, and where the frames that do not are lost.

A frame is made by the JPEG encoder of the deck, and then skipped (the deck was still sending the one before), dropped
by the deck (for one of four reasons it counts), or sent. A sent frame can still be lost on the way to this computer,
as it is many UDP packets and a frame needs all of them. The deck counts what it does from when it boots, see the
stream counters of the bcCam.camera contract (docs/bccam-camera-contract.md in the firmware), and the stream counts
what comes. This puts the two together over the last seconds, finds the main cause of what is lost and says what helps.

There is no Qt in this module, and no cflib.
"""

from collections import deque, namedtuple

__author__ = 'Bitcraze AB'
__all__ = ['DeckCounters', 'COUNTER_PATHS', 'StreamHealth', 'Summary', 'quality', 'signal_quality', 'drop_quality',
           'CAUSES', 'WINDOW_SECONDS']

# The stream counters of the deck, frames since it booted. skipped is not counted by the deck: it is encoded minus sent
# minus the four dropped.
DeckCounters = namedtuple('DeckCounters', 'encoded sent link_stalled no_memory send_error invalid')
# Their paths in the bcCam.camera contract, relative to its namespace
COUNTER_PATHS = DeckCounters('frames_encoded', 'frames_sent', 'frames_dropped_link_stalled',
                             'frames_dropped_no_memory', 'frames_dropped_send_error', 'frames_dropped_invalid')

# How far back the summary looks, in seconds
WINDOW_SECONDS = 10.0
# What the status says about the video is over the last seconds only, so that it follows what the video does now. The
# details, which tell why, are over the whole window.
RECENT_SECONDS = 3.0
# Readings closer than this say too little to sum up, in seconds
MIN_SECONDS = 1.0
# Less than this share of the frames lost is no problem worth a cause
CAUSE_FROM = 0.02
# The share of the frames lost, and the signal in dBm, that are good and medium: worse is bad
# A frame or two lost now and then is not seen, so up to a tenth of them is still smooth. From half of them, more are
# lost than arrive and the video cannot be trusted.
DROP_GOOD = 0.10
DROP_MEDIUM = 0.50
SIGNAL_GOOD_DBM = -60
SIGNAL_MEDIUM_DBM = -75
QUALITIES = ('good', 'medium', 'bad')

# Where frames are lost, with what it is called in the details, what happens and what helps. What happens and what
# helps are short, as the status can change quickly and they have to be read at a glance.
CAUSES = {
    'skipped': ('Skipped on the deck',
                'The deck makes frames faster than it can send them.',
                'Lower the resolution, the JPEG quality or the frame rate limit.'),
    'link_stalled': ('Dropped: Wifi stalled',
                     'The Wifi of the deck stalls.',
                     'Move closer to the router, or lower the resolution or the JPEG quality.'),
    'no_memory': ('Dropped: out of memory',
                  'The deck runs out of memory.',
                  'Lower the resolution, the JPEG quality or the frame rate limit.'),
    'send_error': ('Dropped: refused by the network',
                   'The network refuses the frames.',
                   'Check the network, and start the stream again.'),
    'invalid': ('Dropped: too large',
                'Frames are over 1 MB, too large to send.',
                'Lower the resolution or the JPEG quality, or crop the picture.'),
    'lost': ('Lost on the way',
             'Frames get lost over the Wifi.',
             'Move closer to the router, or lower the resolution or the JPEG quality.'),
}
DECK_CAUSES = ('skipped', 'link_stalled', 'no_memory', 'send_error', 'invalid')

# What the stream and the deck did over the window. The deck's numbers are None when its firmware does not count them.
# shown is the frames that came whole, lost the frames sent that did not, packet_loss the share of the packets that did
# not come, None when nothing came, and packets_per_frame how many packets a frame takes. cause is the key in CAUSES of
# where most frames are lost, None when few are.
Summary = namedtuple('Summary', 'seconds encoded skipped link_stalled no_memory send_error invalid sent lost shown '
                                'fps dropped packet_loss packets_per_frame cause')

_Sample = namedtuple('_Sample', 'time counters stream')


def signal_quality(dbm):
    """'good', 'medium' or 'bad' for a signal in dBm, None when it is not known"""
    if dbm is None:
        return None
    if dbm >= SIGNAL_GOOD_DBM:
        return 'good'
    return 'medium' if dbm >= SIGNAL_MEDIUM_DBM else 'bad'


def drop_quality(dropped):
    """'good', 'medium' or 'bad' for the share of the frames that are lost, None when it is not known"""
    if dropped is None:
        return None
    if dropped < DROP_GOOD:
        return 'good'
    return 'medium' if dropped < DROP_MEDIUM else 'bad'


def quality(dbm, dropped):
    """The worse of the signal and the frames that are lost, None when neither is known"""
    known = [q for q in (signal_quality(dbm), drop_quality(dropped)) if q is not None]
    return max(known, key=QUALITIES.index) if known else None


def _went_back(old, new):
    """If a count is lower than before, which is a deck that restarted or a new stream. The counters of the deck wrap at
    2^32, which takes years at 30 frames per second."""
    return any(n < o for o, n in zip(old, new))


class StreamHealth:
    """Takes a reading now and then while the video streams, and sums up the last WINDOW_SECONDS of them"""

    def __init__(self, window=WINDOW_SECONDS):
        self._window = window
        self._samples = deque()

    def reset(self):
        """Start again, as for a new stream"""
        self._samples.clear()

    def add(self, time, counters, stream):
        """A reading at time (seconds, monotonic): the counters of the deck (DeckCounters, None when it has none) and
        the StreamStats of the stream"""
        if self._samples:
            last = self._samples[-1]
            stream_back = _went_back((last.stream.frames, last.stream.lost, last.stream.packets,
                                      last.stream.packets_missing),
                                     (stream.frames, stream.lost, stream.packets, stream.packets_missing))
            deck_back = (counters is None) != (last.counters is None) or \
                (counters is not None and _went_back(last.counters, counters))
            if stream_back or deck_back:
                self._samples.clear()
        self._samples.append(_Sample(time, counters, stream))
        # The oldest one kept is the start of the window
        while len(self._samples) > 2 and time - self._samples[1].time >= self._window:
            self._samples.popleft()

    def summary(self, seconds=None):
        """What happened over the window, or over the last seconds of it when seconds is given: a Summary, None until
        there are readings far enough apart"""
        if len(self._samples) < 2:
            return None
        last = self._samples[-1]
        first = self._samples[0]
        if seconds is not None:
            # The newest reading that is at least seconds old, so that the time summed up is not shorter than asked
            for sample in reversed(self._samples):
                if last.time - sample.time >= seconds:
                    first = sample
                    break
        seconds = last.time - first.time
        if seconds < MIN_SECONDS:
            return None
        shown = last.stream.frames - first.stream.frames
        broken = last.stream.lost - first.stream.lost
        packets = last.stream.packets - first.stream.packets
        missing = last.stream.packets_missing - first.stream.packets_missing
        packet_loss = missing / (packets + missing) if packets + missing else None
        # Of the frames that some packets came of, whole or not
        packets_per_frame = round((packets + missing) / (shown + broken)) if shown + broken else None
        fps = shown / seconds

        if first.counters is None:
            # Only what came is known: the frames that came broken are the ones lost
            made = shown + broken
            dropped = broken / made if made else None
            cause = 'lost' if dropped is not None and dropped >= CAUSE_FROM else None
            return Summary(seconds, None, None, None, None, None, None, None, broken, shown, fps, dropped,
                           packet_loss, packets_per_frame, cause)

        deck = DeckCounters(*(n - o for o, n in zip(first.counters, last.counters)))
        skipped = max(0, deck.encoded - deck.sent - deck.link_stalled - deck.no_memory - deck.send_error -
                      deck.invalid)
        # The readings of the deck and the stream are not made at the same moment, so a few frames are on the way
        lost = max(0, deck.sent - shown)
        dropped = max(0, deck.encoded - shown) / deck.encoded if deck.encoded else None
        counts = {'skipped': skipped, 'link_stalled': deck.link_stalled, 'no_memory': deck.no_memory,
                  'send_error': deck.send_error, 'invalid': deck.invalid, 'lost': lost}
        cause = None
        if dropped is not None and dropped >= CAUSE_FROM:
            cause = max(counts, key=counts.get) if any(counts.values()) else None
        return Summary(seconds, deck.encoded, skipped, deck.link_stalled, deck.no_memory, deck.send_error,
                       deck.invalid, deck.sent, lost, shown, fps, dropped, packet_loss, packets_per_frame, cause)
