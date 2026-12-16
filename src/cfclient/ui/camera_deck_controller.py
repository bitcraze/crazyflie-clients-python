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
Connects the camera settings of the UI to the camera deck.

The calls to the deck block (about 30 ms each over radio, up to a second when the framing changes), and cflib does not
allow them from its own threads, so they are made from a thread of this class. The UI only sees Qt signals.
"""

import logging
import os
import threading
import time
from collections import OrderedDict

from PyQt6.QtCore import QObject, pyqtSignal

from cfclient.utils.camera_deck import CameraDeck, CameraDeckError, CameraFraming
from cfclient.utils.camera_settings_file import SettingsFileError, read_file, write_file
from cfclient.utils.camera_settings_store import apply_values, reset_to_defaults, save_to_store, store_status
from cfclient.utils.camera_wifi import NO_ADDRESS, CameraWifi, WifiStatus

__author__ = 'Bitcraze AB'
__all__ = ['CameraDeckController']

logger = logging.getLogger(__name__)

# The deck changes these by itself when a setting is changed, so they are read again afterwards:
# name of the setting -> (value that does it, settings to read)
FOLLOW_UPS = {
    # Auto exposure picks the exposure time and the gains, and keeps what it picked when it is turned off
    'auto_exposure': (None, ('exposure_time', 'gain', 'gain_digital', 'frame_rate')),
    'auto_white_balance': (False, ('wb_gain_red', 'wb_gain_blue')),
    # The deck keeps the exposure time, rounded to the rows of the new framing, and the frame rate depends on both
    'framing': (None, ('exposure_time', 'frame_rate')),
    'exposure_time': (None, ('frame_rate',)),
    'max_frame_rate': (None, ('frame_rate',)),
}
# The frame rate also changes by itself, as auto exposure picks longer exposures in the dark, so it is read now and
# then, in seconds. The brightness and color that the deck measures
# change all the time, so they are read with it.
FRAME_RATE_INTERVAL = 2.0
# What is read now and then, besides the Wifi
POLLED = ('frame_rate', 'ae_brightness', 'awb_scene_color')
# The tasks of the saved settings
STORE_TASKS = ('export', 'import', 'save', 'reset', 'store_status')
# The Wifi of the deck is read now and then too, as it changes by itself: the network can be lost and rejoined, and the
# dialog can make the deck join or leave one
WIFI_INTERVAL = 2.0
# The signal of the network the deck has joined, and the stream counters of the deck while the video streams, are read
# with the rest, and while the video streams more often, so that the status follows what the video does. The firmware
# docs suggest reading the signal about once a second.
STREAMING_LINK_INTERVAL = 1.0
# The deck is found by asking it for its contract, so a deck that is starting up is not found at first. It is asked
# again this often, in seconds, for this long after the Crazyflie connected.
FIND_RETRY_INTERVAL = 1.0
FIND_TIMEOUT = 15.0


class CameraDeckController(QObject):
    # True when the Crazyflie has a camera deck that answers
    availabilityChanged = pyqtSignal(bool)
    # What the deck has when it was found: the values (a dict) and the names of the settings it does not have
    settingsRead = pyqtSignal(object, object)
    # The version of the camera contract of the deck that was found, (major, minor), sent before settingsRead
    contractVersionRead = pyqtSignal(object)
    # A change was made, with the value the deck has afterwards, which can be a little different
    settingApplied = pyqtSignal(str, object)
    # A change was not made: the name, a message for the user, and the value the deck still has (None if unknown)
    settingFailed = pyqtSignal(str, str, object)
    # What the Wifi of the deck is doing (a WifiStatus), or None when it could not be read
    wifiStatusChanged = pyqtSignal(object)
    # What is stored in the Crazyflie (a StoreStatus), or None and why not (a message) when it cannot be read
    storeStatusChanged = pyqtSignal(object, str)
    # A saved-settings action is done: which one ('export', 'import', 'save' or 'reset'), whether it worked, and what
    # to tell the user
    storeActionFinished = pyqtSignal(str, bool, str)
    # How the link to the deck is: the stream counters of the deck (DeckCounters, None when not streaming or the
    # firmware has none) and the signal of the network it has joined in dBm (None when not known)
    linkRead = pyqtSignal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._deck = None
        self._wifi = None
        self._wifi_status = False       # nothing read yet, which is not the same as None
        self._lock = threading.Condition()
        self._tasks = []
        self._pending = OrderedDict()   # changes not sent yet, the newest value of each setting
        self._thread = None
        self._stopped = False
        self._next_poll = 0.0
        # When the settings and the Wifi are read next, which is less often than the link while the video streams
        self._next_full_poll = 0.0
        self._streaming = False
        # False once the deck has said that its firmware does not count the frames of the stream
        self._counters_available = True

    # ---- called from the UI thread

    def connect_crazyflie(self, cf):
        """Look for a camera deck on a connected Crazyflie and read its settings"""
        self._put_task(('find', cf))

    def attach(self, deck, wifi=None):
        """Use a CameraDeck, for example one with a fake endpoint, and the CameraWifi that goes with it"""
        self._put_task(('attach', (deck, wifi)))

    def disconnected(self):
        with self._lock:
            self._pending.clear()
        self._put_task(('detach', None))

    def export_settings(self, path):
        """Write the settings the deck has to a file"""
        self._put_task(('export', path))

    def import_settings(self, path, keep=False):
        """Read a file and set what is in it on the deck, and with keep store it in the Crazyflie too"""
        self._put_task(('import', (path, keep)))

    def save_settings(self):
        """Store the settings the deck has in the Crazyflie, to be set each time the deck comes up"""
        self._put_task(('save', None))

    def reset_settings(self, remove_foreign=False):
        """Delete what is stored in the Crazyflie for the deck and set the defaults on it"""
        self._put_task(('reset', remove_foreign))

    def request(self, name, value):
        """Change a setting. A new value of a setting that has not been sent yet replaces the old one, so a slider
        that is dragged does not queue up."""
        if self._deck is None:
            self.settingFailed.emit(name, 'No camera deck connected', None)
            return
        with self._lock:
            self._pending[name] = value
            self._lock.notify()
        self._ensure_thread()

    def set_streaming(self, streaming):
        """Tell if the video streams, the counters of the deck are only read then"""
        self._streaming = streaming

    def stop(self):
        with self._lock:
            self._stopped = True
            self._lock.notify()

    # ---- the thread

    def _ensure_thread(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='camera-deck', daemon=True)
            self._thread.start()

    def _put_task(self, task):
        with self._lock:
            self._tasks.append(task)
            self._lock.notify()
        self._ensure_thread()

    def _run(self):
        while True:
            poll = False
            with self._lock:
                while not self._stopped and not self._tasks and not self._pending:
                    wait = None
                    if self._deck is not None:
                        wait = self._next_poll - time.monotonic()
                        if wait <= 0:
                            poll = True
                            break
                    self._lock.wait(wait)
                if self._stopped:
                    return
                if poll:
                    task = ('poll', None)
                elif self._tasks:
                    task = self._tasks.pop(0)
                else:
                    name, value = self._pending.popitem(last=False)
                    task = ('set', (name, value))
            try:
                self._handle(*task)
            except Exception:
                logger.exception('The camera deck thread failed on %s', task[0])

    def _handle(self, kind, argument):
        if kind == 'find':
            self._start(self._find(argument), CameraWifi.from_crazyflie(argument))
        elif kind == 'attach':
            self._start(*argument)
        elif kind == 'detach':
            self._deck = None
            self._wifi = None
            self.availabilityChanged.emit(False)
            self.linkRead.emit(None, None)
        elif kind == 'set' and self._deck is not None:
            self._set(*argument)
        elif kind in STORE_TASKS and self._deck is not None:
            self._store_task(kind, argument)
        elif kind == 'poll':
            now = time.monotonic()
            full_interval = min(FRAME_RATE_INTERVAL, WIFI_INTERVAL)
            self._next_poll = now + (STREAMING_LINK_INTERVAL if self._streaming else full_interval)
            if now >= self._next_full_poll:
                self._next_full_poll = now + full_interval
                if self._deck is not None:
                    for name in POLLED:
                        current = self._read_or_none(name)
                        if current is not None:
                            self.settingApplied.emit(name, current)
                self._read_wifi()
            self._read_link()

    def _read_link(self):
        """Tell the UI the stream counters of the deck and the signal"""
        if self._deck is None and self._wifi is None:
            return
        counters = None
        if self._streaming and self._counters_available and self._deck is not None:
            try:
                counters = self._deck.stream_counters()
            except CameraDeckError as e:
                if e.kind == 'unavailable':
                    logger.info('No stream counters: %s', e.message)
                    self._counters_available = False
                else:
                    logger.debug('Could not read the stream counters: %s', e.message)
        rssi = None
        status = self._wifi_status
        # Only a deck that has joined a network hears one, its own network has no signal to read
        if self._wifi is not None and status and status.state == 'got_ip' and status.mode == 'station':
            rssi = self._wifi.rssi()
        self.linkRead.emit(counters, rssi)

    def _read_wifi(self):
        """Tell the UI what the Wifi of the deck is doing, when that is not what it was told last"""
        if self._wifi is None:
            return
        joining = CameraWifi.joining
        if joining is not None:
            # Not read, as the states of the attempt are not what the user is waiting for
            status = WifiStatus('connecting', joining, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS, NO_ADDRESS)
            if status != self._wifi_status:
                self._wifi_status = status
                self.wifiStatusChanged.emit(status)
            return
        try:
            status = self._wifi.status()
        except CameraDeckError as e:
            # Busy while the dialog scans or joins, or the deck is not answering: the last status stays
            logger.debug('Could not read the Wifi of the camera deck: %s', e.message)
            if self._wifi_status is False:
                self._wifi_status = None
                self.wifiStatusChanged.emit(None)
            return
        if status != self._wifi_status:
            self._wifi_status = status
            self.wifiStatusChanged.emit(status)

    def _find(self, cf):
        """The CameraDeck of a connected Crazyflie, None if it has none. A deck that is there but does not answer yet,
        as while it starts up, is asked again for a while. Gives up early when there is another task, such as the
        Crazyflie disconnecting."""
        deadline = time.monotonic() + FIND_TIMEOUT
        while True:
            try:
                return CameraDeck.from_crazyflie(cf)
            except CameraDeckError as e:
                if time.monotonic() >= deadline:
                    logger.warning('The camera deck did not answer: %s', e.message)
                    return None
                logger.debug('The camera deck did not answer yet: %s', e.message)
            with self._lock:
                if not self._stopped and not self._tasks:
                    self._lock.wait(FIND_RETRY_INTERVAL)
                if self._stopped or self._tasks:
                    return None

    def _start(self, deck, wifi=None):
        self._wifi = wifi
        self._wifi_status = False
        self._counters_available = True
        if deck is None:
            self._deck = None
            self.availabilityChanged.emit(False)
            return
        try:
            values, unavailable, errors = deck.read_all()
        except Exception:
            logger.exception('Could not read the camera deck')
            self._deck = None
            self.availabilityChanged.emit(False)
            return
        for name, error in errors.items():
            logger.warning('Could not read %s: %s', name, error)
        self._deck = deck
        self._next_poll = self._next_full_poll = time.monotonic() + FRAME_RATE_INTERVAL
        self.contractVersionRead.emit(deck.contract_version)
        self.settingsRead.emit(values, unavailable)
        self.availabilityChanged.emit(True)
        self._read_store_status()
        self._read_wifi()

    def _set(self, name, value):
        deck = self._deck
        try:
            if name == 'framing' and not isinstance(value, CameraFraming):
                # The UI tells the crop window, the scale, the skip and the binning, which are set together
                crop, scale, skip, binning = value
                actual = deck.set_framing(crop=crop, scale=scale, skip=skip, binning=binning)
            else:
                actual = deck.apply(name, value)
        except CameraDeckError as e:
            logger.info('Camera setting %s not changed: %s', name, e.message)
            self.settingFailed.emit(name, e.message, self._read_or_none(name))
            return
        self.settingApplied.emit(name, actual)
        trigger, follow_ups = FOLLOW_UPS.get(name, (None, ()))
        if trigger is None or value == trigger:
            for other in follow_ups:
                current = self._read_or_none(other)
                if current is not None:
                    self.settingApplied.emit(other, current)

    def _read_or_none(self, name):
        try:
            return self._deck.get(name)
        except CameraDeckError:
            return None

    # ---- the saved settings

    def _store_task(self, kind, argument):
        try:
            if kind == 'store_status':
                self._read_store_status()
                return
            message = getattr(self, '_do_' + kind)(argument)
        except (CameraDeckError, SettingsFileError, OSError) as e:
            logger.info('Saved settings: %s failed: %s', kind, e)
            self.storeActionFinished.emit(kind, False, getattr(e, 'message', None) or str(e))
            return
        self.storeActionFinished.emit(kind, True, message)
        if kind != 'export':
            self._read_store_status()

    def _read_store_status(self):
        try:
            self.storeStatusChanged.emit(store_status(self._deck), '')
        except CameraDeckError as e:
            self.storeStatusChanged.emit(None, e.message)

    def _show_what_the_deck_has(self):
        values, unavailable, _ = self._deck.read_all()
        self.settingsRead.emit(values, unavailable)
        return values

    def _do_export(self, path):
        values, _, _ = self._deck.read_all()
        write_file(path, values)
        return 'Exported the settings to %s' % os.path.basename(path)

    def _do_import(self, argument):
        path, keep = argument
        values, warnings = read_file(path)
        result = apply_values(self._deck, values)
        what_the_deck_has = self._show_what_the_deck_has()
        parts = ['Set %d settings from %s' % (len(result.applied), os.path.basename(path))]
        parts.extend(warnings)
        parts.extend(_not_set(result.failed))
        if keep:
            status = save_to_store(self._deck, what_the_deck_has)
            parts.append(_stored_text(status))
        return '. '.join(parts)

    def _do_save(self, _):
        values, _, _ = self._deck.read_all()
        return _stored_text(save_to_store(self._deck, values))

    def _do_reset(self, remove_foreign):
        result = reset_to_defaults(self._deck, remove_foreign)
        self._show_what_the_deck_has()
        # What the firmware does not have yet is not a problem of the reset
        failed = {name: e for name, e in result.failed.items() if e.kind != 'unavailable'}
        return '. '.join(['Back to the defaults, and nothing is stored'] + _not_set(failed))


def _not_set(failed):
    if not failed:
        return []
    return ['Could not set %s' % ', '.join('%s (%s)' % (name, e.message) for name, e in failed.items())]


def _stored_text(status):
    if not status.ours:
        return 'Nothing to store, the settings are the defaults'
    return 'Stored in the Crazyflie: %d scripts, %d bytes' % (len(status.ours), status.size)
