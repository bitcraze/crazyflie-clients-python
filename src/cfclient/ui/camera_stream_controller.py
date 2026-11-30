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
Starts and stops the video stream of the camera deck for the UI. Finding the deck and receiving and decoding the
frames are done in threads, the UI only gets Qt signals.

The UI is only told that there is a frame, and asks for the newest one, so a UI that is slow does not get a queue of
old frames.
"""

import logging
import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QImage

from cfclient.utils.camera_discovery import discover, resolve
from cfclient.utils.camera_recorder import CameraRecorder
from cfclient.utils.camera_stream import CameraStream

__author__ = 'Bitcraze AB'
__all__ = ['CameraStreamController']

logger = logging.getLogger(__name__)

# No frames for this long, and the stream has stalled
# How long the first frame is waited for, in seconds, before it is told that the deck does not answer
WAIT_SECONDS = 8.0
NO_ANSWER_MESSAGE = ('The camera deck does not answer. It may have lost the network: check its Wifi in '
                     '"Connect to Wifi Camera", or switch the camera deck off and on.')
STALL_SECONDS = 3.0
STATS_INTERVAL_MS = 500


class CameraStreamController(QObject):
    # 'searching' (looking for the deck), 'waiting' (asked for the stream, nothing yet), 'streaming', 'stalled' (it was
    # streaming, now nothing), 'stopped' and 'error', with a message for the user
    stateChanged = pyqtSignal(str, str)
    # There is a new frame, get it with latest_frame()
    frameAvailable = pyqtSignal()
    # The frame rate, the frames lost so far and the size of the last frame
    statsChanged = pyqtSignal(float, int)
    # A recording ended by itself, with a RecordingResult. One that is stopped with stop_recording() is not told.
    recordingFinished = pyqtSignal(object)
    # Several camera decks were found and none is the one to use, with the list of CameraAddress to choose from
    choiceNeeded = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stream = None
        self._latest = None
        self._pending = False
        self._lock = threading.Lock()
        self._wait_start = 0.0
        self._token = 0              # tells a thread that its start has been cancelled
        self._recorder = None
        self._state = 'stopped'
        self._deck_name = None
        self._last_frame_time = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(STATS_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)

    def state(self):
        return self._state

    def deck_name(self):
        """The name of the camera deck that is streamed from, None if not known"""
        return self._deck_name

    def start(self, host=None, preferred=None, choose=False, deck_name=None):
        """Start the stream from the host (a name or an address). Without a host the network is searched: the deck
        called preferred is used if it is there, a single deck is used, and with several choiceNeeded is emitted. With
        choose set the choice is always asked for."""
        self.stop(quiet=True)
        with self._lock:
            self._token += 1
            token = self._token
        self._set_state('searching' if not host else 'waiting', '')
        self._timer.start()
        threading.Thread(target=self._start, args=(host, token, preferred, choose, deck_name),
                         name='camera-stream-start', daemon=True).start()

    def stop(self, quiet=False):
        with self._lock:
            self._token += 1
            stream, self._stream = self._stream, None
            self._latest = None
            self._pending = False
        self._timer.stop()
        if stream is not None:
            stream.stop()
        if not quiet:
            self._set_state('stopped', '')

    def start_recording(self, path, rotate=False):
        """Record the frames that come to a file, which says that the picture is to be turned half a turn if rotate is
        set, like the picture that is shown. The frames themselves are saved as they came."""
        self.stop_recording()
        self._recorder = CameraRecorder(path, rotated=rotate, on_finished=self._recording_finished)

    def stop_recording(self):
        """Stop the recording and close the file. Returns the RecordingResult, None if nothing was being recorded."""
        recorder, self._recorder = self._recorder, None
        return recorder.stop() if recorder is not None else None

    def is_recording(self):
        return self._recorder is not None

    def _recording_finished(self, result):
        # The recorder ended itself, from its own thread
        self._recorder = None
        self._emit('recordingFinished', result)

    def latest_frame(self):
        """The newest frame, a QImage, None if there is none"""
        with self._lock:
            self._pending = False
            return self._latest

    # ---- in threads

    def _start(self, host, token, preferred, choose, deck_name):
        address = host
        self._deck_name = deck_name
        if not address:
            found = discover()
            if not found:
                self._fail(token, 'No camera deck found on the network. Is this computer on the same Wifi?')
                return
            chosen = [deck for deck in found if deck.name == preferred]
            if choose or (not chosen and len(found) > 1):
                if token == self._token:
                    self._set_state('stopped', '')
                    self._emit('choiceNeeded', found)
                return
            deck = chosen[0] if chosen else found[0]
            address = deck.host
            self._deck_name = deck.name
            logger.info('Camera deck found: %s', deck)
        ip = resolve(address)
        if ip is None:
            self._fail(token, 'Could not find %s' % address)
            return
        stream = CameraStream(ip, on_frame=lambda jpeg, number: self._frame(jpeg, token, number),
                              on_error=lambda message: self._fail(token, message))
        with self._lock:
            if token != self._token:
                return
            self._stream = stream
        self._wait_start = time.time()
        self._set_state('waiting', '')
        stream.start()
        self._last_frame_time = time.time()

    def _frame(self, jpeg, token, number=None):
        image = QImage.fromData(jpeg, 'JPEG')
        if image.isNull():
            return
        with self._lock:
            if token != self._token:
                return
            self._latest = image
            notify = not self._pending
            self._pending = True
        self._last_frame_time = time.time()
        recorder = self._recorder
        if recorder is not None:
            recorder.add(jpeg, (image.width(), image.height()), number)
        if self._state != 'streaming':
            self._set_state('streaming', '')
        if notify:
            self._emit('frameAvailable')

    def _fail(self, token, message):
        if token != self._token:
            return
        logger.warning('Camera stream: %s', message)
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
        self._set_state('error', message)

    def _emit(self, signal_name, *arguments):
        """Emit a signal from a thread of ours. When the client is closing, Qt can have deleted this object while a
        thread still delivers a frame, and then there is nobody to tell."""
        try:
            getattr(self, signal_name).emit(*arguments)
        except RuntimeError:
            pass

    def _set_state(self, state, message):
        if state != self._state or message:
            self._state = state
            self._emit('stateChanged', state, message)

    # ---- in the UI thread

    def _poll(self):
        stream = self._stream
        if stream is None:
            if self._state in ('stopped', 'error'):
                self._timer.stop()
            return
        stats = stream.stats()
        self.statsChanged.emit(stats.fps, stats.lost)
        if self._state == 'waiting' and time.time() - self._wait_start > WAIT_SECONDS:
            # The deck can say that it is on the network and still not be there, as it does not tell when it is lost
            self._fail(self._token, NO_ANSWER_MESSAGE)
            return
        if self._state == 'streaming' and time.time() - self._last_frame_time > STALL_SECONDS:
            self._set_state('stalled', 'No video from the camera deck')
