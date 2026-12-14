# ============================================================================
# DEV MODE ONLY - REMOVE BEFORE MERGING!
#
# To remove: delete this file and delete the block marked DEV-MODE-START /
# DEV-MODE-END in WifiCameraTab.py.
#
# Shows a small window that fakes the camera deck state so the Wifi Camera tab
# can be tested without hardware. Only appears when the client is started with
# the environment variable CFCLIENT_WIFI_CAMERA_DEV=1
# ============================================================================

import os
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QSlider, QSpinBox, QVBoxLayout, QWidget)

from cfclient.utils.wifi_mode import WifiMode

ENV_VAR = 'CFCLIENT_WIFI_CAMERA_DEV'


def maybe_show_dev_panel(tab):
    if os.environ.get(ENV_VAR) != '1':
        return
    tab._dev_panel = WifiCameraDevPanel(tab)
    tab._dev_panel.show()


class WifiCameraDevPanel(QWidget):
    def __init__(self, tab):
        super().__init__(tab, Qt.WindowType.Window)
        self._tab = tab
        self.setWindowTitle('Wifi Camera DEV MODE (remove before commit)')

        self._deck = QCheckBox('Wifi connected to camera deck')
        self._pc = QCheckBox('Wifi connection on PC')
        self._mode = QComboBox()
        for mode, name in ((WifiMode.JOIN, 'Join a network'), (WifiMode.CREATE, 'Create a network'),
                           (WifiMode.BOTH, 'Both')):
            self._mode.addItem(name, mode)
        self._ssid = QLineEdit('Crazyflie-Network')
        self._own_ssid = QLineEdit('Crazyflie-Deck')

        self._signal_valid = QCheckBox('Signal known')
        self._signal = QSlider(Qt.Orientation.Horizontal)
        self._signal.setRange(-100, -30)
        self._signal.setValue(-50)
        self._signal_label = QLabel()

        self._streaming = QCheckBox('Streaming (enables Record button)')
        # Fakes the readings of the link indicator while "Streaming" is on: per 2 s, 60 frames made, and where they go
        self._health = QComboBox()
        for name, case in (('Off', None), ('All frames through', {}), ('Wifi stalls', {'link_stalled': 12}),
                           ('Lost on the way', {'lost': 20}), ('Deck cannot keep up', {'skipped': 15}),
                           ('Frames too large', {'invalid': 6}), ('Out of memory', {'no_memory': 4}),
                           ('Old firmware (no counters)', {'old': 8})):
            self._health.addItem(name, case)
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(2000)
        self._health_timer.timeout.connect(self._fake_health_reading)
        self._health_counts = None
        self._recording = QCheckBox('Recording (only while streaming)')
        self._recording.setEnabled(False)
        self._flight = QCheckBox('Flight controls enabled')
        self._size = QComboBox()
        for size in ((1280, 720), (640, 480), (640, 360), (480, 480), (320, 240), (1280, 240)):
            self._size.addItem('%d x %d' % size, size)

        form = QFormLayout()
        form.addRow('Wifi mode', self._mode)
        form.addRow(self._deck)
        form.addRow(self._pc)
        form.addRow('Joined network', self._ssid)
        form.addRow('Own network', self._own_ssid)
        form.addRow(self._signal_valid)
        form.addRow(self._signal_label, self._signal)
        form.addRow(self._streaming)
        form.addRow('Fake stream health', self._health)
        form.addRow(self._recording)
        form.addRow(self._flight)
        form.addRow('Stream size', self._size)

        # The Wifi dialog is opened by the main window in the real client, so this has its own to try
        self._link = QComboBox()
        for name, uri in (('Not connected', None), ('Radio', 'radio://0/80/2M'), ('USB', 'usb://0')):
            self._link.addItem(name, uri)
        self._open_dialog = QPushButton('Open Wifi dialog')
        self._result_ok = QPushButton('Setup succeeded')
        self._result_failed = QPushButton('Setup failed')
        dialog_buttons = QHBoxLayout()
        for button in (self._open_dialog, self._result_ok, self._result_failed):
            dialog_buttons.addWidget(button)
        # Channels for the Wifi dialog, the radio ones are read from the Crazyflie over USB in the real client
        self._radio_channel = QSpinBox()
        self._radio_channel.setRange(0, 125)
        self._radio_channel.setValue(80)
        self._radio_speed = QComboBox()
        for speed, name in enumerate(('250 Kbit/s', '1 Mbit/s', '2 Mbit/s')):
            self._radio_speed.addItem(name, speed)
        self._radio_speed.setCurrentIndex(2)
        self._deck_wifi_channel = QSpinBox()
        self._deck_wifi_channel.setRange(0, 13)
        self._deck_wifi_channel.setSpecialValueText('none')
        self._fake_scan = QPushButton('Fake network scan')
        self._fake_deck_rows = QPushButton('Fake camera deck, exposure in rows')
        self._fake_deck_us = QPushButton('Fake camera deck, exposure in us')
        channel_form = QFormLayout()
        channel_form.addRow('Radio channel', self._radio_channel)
        channel_form.addRow('Radio speed', self._radio_speed)
        channel_form.addRow('Deck Wifi channel', self._deck_wifi_channel)
        self._dialog = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Fakes camera state, not connected to anything.'))
        layout.addLayout(form)
        layout.addWidget(QLabel('Wifi dialog (its own copy, follows the link type below)'))
        layout.addWidget(self._link)
        layout.addLayout(dialog_buttons)
        layout.addLayout(channel_form)
        layout.addWidget(self._fake_scan)
        layout.addWidget(QLabel('Camera settings: use a fake deck that follows the firmware rules'))
        layout.addWidget(self._fake_deck_rows)
        layout.addWidget(self._fake_deck_us)
        self._fake_deck_rows.clicked.connect(lambda: self._use_fake_deck(True))
        self._fake_deck_us.clicked.connect(lambda: self._use_fake_deck(False))
        self._radio_channel.valueChanged.connect(self._apply_channels)
        self._radio_speed.currentIndexChanged.connect(self._apply_channels)
        self._deck_wifi_channel.valueChanged.connect(self._apply_channels)
        self._fake_scan.clicked.connect(
            lambda: self._dialog and self._dialog.set_scan_results([('Lab-Router', 1), ('Office', 6), ('Guest', 13)]))
        self._open_dialog.clicked.connect(self._show_dialog)
        self._link.currentIndexChanged.connect(self._apply_link)
        self._result_ok.clicked.connect(lambda: self._dialog and self._dialog.set_setup_result(True))
        self._result_failed.clicked.connect(
            lambda: self._dialog and self._dialog.set_setup_result(False, 'wrong password'))

        for box in (self._deck, self._pc, self._signal_valid, self._flight):
            box.toggled.connect(self._apply)
        self._ssid.textChanged.connect(self._apply)
        self._own_ssid.textChanged.connect(self._apply)
        self._mode.currentIndexChanged.connect(self._apply)
        self._size.currentIndexChanged.connect(lambda _: self._tab.set_stream_size(*self._size.currentData()))
        self._signal.valueChanged.connect(self._apply)
        self._streaming.toggled.connect(self._apply_streaming)
        self._health.currentIndexChanged.connect(self._apply_health)
        self._recording.toggled.connect(self._apply_recording)

        self._apply()

    def _use_fake_deck(self, exposure_rows):
        from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, fake_deck
        self._tab._deck_controller.attach(fake_deck(FakeCameraEndpoint(exposure_rows=exposure_rows)))

    def _show_dialog(self):
        from cfclient.ui.dialogs.wifi_dialog import WifiCameraDialog
        if self._dialog is None:
            from cfclient.utils.camera_deck_fake import FakeWifi
            from cfclient.utils.camera_wifi import CameraWifi
            # The dialog scans and joins with a fake deck, which keeps its state between the clicks. Joining
            # "QuatroGansos" works with the password "correct-password", the other networks work like that too.
            fake = FakeWifi(scan_seconds=1.0, join_seconds=1.5)
            wifi = CameraWifi(fake, fake.contracts)
            self._dialog = WifiCameraDialog(self._tab._helper, wifi_factory=lambda: wifi)
        self._apply_link()
        self._dialog.show()

    def _apply_link(self, *_):
        if self._dialog is not None:
            self._dialog.set_link(self._link.currentData())
            self._apply_channels()

    def _apply_channels(self, *_):
        if self._dialog is not None:
            self._dialog.set_radio_settings(self._radio_channel.value(), self._radio_speed.currentData())
            self._dialog.set_wifi_channel(self._deck_wifi_channel.value() or None)

    def _apply(self, *_):
        tab = self._tab
        tab.set_wifi_mode(self._mode.currentData())
        tab.set_camera_status(self._deck.isChecked(), self._pc.isChecked(), self._ssid.text() or None,
                              self._own_ssid.text() or None)

        dbm = self._signal.value()
        self._signal_label.setText('%d dBm' % dbm)
        if self._deck.isChecked() and self._signal_valid.isChecked():
            tab.set_signal_strength(dbm)
        else:
            tab.set_signal_strength(None)

        tab._set_commander_enabled(self._flight.isChecked())

    def _apply_streaming(self, streaming):
        self._tab.set_streaming(streaming)
        self._recording.setEnabled(streaming)
        if not streaming:
            self._recording.setChecked(False)

    def _apply_health(self, *_):
        case = self._health.currentData()
        self._health_counts = None
        self._tab._health.reset()
        if case is None:
            self._health_timer.stop()
        else:
            self._fake_health_reading()
            self._health_timer.start()

    def _fake_health_reading(self):
        from cfclient.utils.camera_stream import StreamStats
        from cfclient.utils.stream_health import DeckCounters
        case = self._health.currentData()
        if case is None or not self._streaming.isChecked():
            return
        if self._health_counts is None:
            # deck counters, then shown, broken, packets and packets missing
            self._health_counts = [5000, 5000, 0, 0, 0, 0, 0, 0, 0, 0]
        c = self._health_counts
        made = 60
        dropped = {key: case.get(key, 0) for key in ('link_stalled', 'no_memory', 'send_error', 'invalid')}
        sent = made - case.get('skipped', 0) - sum(dropped.values())
        lost = case.get('lost', 0) + case.get('old', 0)
        c[0] += made
        c[1] += sent
        for index, key in enumerate(('link_stalled', 'no_memory', 'send_error', 'invalid')):
            c[2 + index] += dropped[key]
        c[6] += sent - lost
        c[7] += lost
        c[8] += (sent - lost) * 46 + lost * 44
        c[9] += lost * 2
        stats = StreamStats(c[6], c[7], 0.0, 0, c[8], c[9])
        self._tab._stream_controller.stats = lambda: stats
        counters = None if 'old' in case else DeckCounters(*c[:6])
        dbm = self._signal.value() if self._deck.isChecked() and self._signal_valid.isChecked() else None
        self._tab._link_read(counters, dbm)

    def _apply_recording(self, recording):
        self._tab.set_recording(recording)
        if not recording:
            # Fake the downloaded file that the lib will report when a recording stops
            name = 'rec%s_1.jpeg' % time.strftime('%y%m%d')
            self._tab.set_recording_saved(os.path.join(os.path.expanduser('~'), name))
