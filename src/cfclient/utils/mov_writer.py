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
Writes a Motion JPEG video in a QuickTime (.mov) file.

The JPEGs of the camera deck are written as they came, byte for byte, so nothing is encoded again, and every frame has
the time it came at, so that the video lasts as long as the recording did and a gap in the stream is a gap in the
video. Nothing is made up to fill it, which an AVI would have needed, as it has one frame rate for the whole file.
A picture that is upside down is not turned either: the file says that it is to be shown turned half a turn, which
QuickTime, VLC and ffmpeg do, and the pixels stay as the camera made them.

The frames are written first and the index (the 'moov' atom) when the file is closed, so a recording that is cut off
before that, for example by a crash, cannot be played. The file is limited to 4 GB by its 32 bit offsets, so MAX_BYTES
is checked by the caller.
"""

import struct

__author__ = 'Bitcraze AB'
__all__ = ['MjpegMovWriter', 'MAX_BYTES', 'TIME_SCALE']

# The offsets of a .mov file are 32 bit, so stop well before 4 GB
MAX_BYTES = 1500 * 1024 * 1024
# The ticks of a second the times of the frames are counted in, and of the file as a whole
TIME_SCALE = 90000
MOVIE_TIME_SCALE = 1000
# What the index takes per frame (sample size, chunk offset and time), at the most
INDEX_BYTES_PER_FRAME = 16
INDEX_BYTES_FIXED = 1024
# Dates are counted from 1904, and the file does not say when it was made
UNKNOWN_DATE = 0
# The matrix of a track is a 3 x 3 one, in 16.16 fixed point except for the last column, which is 2.30
IDENTITY_MATRIX = (0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)


def _atom(kind, *parts):
    payload = b''.join(parts)
    return struct.pack('>I', 8 + len(payload)) + kind + payload


def _full(kind, *parts, version=0, flags=0):
    """An atom that starts with a version and flags"""
    return _atom(kind, struct.pack('>I', version << 24 | flags), *parts)


def _pascal(text, length=None):
    data = text.encode()
    data = bytes([len(data)]) + data
    return data.ljust(length, b'\0') if length else data


def rotation_matrix(width, height, rotated):
    """The matrix that shows the track turned half a turn about its center, or as it is"""
    if not rotated:
        return IDENTITY_MATRIX
    return (-0x00010000 & 0xFFFFFFFF, 0, 0, 0, -0x00010000 & 0xFFFFFFFF, 0, width << 16, height << 16, 0x40000000)


class MjpegMovWriter:
    def __init__(self, path, width, height, rotated=False):
        self.width = width
        self.height = height
        self.rotated = rotated
        self.frames = 0
        self._samples = []          # (offset in the file, size)
        self._times = []            # when each frame came, in seconds
        self._file = open(path, 'wb')
        self._file.write(_atom(b'ftyp', b'qt  ', struct.pack('>I', 0), b'qt  '))
        self._mdat = self._file.tell()
        self._file.write(struct.pack('>I', 0) + b'mdat')       # the size is filled in when the file is closed
        self._closed = False

    def size(self):
        """Bytes written so far, with the index that is added at the end"""
        return self._file.tell() + INDEX_BYTES_FIXED + INDEX_BYTES_PER_FRAME * self.frames

    def add_frame(self, jpeg, seconds):
        """Write a frame that came at the given time, in seconds on any clock, which has to go forward"""
        self._samples.append((self._file.tell(), len(jpeg)))
        self._times.append(seconds)
        self._file.write(jpeg)
        self.frames += 1

    def close(self):
        """Add the index and close the file. The last frame is shown as long as the one before it was."""
        if self._closed:
            return
        self._closed = True
        end = self._file.tell()
        self._file.seek(self._mdat)
        self._file.write(struct.pack('>I', end - self._mdat))
        self._file.seek(end)
        if self.frames:
            self._file.write(self._moov())
        self._file.close()

    def _durations(self):
        """How long each frame is shown, in ticks: until the next one came"""
        first = self._times[0]
        ticks = [round((time - first) * TIME_SCALE) for time in self._times]
        durations = [max(1, later - earlier) for earlier, later in zip(ticks, ticks[1:])]
        if durations:
            last = sorted(durations)[len(durations) // 2]              # the usual time between two frames
        else:
            last = TIME_SCALE // 10                                    # one frame, nothing to tell it from
        return durations + [last]

    def _moov(self):
        durations = self._durations()
        total = sum(durations)
        movie_duration = round(total * MOVIE_TIME_SCALE / TIME_SCALE)
        width, height = self.width, self.height
        mvhd = _full(b'mvhd', struct.pack('>IIII', UNKNOWN_DATE, UNKNOWN_DATE, MOVIE_TIME_SCALE, movie_duration),
                     struct.pack('>IH', 0x00010000, 0x0100), bytes(10), struct.pack('>9I', *IDENTITY_MATRIX),
                     bytes(24), struct.pack('>I', 2))
        matrix = rotation_matrix(width, height, self.rotated)
        tkhd = _full(b'tkhd', struct.pack('>IIIII', UNKNOWN_DATE, UNKNOWN_DATE, 1, 0, movie_duration), bytes(8),
                     struct.pack('>hhhH', 0, 0, 0, 0), struct.pack('>9I', *matrix),
                     struct.pack('>II', width << 16, height << 16), flags=0x000007)
        mdhd = _full(b'mdhd', struct.pack('>IIIIHH', UNKNOWN_DATE, UNKNOWN_DATE, TIME_SCALE, total, 0x55C4, 0))
        hdlr = _full(b'hdlr', b'mhlr', b'vide', bytes(12), _pascal('Video'))
        vmhd = _full(b'vmhd', bytes(8), flags=1)
        dhlr = _full(b'hdlr', b'dhlr', b'alis', bytes(12), _pascal('Data'))
        dinf = _atom(b'dinf', _full(b'dref', struct.pack('>I', 1), _full(b'alis', flags=1)))
        sample_entry = _atom(b'jpeg', bytes(6), struct.pack('>H', 1), bytes(16), struct.pack('>HH', width, height),
                             struct.pack('>II', 0x00480000, 0x00480000), struct.pack('>IH', 0, 1),
                             _pascal('Photo - JPEG', 32), struct.pack('>Hh', 24, -1))
        stsd = _full(b'stsd', struct.pack('>I', 1), sample_entry)
        runs = []
        for duration in durations:                                      # the frames that last as long are one run
            if runs and runs[-1][1] == duration:
                runs[-1][0] += 1
            else:
                runs.append([1, duration])
        stts = _full(b'stts', struct.pack('>I', len(runs)), *(struct.pack('>II', *run) for run in runs))
        stsc = _full(b'stsc', struct.pack('>IIII', 1, 1, 1, 1))         # every frame is a chunk of its own
        stsz = _full(b'stsz', struct.pack('>II', 0, self.frames),
                     struct.pack('>%dI' % self.frames, *(size for _, size in self._samples)))
        stco = _full(b'stco', struct.pack('>I', self.frames),
                     struct.pack('>%dI' % self.frames, *(offset for offset, _ in self._samples)))
        stbl = _atom(b'stbl', stsd, stts, stsc, stsz, stco)
        minf = _atom(b'minf', vmhd, dhlr, dinf, stbl)
        trak = _atom(b'trak', tkhd, _atom(b'mdia', mdhd, hdlr, minf))
        return _atom(b'moov', mvhd, trak)
