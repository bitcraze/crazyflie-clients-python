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
Reads the radio channel and speed that are stored in the Crazyflie, the ones it is flown on over radio.

Configure 2.x reads them from the same memory when the Crazyflie connects, and cflib drops a read that starts while
another one goes on, without calling back. So this waits a moment, uses the values another read got when there are
some, and else reads, and tries again in case its read was the one dropped.
"""

import logging

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from cflib.crazyflie.mem import MemoryElement

__author__ = 'Bitcraze AB'
__all__ = ['RadioSettingsReader']

logger = logging.getLogger(__name__)

# How long to wait before each try, in milliseconds, and how many tries
READ_DELAY_MS = 1500
TRIES = 4


class RadioSettingsReader(QObject):
    # The radio channel and speed (0 = 250 Kbit/s, 1 = 1 Mbit/s, 2 = 2 Mbit/s)
    radioSettingsRead = pyqtSignal(int, int)
    # From the thread of cflib, with the read it is the answer to
    _memory_read = pyqtSignal(object, int)

    def __init__(self, crazyflie, parent=None):
        super().__init__(parent)
        self._cf = crazyflie
        self._read = 0          # counts the reads, so that one that was cancelled is not told
        self._memory_read.connect(self._on_memory_read)

    def read(self):
        """Read the radio settings, which are told with radioSettingsRead when they are known"""
        self._read += 1
        read = self._read
        QTimer.singleShot(READ_DELAY_MS, lambda: self._try(read, TRIES))

    def cancel(self):
        """Tell nothing of the reads that go on, as for a Crazyflie that disconnected"""
        self._read += 1

    def _try(self, read, tries):
        if read != self._read:
            return
        try:
            mems = self._cf.mem.get_mems(MemoryElement.TYPE_I2C)
        except Exception as e:
            logger.warning('Could not read the radio settings: %s', e)
            return
        if not mems:
            return
        memory = mems[0]
        if memory.valid and 'radio_channel' in memory.elements:
            self._on_memory_read(memory, read)
            return
        memory.update(lambda m: self._memory_read.emit(m, read))
        if tries > 1:
            QTimer.singleShot(READ_DELAY_MS, lambda: self._try(read, tries - 1))

    def _on_memory_read(self, memory, read):
        if read != self._read:
            return
        # Told once per read
        self._read += 1
        try:
            self.radioSettingsRead.emit(int(memory.elements['radio_channel']), int(memory.elements['radio_speed']))
        except (KeyError, TypeError, ValueError) as e:
            logger.warning('Could not read the radio settings: %s', e)
