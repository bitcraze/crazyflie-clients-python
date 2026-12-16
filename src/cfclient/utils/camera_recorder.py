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
Records the frames of a video stream to a QuickTime file, and the time of every frame to a CSV file next to it.

The frames are given to add() from the thread that receives them and written by a thread of the recorder, so that
writing to disk never holds up the stream. If the thread cannot keep up, frames are dropped and counted.

Every frame is saved as the deck sent it, with the time it came at (see mov_writer.py), so the video keeps its real
timing: where frames were lost or the network stalled there is a gap and nothing is made up. The CSV file has, for
every frame, its time, the number the deck gave it (a jump in it is a frame that did not come) and its size, for
programs that need to know exactly when each frame was taken.
"""

import csv
import logging
import os
import queue
import threading
import time
from collections import namedtuple

from cfclient.utils.mov_writer import MAX_BYTES, MjpegMovWriter

__author__ = 'Bitcraze AB'
__all__ = ['CameraRecorder', 'RecordingResult', 'next_recording_path', 'timing_path']

logger = logging.getLogger(__name__)

EXTENSION = '.mov'
# Frames that wait for the thread of the recorder, about two seconds of video
QUEUE_SIZE = 60

# reason is empty for a recording that was stopped, else why it ended itself
RecordingResult = namedtuple('RecordingResult', 'path frames seconds dropped reason')


def next_recording_path(directory, now=None):
    """The path of a new recording in the directory: rec<date>_<number>.mov, with the first number that is free"""
    os.makedirs(directory, exist_ok=True)
    day = time.strftime('%y%m%d', now or time.localtime())
    number = 1
    while os.path.exists(os.path.join(directory, 'rec%s_%d%s' % (day, number, EXTENSION))):
        number += 1
    return os.path.join(directory, 'rec%s_%d%s' % (day, number, EXTENSION))


def timing_path(path):
    """The path of the CSV file with the times of the frames of a recording"""
    return os.path.splitext(path)[0] + '.csv'


class CameraRecorder:
    """on_finished(result) is called from the thread of the recorder when the recording ends by itself: the size of the
    video changed, the file got too large or it could not be written. It is not called after stop()."""

    def __init__(self, path, on_finished=None):
        self.path = path
        self._on_finished = on_finished
        self._queue = queue.Queue(maxsize=QUEUE_SIZE)
        self._thread = threading.Thread(target=self._run, name='camera-recorder', daemon=True)
        self._dropped = 0
        self._stopping = False
        self._result = None
        self._thread.start()

    def add(self, jpeg, size, number=None):
        """Record a frame, size is (width, height) and number the one the deck gave the frame. Returns False if the
        recorder has ended or was too busy."""
        if self._result is not None or self._stopping:
            return False
        try:
            self._queue.put_nowait((jpeg, size, time.monotonic(), number))
            return True
        except queue.Full:
            self._dropped += 1
            return False

    def stop(self):
        """Finish the recording and close the file. Returns the RecordingResult."""
        self._stopping = True
        # The end mark waits for room in the queue. The recorder frees a place each time it takes a frame, but it can
        # end by itself and a frame can take that place first: then nobody makes room, so it is not waited for.
        while self._thread.is_alive():
            try:
                self._queue.put(None, timeout=0.1)
                break
            except queue.Full:
                continue
        self._thread.join(timeout=10)
        return self._result

    def _run(self):
        writer = None
        rows = []
        first = last = None
        reason = ''
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                jpeg, size, moment, number = item
                if writer is None:
                    writer = MjpegMovWriter(self.path, size[0], size[1])
                    first = moment
                elif size != (writer.width, writer.height):
                    reason = 'The video size changed.'
                    break
                if writer.size() + len(jpeg) > MAX_BYTES:
                    reason = 'The file got too large.'
                    break
                writer.add_frame(jpeg, moment)
                rows.append((len(rows), '%.6f' % (moment - first), '' if number is None else number, len(jpeg)))
                last = moment
        except Exception as e:
            logger.exception('Recording failed')
            reason = 'It could not be written: %s' % e
        finally:
            frames = writer.frames if writer else 0
            if writer is not None:
                try:
                    writer.close()
                except OSError as e:
                    logger.warning('Could not close the recording: %s', e)
                self._write_timing(rows)
            self._result = RecordingResult(self.path if frames else None, frames,
                                           (last - first) if frames > 1 else 0.0, self._dropped, reason)
        if reason and not self._stopping and self._on_finished:
            self._on_finished(self._result)

    def _write_timing(self, rows):
        try:
            with open(timing_path(self.path), 'w', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(('frame', 'seconds', 'deck_frame_number', 'jpeg_bytes'))
                writer.writerows(rows)
        except OSError as e:
            logger.warning('Could not write the times of the frames: %s', e)
