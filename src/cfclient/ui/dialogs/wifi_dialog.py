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
The WiFi camera dialog is used to connect to and control WiFi cameras.
"""

import logging
import os
from enum import Enum

from PyQt6 import QtWidgets, uic
from PyQt6.QtCore import QEvent, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import QApplication, QPushButton

import cfclient
from cflib.crazyflie.mem import MemoryElement
from cfclient.ui.widgets.segmented_control import Segment, SegmentedControl
from cfclient.utils import radio_wifi_channels as channels
from cfclient.utils.wifi_mode import WifiMode

__author__ = 'Bitcraze AB'
__all__ = ['WifiCameraDialog']

logger = logging.getLogger(__name__)

ICON_PATH = os.path.join(cfclient.module_path, 'ui', 'icons')
STATUS_ICON_SIZE = 16

# How much of the highlight color is mixed into the window color for the notice box, which makes it
# stand out from the dialog without a color of its own, so it works with every theme
BANNER_TINT = 0.12
BANNER_BORDER_TINT = 0.5
BANNER_STYLE = 'QFrame#linkBanner { background-color: %s; border: 1px solid %s; border-radius: 4px; }'


class LinkKind(Enum):
    NONE = 1    # Not connected to a Crazyflie
    RADIO = 2   # Connected over radio
    OTHER = 3   # Connected in some other way than USB
    USB = 4     # Connected over USB


# The Wifi credentials are sent to the deck through the Crazyflie, and the radio link is not encrypted.
# Over USB nobody can listen in, so the settings can only be changed when connected over USB.
USB_LINK_PREFIX = 'usb://'
RADIO_LINK_PREFIX = 'radio://'
LINK_BANNER_TEXTS = {
    LinkKind.NONE: 'To change the Wifi settings, connect to the Crazyflie over USB.',
    LinkKind.RADIO: 'You are connected to the Crazyflie over radio. To change the Wifi settings, '
                    'disconnect and connect to the Crazyflie over USB instead.',
    LinkKind.OTHER: 'To change the Wifi settings, connect to the Crazyflie over USB instead.',
}
SENDING_HINT = 'Sending the Wifi settings over USB...'
SETUP_DONE_HINT = 'The Wifi settings are saved. You can now connect to the Crazyflie over radio again.'
# The computer has to join the deck's own network too, which only it can do
SETUP_CREATED_HINT = ('The network "%s" is created. Connect this computer to it in the Wifi settings of your '
                      'operating system, and connect to the Crazyflie over radio again.')
SETUP_FAILED_HINT = 'The Wifi settings could not be set up: %s'

# The ways the camera deck can be connected, in the order they are shown. The second
# description line is shown in bold, as the thing the user has to take care of.
MODES = [WifiMode.JOIN, WifiMode.CREATE, WifiMode.BOTH]
MODE_NAMES = ['Join a network', 'Create a network', 'Both']
# Shown on the segments, which are rich text
MODE_LABELS = ['Join a network<br>(Recommended)', 'Create a network', 'Both']
MODE_DESCRIPTIONS = [
    ('The Wifi Camera deck joins an existing Wifi network, such as a router.',
     'This computer must be on the same network.'),
    ('The Wifi Camera deck creates its own Wifi network, useful where there is no router.',
     'This computer must join the deck\'s network, and loses its other Wifi connection.'),
    ('The Wifi Camera deck joins an existing network and also creates its own.',
     'Not tested on the camera deck yet.'),
]

# The Wifi channels to choose from for the deck's own network, from the region of the deck, see
# radio_wifi_channels.py. Channel 6 is the SDK's default.
CHANNELS = channels.WIFI_CHANNELS_ALLOWED
DEFAULT_CHANNEL = 6
PASSWORD_MIN_LENGTH = 8

wifi_camera_dialog_class = uic.loadUiType(cfclient.module_path +
                                          "/ui/dialogs/wifi_dialog.ui")[0]


class WifiCameraDialog(QtWidgets.QWidget, wifi_camera_dialog_class):
    """Dialog for connecting to and controlling WiFi cameras"""

    _link_connected_signal = pyqtSignal(str)
    _link_disconnected_signal = pyqtSignal(str)
    _radio_settings_signal = pyqtSignal(int, int)

    def __init__(self, helper, *args):
        super(WifiCameraDialog, self).__init__(*args)
        self.setupUi(self)

        self._helper = helper
        self._link_kind = LinkKind.NONE
        # The radio channel and speed of the Crazyflie, None until they have been read
        self._radio_channel = None
        self._radio_speed = None
        # The Wifi channel of the network the deck is on, and of the network picked from the scan
        self._deck_wifi_channel = None
        self._scan_networks = []
        self._selected_network = (None, None)
        # What was last sent to the deck, to say what to do next when it has worked
        self._last_setup = None

        self._banner_style = ''
        self._apply_banner_style()

        # Text uses the client's default font size, only the key labels are bold
        for label in (self.modeHeadingLabel, self.statusLabel):
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        self.statusIconLabel.setFixedSize(STATUS_ICON_SIZE, STATUS_ICON_SIZE)

        self._mode_selector = SegmentedControl()
        self._mode_selector.set_segments([Segment(label) for label in MODE_LABELS])
        self.modeSelectorLayout.addWidget(self._mode_selector)
        self._mode_selector.currentIndexChanged.connect(self._on_mode_changed)
        self.modeSelectorLayout.addStretch()

        for channel in CHANNELS:
            self.createChannelCombo.addItem(str(channel), channel)
        self.createChannelCombo.setCurrentIndex(CHANNELS.index(DEFAULT_CHANNEL))
        self.createChannelCombo.currentIndexChanged.connect(self._update_channel_guidance)
        # Only the user's own choice of channel is left alone when the radio channel becomes known
        self._channel_chosen = False
        self.createChannelCombo.activated.connect(self._on_channel_chosen)

        self.scanButton.clicked.connect(self._on_scan_clicked)
        self.connectButton.clicked.connect(self._on_connect_clicked)
        self.networkNameEdit.textChanged.connect(self._update_connect_button)
        self.networkNameEdit.textChanged.connect(self._on_network_name_edited)

        self.createButton.clicked.connect(self._on_create_clicked)
        self.createNameEdit.textChanged.connect(self._update_create_button)
        self.createPasswordEdit.textChanged.connect(self._update_create_button)
        self.createSecurityCombo.currentIndexChanged.connect(self._update_create_button)

        self._update_create_button()
        self._width_fixed = False
        self._on_mode_changed(self._mode_selector.current_index())

        self.set_status('Not Connected')

        # Follow the link to the Crazyflie, as the settings can only be changed over USB
        self._link_connected_signal.connect(self.set_link)
        self._link_disconnected_signal.connect(lambda _: self.set_link(None))
        self._helper.cf.connected.add_callback(self._link_connected_signal.emit)
        self._helper.cf.disconnected.add_callback(self._link_disconnected_signal.emit)
        self._radio_settings_signal.connect(self.set_radio_settings)
        self.set_link(self._current_link_uri())
        self._update_channel_guidance()

    def _apply_banner_style(self):
        # From the application palette, the widget's own changes when its style sheet is set
        palette = QApplication.palette()
        window = palette.window().color()
        highlight = palette.highlight().color()
        def tinted(amount):
            return QColor(*(round(w * (1 - amount) + h * amount)
                            for w, h in ((window.red(), highlight.red()), (window.green(), highlight.green()),
                                         (window.blue(), highlight.blue()))))

        style = BANNER_STYLE % (tinted(BANNER_TINT).name(), tinted(BANNER_BORDER_TINT).name())
        if style != self._banner_style:
            self._banner_style = style
            self.linkBanner.setStyleSheet(style)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            self._apply_banner_style()

    def _current_link_uri(self):
        cf = self._helper.cf
        uri = cf.link_uri if cf.is_connected() else None
        return uri if isinstance(uri, str) and uri else None

    def set_link(self, uri):
        """Tell the dialog how the Crazyflie is connected, uri is None when it is not connected"""
        if not uri:
            kind = LinkKind.NONE
        elif uri.startswith(USB_LINK_PREFIX):
            kind = LinkKind.USB
        elif uri.startswith(RADIO_LINK_PREFIX):
            kind = LinkKind.RADIO
        else:
            kind = LinkKind.OTHER
        self._link_kind = kind

        usb = kind == LinkKind.USB
        if usb:
            self._read_radio_settings()
        self.linkBanner.setVisible(not usb)
        if not usb:
            self.linkBannerLabel.setText(LINK_BANNER_TEXTS[kind])
            # Never leave a typed password behind when the settings can no longer be sent
            self._clear_passwords()
            self.statusHintLabel.setText('')
        # The status stays readable, the rest needs USB
        for widget in (self._mode_selector, self.joinPanel, self.createPanel):
            widget.setEnabled(usb)
        self.statusHintLabel.setVisible(bool(self.statusHintLabel.text()))
        self._fit_size()

    def _fit_size(self, again=True):
        """Resize to fit the contents. The height has to be the one for the width, as the wrapped
        texts are taller when the dialog is narrow, adjustSize() does not take that into account and
        squeezes the rest. New widgets only get their real size hints when they are shown, so it is
        done once more after the event loop has had a turn."""
        layout = self.layout()
        layout.invalidate()
        layout.activate()
        width = max(self.minimumWidth(), layout.sizeHint().width())
        self.resize(width, layout.totalHeightForWidth(width))
        if again:
            QTimer.singleShot(0, lambda: self._fit_size(False))

    def _clear_passwords(self):
        self.passwordEdit.clear()
        self.createPasswordEdit.clear()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._clear_passwords()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._width_fixed:
            # Measured when first shown, as the widths are only right after the style and fonts are applied
            self._width_fixed = True
            self._fix_width_across_modes()

    def _fix_width_across_modes(self):
        """Make the dialog as wide as its widest mode, so it doesn't change width when switching"""
        current = self._mode_selector.current_index()
        width = 0
        for mode in range(len(MODE_NAMES)):
            self._on_mode_changed(mode)
            self.layout().invalidate()
            self.layout().activate()
            width = max(width, self.sizeHint().width())
        self.setMinimumWidth(width)
        self._on_mode_changed(current)

    def _on_mode_changed(self, mode):
        # TODO: apply the mode through the camera lib
        logger.info('Connection mode [%s]', MODE_NAMES[mode])
        description, emphasis = MODE_DESCRIPTIONS[mode]
        self.modeDescriptionLabel.setText('<p>%s</p><p><b>%s</b></p>' % (description, emphasis))
        wifi_mode = MODES[mode]
        self.joinPanel.setVisible(wifi_mode in (WifiMode.JOIN, WifiMode.BOTH))
        self.createPanel.setVisible(wifi_mode in (WifiMode.CREATE, WifiMode.BOTH))
        self._fit_size()

    def _on_create_clicked(self):
        # TODO: create the network through the camera lib, over the USB link
        logger.info('Create network [%s] on channel [%s]', self.createNameEdit.text(),
                    self.createChannelCombo.currentData())
        self._last_setup = ('create', self.createNameEdit.text())
        self._settings_sent()

    def _update_create_button(self):
        is_open = self.createSecurityCombo.currentIndex() == 1
        self.createPasswordEdit.setEnabled(not is_open)
        self.createPasswordLabel.setEnabled(not is_open)
        password_ok = is_open or len(self.createPasswordEdit.text()) >= PASSWORD_MIN_LENGTH
        self.createButton.setEnabled(bool(self.createNameEdit.text()) and password_ok)

    def _on_scan_clicked(self):
        # TODO: scan for networks through the camera lib and call set_scan_results()
        logger.info('Scan for networks clicked')

    def _on_connect_clicked(self):
        # TODO: connect to the network through the camera lib, over the USB link
        # (self.passwordEdit.text() is the password, never log it)
        logger.info('Connect clicked for network [%s]', self.networkNameEdit.text())
        self._last_setup = ('join', self.networkNameEdit.text())
        self._settings_sent()

    def _settings_sent(self):
        # The password is not kept in the dialog after it has been handed on
        self._clear_passwords()
        self._set_hint(SENDING_HINT)

    def set_setup_result(self, success, reason=None):
        """Show how setting up the Wifi went. The reason is the one the deck reports for a failure,
        never show the password."""
        if success:
            kind, name = self._last_setup or ('join', '')
            if kind == 'create':
                self._set_hint(SETUP_CREATED_HINT % name)
            else:
                self._set_hint(SETUP_DONE_HINT)
        else:
            self._set_hint(SETUP_FAILED_HINT % (reason or 'unknown reason'))

    def _set_hint(self, text):
        self.statusHintLabel.setText(text)
        self.statusHintLabel.setVisible(bool(text))
        self._fit_size()

    def _on_scan_result_clicked(self, name, channel=None):
        self._selected_network = (name, channel)
        self.networkNameEdit.setText(name)
        self.passwordEdit.setFocus()
        self._update_channel_guidance()

    def _on_network_name_edited(self, text):
        # The channel is only known for a network picked from the scan, not for one that is typed
        if text != self._selected_network[0]:
            self._selected_network = (None, None)
            self._update_channel_guidance()

    def _update_connect_button(self):
        self.connectButton.setEnabled(bool(self.networkNameEdit.text()))

    def set_status(self, text, connected=False):
        self.statusLabel.setText(text)
        icon = 'check-circle-fill.svg' if connected else 'x-circle-fill.svg'
        self.statusIconLabel.setPixmap(
            QIcon(os.path.join(ICON_PATH, icon)).pixmap(STATUS_ICON_SIZE, STATUS_ICON_SIZE))

    def set_scan_results(self, networks):
        """Show the networks found by a scan, as names or as (name, wifi channel) pairs"""
        self._scan_networks = [network if isinstance(network, tuple) else (network, None) for network in networks]
        self._update_scan_buttons()

    def _update_scan_buttons(self):
        layout = self.scanResultsLayout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        for name, channel in self._scan_networks:
            text = name
            if channel is not None:
                note = 'channel %d' % channel
                if self._conflicts_with_radio(channel):
                    note += ', may overlap radio'
                text = '%s  (%s)' % (name, note)
            button = QPushButton(text)
            button.clicked.connect(lambda checked=False, n=name, c=channel: self._on_scan_result_clicked(n, c))
            layout.addWidget(button)

    # ---- Radio and Wifi channels --------------------------------------------------------------------
    # The radio of the Crazyflie and the Wifi of the deck are both on 2.4 GHz, so their channels have to
    # be apart. Only advice, nothing is blocked.
    # TODO(hardware test): the distances are estimates, see radio_wifi_channels.py. They have to be tested
    # with a real deck and Crazyradio, and the texts below may need to change with the results.

    def _read_radio_settings(self):
        """Read the radio channel and speed from the Crazyflie, as Configure 2.x does"""
        try:
            mems = self._helper.cf.mem.get_mems(MemoryElement.TYPE_I2C)
            if len(mems) > 0:
                mems[0].update(self._radio_memory_read)
        except Exception as e:
            logger.warning('Could not read the radio settings: %s', e)

    def _radio_memory_read(self, mem):
        try:
            self._radio_settings_signal.emit(int(mem.elements['radio_channel']), int(mem.elements['radio_speed']))
        except (KeyError, TypeError, ValueError) as e:
            logger.warning('Could not read the radio settings: %s', e)

    def _on_channel_chosen(self, _):
        self._channel_chosen = True

    def _pick_safe_default_channel(self):
        """Start from the channel closest to the default that works with the radio channel"""
        if self._channel_chosen or self._radio_channel is None:
            return
        working = channels.compatible_wifi_channels(self._radio_channel, self._radio_speed, CHANNELS)
        if working and self.createChannelCombo.currentData() not in working:
            best = min(working, key=lambda channel: abs(channel - DEFAULT_CHANNEL))
            self.createChannelCombo.setCurrentIndex(self.createChannelCombo.findData(best))

    def set_radio_settings(self, channel, speed):
        """Tell the dialog the radio channel and speed (0 = 250 Kbit/s, 1 = 1 Mbit/s, 2 = 2 Mbit/s) that
        the Crazyflie uses, None for channel when they are not known"""
        self._radio_channel = channel
        self._radio_speed = speed
        self._pick_safe_default_channel()
        self._update_channel_guidance()

    def set_wifi_channel(self, channel):
        """Tell the dialog the Wifi channel the deck is on now, None when not on a network"""
        self._deck_wifi_channel = channel
        self._update_channel_guidance()

    def _radio(self):
        """The radio channel and speed to compare with, the Crazyflie's default when they are not known"""
        if self._radio_channel is None:
            return channels.DEFAULT_RADIO_CHANNEL, channels.DEFAULT_RADIO_SPEED
        return self._radio_channel, self._radio_speed

    def _conflicts_with_radio(self, wifi_channel):
        """If the Wifi channel overlaps the radio channel, False when the radio channel is not known"""
        if self._radio_channel is None:
            return False
        return channels.conflicts(self._radio_channel, self._radio_speed, wifi_channel)

    def _radio_text(self):
        channel, _ = self._radio()
        return 'radio channel %d' % channel

    def _speed_tip(self):
        # From the client's user guide: the slowest speed collides with Wifi more easily
        if self._radio_channel is not None and self._radio_speed == 0:
            return ' Faster radio speeds (1 or 2 Mbit/s) also lower the risk.'
        return ''

    def _radio_fix_text(self, wifi_channel):
        """Which radio channels work with the Wifi channel, as advice for Configure 2.x"""
        _, speed = self._radio()
        return channels.format_ranges(channels.compatible_radio_channels(wifi_channel, speed)) or 'none'

    def _wifi_ok_text(self):
        """Which Wifi channels work with the radio channel"""
        radio_channel, speed = self._radio()
        return channels.format_ranges(channels.compatible_wifi_channels(radio_channel, speed)) or 'none'

    def _update_channel_guidance(self, *_):
        radio = self._radio_text()
        # Create: the Wifi channel is chosen here
        for index in range(self.createChannelCombo.count()):
            channel = self.createChannelCombo.itemData(index)
            overlaps = self._conflicts_with_radio(channel)
            self.createChannelCombo.setItemText(index, '%d  (may overlap radio)' % channel if overlaps
                                                else str(channel))
        # Only said when there is something to do, the channels in the list that may overlap are marked
        selected = self.createChannelCombo.currentData()
        text = ''
        if selected is not None and self._conflicts_with_radio(selected):
            text = 'Wifi channel %d may overlap %s. Recommended: %s.%s' % (
                selected, radio, self._wifi_ok_text(), self._speed_tip())
        self._set_label(self.createChannelHintLabel, text)

        # Join: the network decides the channel, so it is the radio channel that can be changed. Only said
        # for a conflict, the networks in the scan list that may overlap are marked
        name, network_channel = self._selected_network
        text = ''
        if network_channel is not None and self._conflicts_with_radio(network_channel):
            text = 'Wifi channel %d may overlap %s. Recommended radio channels: %s (change in Configure 2.x).%s' % (
                network_channel, radio, self._radio_fix_text(network_channel), self._speed_tip())
        self._set_label(self.joinChannelHintLabel, text)

        # The network the deck is on now, only said for a conflict
        wifi = self._deck_wifi_channel
        text = ''
        if wifi is not None and self._conflicts_with_radio(wifi):
            text = 'Wifi channel %d may overlap %s. Recommended radio channels: %s (change in Configure 2.x).%s' % (
                wifi, radio, self._radio_fix_text(wifi), self._speed_tip())
        self._set_label(self.statusChannelLabel, text)

        self._update_scan_buttons()
        self._fit_size()

    @staticmethod
    def _set_label(label, text):
        label.setText(text)
        label.setVisible(bool(text))
