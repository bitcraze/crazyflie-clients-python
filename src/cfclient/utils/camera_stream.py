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
Receives the video stream of the camera deck.

The deck streams JPEG frames over UDP. Any UDP packet sent to its port 5005 registers the sender, and the deck then
sends the frames back to the address that sent it. A frame is split into packets, each with a header of three
little-endian 32 bit numbers (frame number, packet number, number of packets in the frame) and 1400 bytes of data, the
last one padded with zeros. See src/mjpegstreamer/mjpegstreamer.c in the firmware.

There is no Qt in this module. The first version: the deck does not stop streaming by itself yet, so it keeps sending
until another client registers or it is restarted.
TODO: stop and timeout of the stream, when the firmware has them.
"""

import logging
import socket
import struct
import threading
import time
from collections import deque, namedtuple

__author__ = 'Bitcraze AB'
__all__ = ['STREAM_PORT', 'FrameAssembler', 'CameraStream', 'StreamStats']

logger = logging.getLogger(__name__)

STREAM_PORT = 5005
HEADER = struct.Struct('<III')
PACKET_PAYLOAD = 1400
# A frame is at most 1 MB in the firmware, so this many packets
MAX_PACKETS_PER_FRAME = 1024 * 1024 // PACKET_PAYLOAD + 2
# Frames that are still not complete when this many newer ones have started are given up
KEEP_INCOMPLETE = 4
# The deck numbers its frames from when it started. A frame this far behind the newest one is not a late packet, which
# is at most a few frames late, but a deck that has started again: the numbering starts over
RESTARTED_BEHIND = 64
# A frame is at most 1 MB and the packets of a frame come in a burst, so the buffer has to hold some frames
RECEIVE_BUFFER = 4 * 1024 * 1024
# Register again after this long without anything from the deck, which also gets it going again after a restart
REGISTER_AFTER_SILENCE = 2.0
# The frame rate is the one of the frames of the last second or so
FPS_WINDOW = 1.5

# frames is the frames that were put together, lost the ones that could not be, and packets the packets that came.
# packets_missing is the packets that never came of the frames that some packets came of: a frame needs all of its
# packets, so a few lost packets lose many frames. All are counted from the start of the stream.
StreamStats = namedtuple('StreamStats', 'frames lost fps bytes packets packets_missing', defaults=(0, 0))


class FrameAssembler:
    """Puts the packets of the stream back into JPEG frames"""

    def __init__(self):
        self._frames = {}      # frame number -> (packet count, {packet number: data})
        self._newest = None
        self.lost = 0
        self.packets = 0
        self.packets_missing = 0

    def add(self, packet):
        """Add a packet. Returns (frame number, jpeg) when it completed a frame, else None."""
        if len(packet) <= HEADER.size:
            return None
        number, index, count = HEADER.unpack_from(packet)
        if not 0 < count <= MAX_PACKETS_PER_FRAME or index >= count:
            return None
        if self._newest is not None and number < self._newest - RESTARTED_BEHIND:
            self._start_over()
        if self._newest is None or number > self._newest:
            self._newest = number
        if number < self._newest - KEEP_INCOMPLETE:
            return None                       # too late, it has been given up already

        known_count, parts = self._frames.setdefault(number, (count, {}))
        if known_count != count:
            return None
        if index not in parts:
            self.packets += 1
        parts[index] = packet[HEADER.size:]
        self._give_up_old_frames()

        if len(parts) < count:
            return None
        del self._frames[number]
        # A newer frame has come, so the older ones that are not complete will not get complete
        for old in [n for n in self._frames if n < number]:
            self._give_up(old)
        return self._jpeg(number, parts, count)

    def _start_over(self):
        """The deck started again: the frames of before will not be completed, and the new numbers are lower"""
        for old in list(self._frames):
            self._give_up(old)
        self._newest = None

    def _give_up_old_frames(self):
        for old in [n for n in self._frames if n < self._newest - KEEP_INCOMPLETE]:
            self._give_up(old)

    def _give_up(self, number):
        count, parts = self._frames.pop(number)
        self.lost += 1
        self.packets_missing += count - len(parts)

    def _jpeg(self, number, parts, count):
        data = b''.join(parts[i] for i in range(count))
        # The last packet is padded with zeros, the frame ends with the end of image marker
        end = data.rfind(b'\xff\xd9')
        if not data.startswith(b'\xff\xd8') or end < 0:
            self.lost += 1
            return None
        return number, data[:end + 2]


class CameraStream:
    """Registers with a camera deck and receives its frames. on_frame(jpeg, frame_number) is called from the thread
    of the stream, so it has to return quickly. on_error(message) is called if the network gives an error."""

    def __init__(self, host, port=STREAM_PORT, on_frame=None, on_error=None):
        self._address = (host, port)
        self._on_frame = on_frame
        self._on_error = on_error
        self._socket = None
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._assembler = FrameAssembler()
        self._frames = 0
        self._bytes = 0
        self._times = deque(maxlen=60)

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER)
        sock.bind(('', 0))
        sock.settimeout(0.25)
        self._socket = sock
        self._thread = threading.Thread(target=self._run, name='camera-stream', daemon=True)
        self._thread.start()

    def stop(self):
        """Stop receiving and close the socket. It can be called from on_error, in the thread of the stream, which
        then ends by itself."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def stats(self):
        with self._lock:
            now = time.time()
            recent = [t for t in self._times if now - t <= FPS_WINDOW]
            fps = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) > 1 else 0.0
            assembler = self._assembler
            return StreamStats(self._frames, assembler.lost, fps, self._bytes, assembler.packets,
                               assembler.packets_missing)

    def _register(self):
        try:
            self._socket.sendto(b'cfclient', self._address)
        except OSError as e:
            logger.warning('Could not register with the camera deck: %s', e)
            if self._on_error:
                self._on_error('Could not reach the camera deck: %s' % e)

    def _run(self):
        self._register()
        last_data = time.time()
        while not self._stop.is_set():
            try:
                packet = self._socket.recv(2048)
            except socket.timeout:
                if time.time() - last_data > REGISTER_AFTER_SILENCE:
                    self._register()
                    last_data = time.time()
                continue
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.1)
                continue
            last_data = time.time()
            with self._lock:
                self._bytes += len(packet)
                frame = self._assembler.add(packet)
                if frame is not None:
                    self._frames += 1
                    self._times.append(time.time())
            if frame is not None and self._on_frame:
                self._on_frame(frame[1], frame[0])
