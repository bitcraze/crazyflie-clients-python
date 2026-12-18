#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
#     ||          ____  _ __
#  +------+      / __ )(_) /_______________ _____  ___
#  | 0xBC |     / __  / / __/ ___/ ___/ __ `/_  / / _ \
#  +------+    / /_/ / / /_/ /__/ /  / /_/ / / /_/  __/
#   ||  ||    /_____/_/\__/\___/_/   \__,_/ /___/\___/
#
#  Copyright (C) 2011-2025 Bitcraze AB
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
The Wifi Camera Tab shows stream, settings and controls for the Wifi Camera deck.
"""

import html
import ipaddress
import logging
import math
import os
import time
from enum import Enum

from PyQt6 import uic
from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPalette, QPixmap
from PyQt6.QtNetwork import QAbstractSocket, QNetworkInterface
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QFileDialog, QMessageBox, QPushButton,
                             QSizePolicy, QSpacerItem)

import cfclient

from cflib.crazyflie.log import LogConfig

from cfclient.utils import radio_wifi_channels as channels
from cfclient.utils.camera_deck import output_size
from cfclient.utils.stream_health import CAUSES, RECENT_SECONDS, StreamHealth, signal_quality
from cfclient.utils.config import Config
from cfclient.utils.input import JoystickReader
from cfclient.utils.wifi_mode import WifiMode

from cfclient.ui.tab_toolbox import TabToolbox
from cfclient.ui.camera_deck_controller import CameraDeckController
from cfclient.ui.camera_stream_controller import NO_ANSWER_MESSAGE, CameraStreamController
from cfclient.ui.radio_settings_reader import RadioSettingsReader
from cfclient.ui.widgets.camera_settings import CameraSettingsPanel
from cfclient.ui.widgets.link_health import (COLOR_BAD, COLOR_MEDIUM, COLOR_NEUTRAL, LEVEL_COLORS,
                                             RADIO_CONFLICT_RISK, ConnectionStatus, LinkHealthPopup, bars_pixmap,
                                             details_html, devices_text, dot_pixmap, network_advice, signal_bars,
                                             signal_word, video_status, warning_html)
from cfclient.ui.widgets.video_widget import VideoWidget
from cfclient.utils.camera_recorder import next_recording_path

__author__ = 'Bitcraze AB'
__all__ = ['WifiCameraTab']

logger = logging.getLogger(__name__)

SETTINGS_FILE_FILTER = 'Camera settings *.yaml;;All *.*'

wifi_camera_tab_class = uic.loadUiType(cfclient.module_path +
                                       "/ui/tabs/wifiCameraTab.ui")[0]

ICON_PATH = os.path.join(cfclient.module_path, 'ui', 'icons')

STALLED_MESSAGE = 'No video from the camera deck'
# When no video came and this computer does not seem to be on the deck's network, said before the advice
STREAM_NO_VIDEO_MESSAGE = 'No video came from the camera deck.'

COLOR_RED = '#F01111'
COLOR_STREAM = '#5CC059'
COLOR_CAMERA = '#CCCCCC'
COLOR_ICON_ENABLED = '#202020'
COLOR_ICON_DISABLED = '#B4B4B4'
# A window color with less lightness than this (of 255) is a dark theme
DARK_THEME_LIGHTNESS = 128
TINT_OPACITY = 0.15
RECORDING_DIM_OPACITY = TINT_OPACITY
RECORDING_BLINK_MS = 500
RECORDING_SAVED_BAR_MS = 10000
# Where the recordings go: a folder of the config folder, like the log data and the lighthouse sessions. It can be
# opened from the menu, and from the bar that tells a recording is saved.
RECORDING_DIR = os.path.join(cfclient.config_path, 'recordings')
VIDEO_ASPECT = 16 / 9
VIDEO_MIN_WIDTH = 320
VIDEO_MIN_HEIGHT = round(VIDEO_MIN_WIDTH / VIDEO_ASPECT)
DEFAULT_STREAM_SIZE = (1280, 720)
DISCONNECTED_BANNER = 'Crazyflie disconnected'
# How often it is looked at whether this computer is on the network of the deck, in milliseconds
NETWORK_CHECK_MS = 3000
NOT_CONNECTED_TITLE = 'Crazyflie Not Connected:'
NOT_CONNECTED_HINT = 'Connect to a Crazyflie to use the camera.'
SETTINGS_NOT_CONNECTED_TIP = 'Connect to a Crazyflie with a camera deck to change the camera settings.'
SETTINGS_NO_DECK_TIP = 'No camera deck answers on this Crazyflie, so the settings cannot be changed.'
FLIGHT_NOT_CONNECTED_TIP = 'Connect to a Crazyflie to use Command Based Flight.'
STREAM_NOT_CONNECTED_TIP = 'Connect to the Crazyflie so that the client can find the camera deck.'
# The name of the Wifi dialog, its window and the item of the menu that opens it, which the button in the video
# area is called too
WIFI_DIALOG_NAME = 'Wifi Camera Settings'
# The least width of the message in the video area, in pixels, so that a long one wraps in lines that read well
HINT_MIN_WIDTH = 340
WIFI_SETUP_HINT = 'To set up Wifi, connect to the Crazyflie over USB first.'
# Why, such as a password that is not accepted, is told in the dialog, where it can be changed
JOIN_FAILED_ADVICE = 'Open %s to see why.' % WIFI_DIALOG_NAME
# The deck lost the network it was on. It keeps trying to join it again, so there is nothing to set up.
NETWORK_LOST_TEXT = 'The camera deck lost the network%s. It keeps trying to connect again.'
NETWORK_LOST_ADVICE = 'Move the Crazyflie closer to the router, and check that the network is still on.'

# What the Wifi row of the checklist says for each way of connecting. Only the deck is checked: whether this computer
# can reach it is not known for certain until the video comes, as a router can connect two networks, so for the
# computer there is advice instead (network_advice).
WIFI_CHECKLIST_TEXTS = {
    WifiMode.JOIN: 'Wifi Connection to Camera Deck',
    WifiMode.CREATE: 'Wifi Network Created on Camera Deck',
    WifiMode.BOTH: 'Wifi Connection and Network on Camera Deck',
}


def _rgba(color, opacity):
    """A color with opacity as a stylesheet rgba() string"""
    c = QColor(color)
    return 'rgba(%d, %d, %d, %d%%)' % (c.red(), c.green(), c.blue(), round(opacity * 100))


# Padding for both toolbar buttons in every state, so the size of the stream button does not depend on
# whether its colored (enabled) style applies and the two buttons are laid out the same way
TOOLBAR_BUTTON_STYLE = 'QPushButton#streamButton, QPushButton#recordButton { padding: 4px 10px; }'


def _stream_button_style(fill, border):
    # No text color on purpose, so it follows the theme (white on dark themes)
    return TOOLBAR_BUTTON_STYLE + (
        'QPushButton#streamButton:enabled {'
        ' background-color: %s; border: 1px solid %s; border-radius: 2px; }'
        % (fill, border))


# A button on the dark video area (the colors of videoFrame in the .ui file are #181818 and #d0d0d0): dark, with a
# light text and a border that is not louder than the text, and one step lighter when the mouse is over it
STYLE_DARK_BUTTON = (
    'QPushButton { background-color: #2e2e2e; color: #d0d0d0; border: 1px solid #4a4a4a; border-radius: 2px;'
    ' padding: 4px 12px; }'
    'QPushButton:hover { background-color: #3a3a3a; border-color: #6a6a6a; }'
    'QPushButton:pressed { background-color: #242424; }'
    'QPushButton:focus { border-color: #8a8a8a; }')

STYLE_STREAM_BUTTON = _stream_button_style(_rgba(COLOR_STREAM, TINT_OPACITY), COLOR_STREAM)
STYLE_STOP_BUTTON = _stream_button_style(_rgba(COLOR_RED, TINT_OPACITY), COLOR_RED)


def _tinted_pixmap(name, color, size, opacity=1.0):
    """Load an icon SVG (drawn with currentColor) and fill it with a single color"""
    pixmap = QIcon(os.path.join(ICON_PATH, name)).pixmap(QSize(size, size))
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    fill = QColor(color)
    fill.setAlphaF(opacity)
    painter.fillRect(pixmap.rect(), fill)
    painter.end()
    return pixmap


def _padded_pixmap(pixmap, top):
    """Add transparent space above a pixmap, to nudge the icon down within its button"""
    padded = QPixmap(pixmap.width(), pixmap.height() + top)
    padded.fill(QColor(0, 0, 0, 0))
    painter = QPainter(padded)
    painter.drawPixmap(0, top, pixmap)
    painter.end()
    return padded


def theme_icon_colors(widget):
    """The colors of the icons that are drawn in the color of the text: the enabled one and the disabled one.
    On a dark theme they follow the palette, so that the icons are light, and on a light theme they are as chosen."""
    palette = widget.palette()
    if palette.color(QPalette.ColorRole.Window).lightness() < DARK_THEME_LIGHTNESS:
        return (palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText).name(),
                palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText).name())
    return COLOR_ICON_ENABLED, COLOR_ICON_DISABLED


def _tinted_icon(name, color, disabled_color=None, size=16, top_padding=0):
    """Build an icon that Qt switches to disabled_color when its widget is disabled"""
    icon = QIcon()
    for mode, fill in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, disabled_color or color)):
        pixmap = _tinted_pixmap(name, fill, size)
        icon.addPixmap(_padded_pixmap(pixmap, top_padding) if top_padding else pixmap, mode)
    return icon


UP_DOWN_ICON_TOP_PADDING = 3
# The arrow at the end of the status, which shows that a click opens the details, is smaller than the icons
DETAILS_ARROW_SIZE = 10


class CommanderAction(Enum):
    TAKE_OFF = 1
    LAND = 2
    UP = 3
    DOWN = 4
    LEFT = 5
    RIGHT = 6
    FORWARD = 7
    BACK = 8
    YAW_LEFT = 9
    YAW_RIGHT = 10


def _computer_is_on_network_of(ip):
    """True when this computer has an address in the network that the IP address (text) is in"""
    try:
        wanted = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for interface in QNetworkInterface.allInterfaces():
        for entry in interface.addressEntries():
            address = entry.ip()
            if address.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol or address.isLoopback():
                continue
            try:
                network = ipaddress.ip_network('%s/%s' % (address.toString(), entry.netmask().toString()),
                                               strict=False)
            except ValueError:
                continue
            if wanted in network:
                return True
    return False


class WifiCameraTab(TabToolbox, wifi_camera_tab_class):
    _log_data_signal = pyqtSignal(int, object, object)
    _log_error_signal = pyqtSignal(object, str)

    connectionFinishedSignal = pyqtSignal(str)
    disconnectedSignal = pyqtSignal(str)
    connectionLostSignal = pyqtSignal(str, str)
    # The user asked for the Wifi dialog of the camera deck, from a link in a message
    wifiSettingsRequested = pyqtSignal()
    # What the Wifi of the deck is doing changed, a WifiStatus or None when it is not known
    deckWifiChanged = pyqtSignal(object)

    LOG_NAME_CAN_FLY = 'sys.canfly'
    LOG_NAME_SUPERVISOR_INFO = 'supervisor.info'

    def __init__(self, helper):
        super(WifiCameraTab, self).__init__(helper, 'Wifi Camera')
        self.setupUi(self)

        self.disconnectedSignal.connect(self.disconnected)
        self.connectionFinishedSignal.connect(self.connected)
        # Incomming signals
        self._helper.cf.connected.add_callback(
            self.connectionFinishedSignal.emit)
        self._helper.cf.disconnected.add_callback(self.disconnectedSignal.emit)
        self.connectionLostSignal.connect(self._connection_lost)
        self._helper.cf.connection_lost.add_callback(self.connectionLostSignal.emit)

        self._log_data_signal.connect(self._log_data_received)
        self._log_error_signal.connect(self._logging_error)

        self._isConnected = False

        # Command Based Flight Control
        self._can_fly_deprecated = 0
        self.commanderTakeOffButton.clicked.connect(lambda: self._flight_command(CommanderAction.TAKE_OFF))
        self.commanderLandButton.clicked.connect(lambda: self._flight_command(CommanderAction.LAND))
        self.commanderLeftButton.clicked.connect(lambda: self._flight_command(CommanderAction.LEFT))
        self.commanderRightButton.clicked.connect(lambda: self._flight_command(CommanderAction.RIGHT))
        self.commanderForwardButton.clicked.connect(lambda: self._flight_command(CommanderAction.FORWARD))
        self.commanderBackButton.clicked.connect(lambda: self._flight_command(CommanderAction.BACK))
        self.commanderUpButton.clicked.connect(lambda: self._flight_command(CommanderAction.UP))
        self.commanderDownButton.clicked.connect(lambda: self._flight_command(CommanderAction.DOWN))
        self.commanderYawLeftButton.clicked.connect(lambda: self._flight_command(CommanderAction.YAW_LEFT))
        self.commanderYawRightButton.clicked.connect(lambda: self._flight_command(CommanderAction.YAW_RIGHT))
        self._update_flight_commander(False)

        # Supervisor
        self._supervisor_info_bitfield = 0
        self._supervisor_info_supported = True
        for widget in (self.supervisorTitleLabel, self.supervisorStateLabel):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(False)
            widget.setSizePolicy(policy)
        self.armButton.clicked.connect(self.updateArm)
        self._update_supervisor_and_arming(False)

        self._helper.cf.param.all_updated.add_callback(self._all_params_updated)

        self._wifi_mode = WifiMode.JOIN
        self._network = None
        self._deck_wifi = None      # what the deck says its Wifi is doing (a WifiStatus), None when it does not say
        self._network_lost = False  # the deck was on a network, lost it, and has not found it again
        self._lost_wifi = None      # what the deck said last before that, for the channel it was on
        self._stream_address = None
        self._signal_dbm = None
        self._streaming = False
        # The radio channel and speed the Crazyflie is flown on: the ones of the link over radio, and over USB the ones
        # stored in the Crazyflie. None when not known.
        self._radio = None
        self._radio_reader = RadioSettingsReader(self._helper.cf, self)
        self._radio_reader.radioSettingsRead.connect(self._radio_settings_read)
        # How the video gets through, from the stream and the counters of the deck, see stream_health.py
        self._health = StreamHealth()
        self._link_popup = None
        # The frames per second that arrive, and whether the video stopped coming, while it streams
        self._fps = 0.0
        self._stalled = False
        # The icon of the connection part of the status, by the kind of ConnectionStatus
        self._connection_icons = {
            'info': _tinted_pixmap('info-circle-fill.svg', COLOR_NEUTRAL, 16),
            'warn': QIcon(os.path.join(ICON_PATH, 'exclamation-triangle-fill.svg')).pixmap(16, 16),
            'ok': QIcon(os.path.join(ICON_PATH, 'check-circle-fill.svg')).pixmap(16, 16),
        }
        self.radioConflictIconLabel.setPixmap(
            QIcon(os.path.join(ICON_PATH, 'exclamation-triangle-fill.svg')).pixmap(14, 14))

        self._status_icons = {
            True: QIcon(os.path.join(ICON_PATH, 'check-circle-fill.svg')).pixmap(16, 16),
            False: QIcon(os.path.join(ICON_PATH, 'x-circle-fill.svg')).pixmap(16, 16),
        }
        self._camera_pixmaps = {
            True: _tinted_pixmap('camera-video.svg', COLOR_CAMERA, 48),
            False: _tinted_pixmap('camera-video-off.svg', COLOR_CAMERA, 48),
        }
        self._video_sizes = None
        self._stream_error = ''
        self._deck_available = False    # a camera deck answers on the Crazyflie, so its settings can be changed
        self.set_camera_status(False, False)
        self.recordingSavedIconLabel.setPixmap(self._status_icons[True])

        self.streamButton.setIcon(_tinted_icon('play-fill.svg', COLOR_STREAM, COLOR_ICON_DISABLED))
        self._record_icon_on = _tinted_icon('record-fill.svg', COLOR_RED)
        self._record_icon_dim = QIcon(_tinted_pixmap('record-fill.svg', COLOR_RED, 16, RECORDING_DIM_OPACITY))
        self._apply_theme_icons()
        self._theme_icons_ready = True

        self._stop_icon = _tinted_icon('stop-fill.svg', COLOR_RED, COLOR_ICON_DISABLED)
        self._stream_icon = self.streamButton.icon()
        self.streamButton.setStyleSheet(STYLE_STREAM_BUTTON)
        self.recordButton.setStyleSheet(TOOLBAR_BUTTON_STYLE)
        # Buttons with a style sheet do not get the platform's button font, which can be a different
        # size from the application font, so set the same one on both
        for button in (self.streamButton, self.recordButton):
            button.setFont(QApplication.font('QPushButton'))
        self._toolbar_buttons_matched = False
        self.streamButton.clicked.connect(self._on_stream_clicked)

        self._recording = False
        self._recording_start = 0.0
        self._recording_timer = QTimer(self)
        self._recording_timer.setInterval(RECORDING_BLINK_MS)
        self._recording_timer.timeout.connect(self._recording_tick)
        self.recordButton.clicked.connect(self._on_record_clicked)

        self._recording_path = None
        self.openFolderButton.clicked.connect(self._open_recording_folder)
        self.recordingSavedCloseButton.clicked.connect(self.recordingSavedBar.hide)
        self._recording_saved_timer = QTimer(self)
        self._recording_saved_timer.setSingleShot(True)
        self._recording_saved_timer.setInterval(RECORDING_SAVED_BAR_MS)
        self._recording_saved_timer.timeout.connect(self.recordingSavedBar.hide)
        # The icon sits closer to the top edge than the label does to the bottom, so nudge it down
        icon_size = QSize(16, 16 + UP_DOWN_ICON_TOP_PADDING)
        self.commanderUpButton.setIconSize(icon_size)
        self.commanderDownButton.setIconSize(icon_size)
        for button in (self.commanderYawLeftButton, self.commanderYawRightButton):
            button.setIconSize(icon_size)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)

        self._stream_size = DEFAULT_STREAM_SIZE
        self.videoFrame.setMinimumSize(VIDEO_MIN_WIDTH, VIDEO_MIN_HEIGHT)
        self.videoFrame.installEventFilter(self)
        # The size of the video follows what is around it, so it is worked out again when that changes size
        self.commanderBox.installEventFilter(self)
        self.streamToolbar.installEventFilter(self)
        # The status opens the details, which its arrow shows
        for widget in self._status_parts():
            widget.installEventFilter(self)
        self._video_size_timer = QTimer(self)
        self._video_size_timer.setSingleShot(True)
        self._video_size_timer.setInterval(0)
        self._video_size_timer.timeout.connect(self._update_video_size)
        self._setup_video_stream()
        self.set_stream_size(*DEFAULT_STREAM_SIZE)
        self._setup_camera_settings()

    def _setup_video_stream(self):
        # The picture is shown over the placeholder, and fitted like the surface it is a child of, see _place_video
        self._video = VideoWidget(self.videoSurface)
        self._video.hide()
        self._video.set_banner(DISCONNECTED_BANNER)
        self._stream_controller = CameraStreamController(self)
        self._stream_controller.frameAvailable.connect(self._show_frame)
        self._stream_controller.stateChanged.connect(self._stream_state_changed)
        self._stream_controller.statsChanged.connect(self._stream_stats_changed)
        self._stream_controller.recordingFinished.connect(self._recording_finished)
        # The threads of the stream and the deck have to be stopped before Qt deletes what they signal, and a
        # recording has to be closed to make a file that can be played
        QApplication.instance().aboutToQuit.connect(self._shutdown)
        self._setup_hint_buttons()
        self._update_stream_button()

    def _apply_theme_icons(self):
        """Draw the icons that have the color of the text, in the color of the theme: black on a light one, light on
        a dark one"""
        enabled, disabled = theme_icon_colors(self)
        self._record_icon_idle = _tinted_icon('record-fill.svg', enabled, disabled)
        if not getattr(self, '_recording', False):
            self.recordButton.setIcon(self._record_icon_idle)
        for button, icon in ((self.commanderUpButton, 'chevron-double-up.svg'),
                             (self.commanderDownButton, 'chevron-double-down.svg'),
                             (self.commanderYawLeftButton, 'arrow-counterclockwise.svg'),
                             (self.commanderYawRightButton, 'arrow-clockwise.svg')):
            button.setIcon(_tinted_icon(icon, enabled, disabled, top_padding=UP_DOWN_ICON_TOP_PADDING))
        self.detailsArrowLabel.setPixmap(_tinted_pixmap('chevron-down.svg', enabled, DETAILS_ARROW_SIZE))
        # The bars of the signal are drawn in the color of the text too
        if getattr(self, '_theme_icons_ready', False):
            self._update_signal()

    def changeEvent(self, event):
        super().changeEvent(event)
        # When the theme changes while the client runs, the icons have to be drawn again
        if event.type() == QEvent.Type.PaletteChange and getattr(self, '_theme_icons_ready', False):
            self._apply_theme_icons()

    def _setup_hint_buttons(self):
        label = self.videoPlaceholderHintLabel
        label.setWordWrap(True)       # the message can be longer than the video area is wide
        label.setMinimumWidth(HINT_MIN_WIDTH)
        # A button to the Wifi dialog, which is the main window's. It is in the placeholder, so it is there whenever
        # there is no video and a Crazyflie is connected (see _update_camera_status)
        self.wifiSettingsButton = QPushButton(WIFI_DIALOG_NAME)
        self.wifiSettingsButton.setStyleSheet(STYLE_DARK_BUTTON)
        self.wifiSettingsButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.wifiSettingsButton.setVisible(self._isConnected)
        self.wifiSettingsButton.clicked.connect(self.wifiSettingsRequested.emit)
        # Room above the button, about a line of text, and without a message the room of the message too, so that
        # the button is as far from what is above it whatever the message is
        self._hint_spacer = QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.videoPlaceholderLayout.addItem(self._hint_spacer)
        self.videoPlaceholderLayout.addWidget(self.wifiSettingsButton, 0, Qt.AlignmentFlag.AlignHCenter)

    def _set_placeholder_hint(self, text):
        """Show a message in the video area"""
        label = self.videoPlaceholderHintLabel
        label.setText(text)
        label.setVisible(bool(text))
        spacer = getattr(self, '_hint_spacer', None)
        if spacer is not None:
            line = label.fontMetrics().height()
            # Without a message: also one line of text, and the gap the layout puts between it and the button
            height = line if text else 2 * line + self.videoPlaceholderLayout.spacing()
            spacer.changeSize(0, height, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            self.videoPlaceholderLayout.invalidate()

    def _shutdown(self):
        self._stream_controller.stop_recording()
        self._stream_controller.stop(quiet=True)
        self._deck_controller.stop()

    def _on_stream_clicked(self):
        if self._stream_controller.state() in ('waiting', 'streaming', 'stalled'):
            self._stream_controller.stop()
        else:
            self._start_stream()

    def _start_stream(self):
        self._stream_address = self._deck_address()
        self._stream_controller.start(self._stream_address)

    def _deck_address(self):
        """Where to get the video from: the address that the deck of the connected Crazyflie says it has on the
        network, so that it is the deck of this Crazyflie for certain and not another on the same network. None
        when it has none."""
        status = self._deck_wifi
        if status is not None and status.state == 'got_ip' and status.ip != '0.0.0.0':
            return status.ip
        return None

    def _show_frame(self):
        image = self._stream_controller.latest_frame()
        if image is None:
            return
        if (image.width(), image.height()) != self._stream_size:
            self.set_stream_size(image.width(), image.height())
        self._video.set_image(image)

    def _stream_stats_changed(self, fps, lost):
        # The frame rate is in the status, with how smooth the video is. What is lost, and why, is in the details.
        self._fps = fps
        if self._streaming:
            self._update_signal()

    def _stream_state_changed(self, state, message):
        logger.info('Video stream: %s %s', state, message)
        # What went wrong stays in the video area, which is updated now and then, until the video is tried again
        self._stream_error = message if state == 'error' else ''
        if state == 'waiting':
            # The button stops the attempt, which is all it can do until the video comes
            self.streamButton.setIcon(self._stop_icon)
            self.streamButton.setStyleSheet(STYLE_STOP_BUTTON)
            self.streamButton.setEnabled(True)
            self.streamButton.setToolTip('Cancel')
            self._set_placeholder_hint('Waiting for the video...')
        elif state == 'streaming':
            # Also when a video that stalled comes again
            self._stalled = False
            self._video.set_overlay('')
            self.set_camera_status(True, True, network=self._network, own_network=self._own_network)
            self.set_streaming(True)
            self._update_stream_button()
        elif state == 'stalled':
            self._stalled = True
            self._video.set_overlay(self._stalled_text(message))
            self._update_signal()
        else:
            self._stalled = False
            self._fps = 0.0
            self._video.set_overlay('')
            self.set_streaming(False)
            self._update_stream_button()
            if state == 'error':
                self._show_deck_wifi()
                if self._network_lost:
                    # Why no video came is known, and it is over when the deck is on the network again
                    self._stream_error = ''
                    self._update_camera_status()
                    return
                if not self._pc_on_network:
                    # The likely reason when no video came: this computer cannot reach the deck's network
                    first = STREAM_NO_VIDEO_MESSAGE if message == NO_ANSWER_MESSAGE else message
                    message = self._stream_error = warning_html('%s %s' % (first, self._network_advice()))
                self._set_placeholder_hint(message)

    def set_stream_size(self, width, height):
        """Show the video area for a stream of width x height pixels"""
        self._stream_size = (width, height)
        self._update_video_size()

    def _update_video_size(self):
        """Fit the video box to the room in the window. It keeps a fixed aspect ratio whatever the
        stream is and gets as large as the window allows. The box and the flight controls below it
        follow its width. The stream itself is fitted inside the box (see _place_video)."""
        box = self.videoStreamBox
        box_margins = box.contentsMargins()
        inner_margins = box.layout().contentsMargins()
        # What the box adds around the video: its frame, margins and the toolbar
        around_width = (box_margins.left() + box_margins.right() +
                        inner_margins.left() + inner_margins.right())
        around_height = (box_margins.top() + box_margins.bottom() +
                         inner_margins.top() + inner_margins.bottom() +
                         box.layout().spacing() + self.streamToolbar.sizeHint().height())

        margins = self.layout().contentsMargins()
        # The video, the room that takes what the video leaves over, and the settings are separated by two gaps
        available_width = (self.width() - margins.left() - margins.right() - 2 * self.layout().spacing() -
                           self.cameraSettingsBox.maximumWidth() - around_width)
        available_height = (self.height() - margins.top() - margins.bottom() - around_height -
                            self.leftColumn.spacing() - self.commanderBox.sizeHint().height())

        width = max(available_width, VIDEO_MIN_WIDTH)
        height = round(width / VIDEO_ASPECT)
        if height > available_height:
            height = max(available_height, VIDEO_MIN_HEIGHT)
            width = round(height * VIDEO_ASPECT)

        sizes = (width, height, width + around_width, height + around_height)
        if sizes != self._video_sizes:
            self._video_sizes = sizes
            self.videoFrame.setMaximumSize(width, height)
            box.setMaximumSize(width + around_width, height + around_height)
            self.commanderBox.setMaximumWidth(width + around_width)
        self._place_video()

    def _place_video(self):
        """Size the video inside its box, keeping the aspect ratio of the stream so nothing is
        cropped or stretched, and center it"""
        frame = self.videoFrame
        stream_width, stream_height = self._stream_size
        width = frame.width()
        height = round(width * stream_height / stream_width)
        if height > frame.height():
            height = frame.height()
            width = round(height * stream_width / stream_height)
        self.videoSurface.setGeometry((frame.width() - width) // 2, (frame.height() - height) // 2, width, height)
        self._video.setGeometry(0, 0, width, height)
        # The placeholder text is only a stand-in for the video, hide it when it does not fit or there is video
        box = self.videoPlaceholderBox
        box.setVisible(not self._streaming and height >= box.sizeHint().height() and width >= box.sizeHint().width())
        self._place_recording_saved_bar()

    def eventFilter(self, obj, event):
        if obj is self.videoFrame and event.type() == QEvent.Type.Resize:
            self._place_video()
        elif obj in (self.commanderBox, self.streamToolbar) and event.type() == QEvent.Type.LayoutRequest:
            self._video_size_timer.start()
        elif obj in self._status_parts() and \
                event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._show_link_popup()
            return True
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._toolbar_buttons_matched:
            # Measured when first shown, as the size hints only include the style sheet once polished
            self._toolbar_buttons_matched = True
            self._match_toolbar_button_sizes()

    def _match_toolbar_button_sizes(self):
        """Make the stream and record buttons at least as big as each other, enabled or disabled.
        Their natural sizes differ with the text, and with the style sheet that only applies when the
        stream button is enabled."""
        buttons = (self.streamButton, self.recordButton)
        width = height = 0
        for button in buttons:
            was_enabled = button.isEnabled()
            for enabled in (True, False):
                button.setEnabled(enabled)
                hint = button.sizeHint()
                width = max(width, hint.width())
                height = max(height, hint.height())
            button.setEnabled(was_enabled)
        for button in buttons:
            button.setMinimumSize(width, height)

    def set_streaming(self, streaming):
        """Show the streaming state. Recording is only possible while streaming"""
        if streaming != getattr(self, '_streaming', None):
            # Each stream is summed up on its own, and the counters of the deck are only read while it streams
            self._health.reset()
            controller = getattr(self, '_deck_controller', None)
            if controller is not None:
                controller.set_streaming(streaming)
        self._streaming = streaming
        self._update_signal()
        self._video.setVisible(streaming)
        panel = getattr(self, '_camera_panel', None)
        if panel is not None:
            panel.set_selection_available(streaming)
        if not streaming:
            self._video.cancel_selection()
        if not streaming:
            self._video.clear()
        self._place_video()
        if streaming:
            self.streamButton.setIcon(self._stop_icon)
            self.streamButton.setStyleSheet(STYLE_STOP_BUTTON)
        else:
            self.streamButton.setIcon(self._stream_icon)
            self.streamButton.setStyleSheet(STYLE_STREAM_BUTTON)
            if self._recording:
                self._stop_recording()
            self.set_recording(False)
        self.recordButton.setEnabled(streaming)

    def _on_record_clicked(self):
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        """Record the frames of the video stream to a file"""
        if not self._streaming:
            return
        try:
            path = next_recording_path(RECORDING_DIR)
            self._stream_controller.start_recording(path)
        except OSError as e:
            logger.warning('Could not start the recording: %s', e)
            self.set_recording_saved(None, 'Could not record to %s: %s.' % (RECORDING_DIR, e.strerror or e))
            return
        self.set_recording(True)

    def _stop_recording(self):
        result = self._stream_controller.stop_recording()
        self.set_recording(False)
        self._show_recording_result(result)

    def _recording_finished(self, result):
        """The recording ended by itself, for example because the video size changed"""
        self.set_recording(False)
        self._show_recording_result(result)

    def _show_recording_result(self, result):
        if result is None:
            return
        logger.info('Recording ended: %s', result)
        if result.path:
            note = 'The recording stopped. %s' % result.reason if result.reason else ''
            self.set_recording_saved(result.path, note)
        else:
            self.set_recording_saved(None, 'Nothing was recorded. %s' % result.reason)

    def set_recording(self, recording):
        """Show the recording state: a flashing red dot and an elapsed time"""
        if recording and not self._streaming:
            logger.warning('Cannot record when not streaming')
            return
        self._recording = recording
        if recording:
            self._recording_saved_timer.stop()
            self.recordingSavedBar.hide()
            self._recording_start = time.monotonic()
            self._recording_blink_on = True
            self._recording_tick()
            self._recording_timer.start()
        else:
            self._recording_timer.stop()
            self.recordButton.setIcon(self._record_icon_idle)
            self.recordButton.setText('Record')

    def set_recording_saved(self, path, note=''):
        """Show that a recording has been saved to path, with a note if there is something to tell about it. Without a
        path there is only the note."""
        self._recording_path = path
        if path is None:
            text = html.escape(note)
        else:
            name = html.escape(os.path.basename(path))
            text = '%s Saved <b>%s</b>.' % (html.escape(note), name) if note else 'Recording <b>%s</b> saved!' % name
        self.openFolderButton.setVisible(path is not None)
        self.recordingSavedLabel.setText(text)
        self.recordingSavedBar.show()
        self.recordingSavedBar.raise_()
        self._place_recording_saved_bar()
        self._recording_saved_timer.start()

    def _place_recording_saved_bar(self):
        """The bar floats over the video, just below the Record button"""
        bar = self.recordingSavedBar
        if not bar.isVisible():
            return
        box = self.videoStreamBox
        bar.adjustSize()
        x = self.recordButton.mapTo(box, QPoint(0, 0)).x()
        y = self.streamToolbar.mapTo(box, QPoint(0, self.streamToolbar.height())).y() + 4
        # Keep it inside the box also when the window is narrow
        x = max(0, min(x, box.width() - bar.width() - 8))
        bar.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_video_size()

    def _open_recording_folder(self):
        if self._recording_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(self._recording_path))))

    def _recording_tick(self):
        elapsed = int(time.monotonic() - self._recording_start)
        hours, rest = divmod(elapsed, 3600)
        minutes, seconds = divmod(rest, 60)
        if hours:
            elapsed_text = '%d:%02d:%02d' % (hours, minutes, seconds)
        else:
            elapsed_text = '%02d:%02d' % (minutes, seconds)
        self.recordButton.setText('Recording  %s' % elapsed_text)

        self.recordButton.setIcon(self._record_icon_on if self._recording_blink_on else self._record_icon_dim)
        self._recording_blink_on = not self._recording_blink_on

    def set_wifi_mode(self, mode):
        """Show how the camera deck is connected (a WifiMode), which decides what the status asks for"""
        self._wifi_mode = mode
        self._update_camera_status()

    def set_camera_status(self, deck_connected, pc_on_network, network=None, own_network=None):
        """Update the status strip and the video placeholder checklist.

        network is the Wifi network the deck has joined (join mode), own_network the one the deck has
        created (create mode). Both can be set when the deck does both. pc_on_network is whether this computer seems
        to be on the deck's network, by its address: it only decides advice, as a router can connect two networks."""
        self._deck_connected = deck_connected
        self._pc_on_network = pc_on_network
        self._network = network
        self._own_network = own_network
        self._update_camera_status()

    def _update_settings_enabled(self):
        """The camera settings go to the deck over the Crazyflie, so they can only be changed when a deck answers"""
        locked = not self._deck_available
        if not locked:
            tip = ''
        elif not self._isConnected:
            tip = SETTINGS_NOT_CONNECTED_TIP
        else:
            tip = SETTINGS_NO_DECK_TIP
        # The sections stay open to look at, and the info icons readable: only the controls are locked
        self._camera_panel.set_locked(locked, tip)
        self.cameraSettingsBox.setToolTip(tip)

    def _update_stream_button(self):
        """The button starts the video when the deck is on a network, and stops it while it goes on. At other times it
        is disabled, with the reason as its tooltip."""
        controller = getattr(self, '_stream_controller', None)
        state = controller.state() if controller is not None else 'stopped'
        running = self._streaming or state in ('waiting', 'streaming', 'stalled')
        if running:
            self.streamButton.setEnabled(True)
            self.streamButton.setToolTip('Stop the video')
            return
        if not self._deck_connected and not self._isConnected:
            reason = STREAM_NOT_CONNECTED_TIP
        elif self._network_lost:
            reason = self._network_lost_text()
        elif not self._deck_connected:
            reason = 'The camera deck is not on a Wifi network. Set it up in "Wifi Camera Settings".'
        else:
            # Also when this computer does not seem to be on the deck's network: only trying tells for certain
            reason = ''
        self.streamButton.setEnabled(not reason)
        self.streamButton.setToolTip(reason or 'Start the video')

    def _check_computer_network(self):
        """The computer can join or leave a network at any time, which the deck does not tell"""
        if self._deck_wifi is not None and self._deck_wifi.state == 'got_ip':
            self._show_deck_wifi()

    def _deck_wifi_changed(self, status):
        """The deck told what its Wifi is doing, or None when it could not be read"""
        # The deck says that the network is lost until it has failed to join it again, and then why that failed. For the
        # user it is the same loss until the deck is on the network again, or is told to do something else.
        lost = status is not None and status.state == 'failed' and (status.lost or self._network_lost)
        if not lost:
            self._lost_wifi = None
        elif not self._network_lost:
            self._lost_wifi = self._deck_wifi
        self._network_lost = lost
        self._deck_wifi = status
        self._show_deck_wifi()
        if self._stalled:
            self._video.set_overlay(self._stalled_text(STALLED_MESSAGE))
            # The stream goes on by itself when the deck is back, unless the network gave it another address
            if self._deck_address() not in (None, self._stream_address):
                self._start_stream()
        self.deckWifiChanged.emit(status)

    def _show_deck_wifi(self):
        """Show the Wifi of the deck in the status. The computer is on the network when it has an address in it.
        Without a word from the deck, only a stream that arrives tells that the deck is reached."""
        status = self._deck_wifi
        if status is None:
            self.set_camera_status(self._streaming, self._streaming, network=self._network)
            return
        on_network = status.state == 'got_ip'
        pc_on_network = on_network and (self._streaming or _computer_is_on_network_of(status.ip))
        # The deck says whether it joined a network or made its own, and the status asks for what fits
        own = status.mode == 'access_point'
        self._wifi_mode = WifiMode.CREATE if own else WifiMode.JOIN
        name = status.ssid or None
        self.set_camera_status(on_network, pc_on_network, network=None if own else name,
                               own_network=name if own else None)

    def _camera_status(self):
        """What the connection part of the status says (a ConnectionStatus): the step that is not taken yet, what to do,
        or when all is ready the network"""
        mode = self._wifi_mode
        status = self._deck_wifi
        if not self._deck_connected and status is not None:
            name = ' "%s"' % status.ssid if status.ssid else ''
            if status.state in ('connecting', 'connected'):
                return ConnectionStatus('info', 'Camera deck is joining%s...' % (name or ' a network'))
            if self._network_lost:
                return ConnectionStatus('warn', 'Camera deck lost%s, reconnecting...' % (name or ' the network'),
                                        self._network_lost_advice())
            if status.state == 'failed':
                return ConnectionStatus('warn', 'Camera deck could not join%s' % (name or ' the network'),
                                        JOIN_FAILED_ADVICE)
            return ConnectionStatus('info', 'Camera deck is not on Wifi')
        if not self._deck_connected and not self._isConnected:
            return ConnectionStatus('info', 'Connect a Crazyflie')
        if not self._deck_connected:
            return ConnectionStatus('info', 'Camera deck not connected')

        own = mode == WifiMode.CREATE
        name = self._own_network if own else self._network
        if own:
            _, clients = self._deck_channel_and_clients()
            text = name or 'Camera deck network'
            return ConnectionStatus('ok', text if clients is None else '%s \u00b7 %s' % (text, devices_text(clients)))
        return ConnectionStatus('ok', name or 'Connected')

    def _update_camera_status(self):
        deck_connected = self._deck_connected
        mode = self._wifi_mode

        if not deck_connected:
            self._signal_dbm = None
        self._update_signal()

        self.wifiDeckLabel.setText(WIFI_CHECKLIST_TEXTS[mode])
        self.wifiDeckIconLabel.setPixmap(self._status_icons[deck_connected])

        ready = deck_connected
        # Without a Crazyflie there is nothing to check yet: one message says what to do first
        no_crazyflie = not ready and not self._isConnected
        for widget in (self.wifiDeckIconLabel, self.wifiDeckLabel):
            widget.setVisible(not no_crazyflie)
        self.videoPlaceholderIconLabel.setPixmap(self._camera_pixmaps[ready])
        if no_crazyflie:
            title = NOT_CONNECTED_TITLE
        else:
            title = 'Camera Ready:' if ready else 'Camera Not Ready:'
        self.videoPlaceholderTitleLabel.setText(title)
        # One message on its own is centered under the icon, the rows of the checklist are lined up on the left
        alignment = Qt.AlignmentFlag.AlignHCenter if no_crazyflie else Qt.AlignmentFlag.AlignLeft
        self.videoPlaceholderTitleLabel.setAlignment(alignment)
        self.videoPlaceholderHintLabel.setAlignment(alignment)
        # Without a connection to the deck, tell how to set up the Wifi, which is done over USB
        if ready:
            hint = self._stream_error or 'Press "Stream" to start video feed.'
            if not self._stream_error and not self._pc_on_network:
                # The advice with the warning triangle, apart from what to do
                hint = '%s<p>%s</p>' % (warning_html(self._network_advice()), hint)
        elif no_crazyflie:
            hint = NOT_CONNECTED_HINT
        elif self._network_lost:
            hint = '%s %s' % (self._network_lost_text(), self._network_lost_advice())
        else:
            hint = WIFI_SETUP_HINT
        self._set_placeholder_hint(hint)
        # The Wifi of the deck is set up over the Crazyflie, so the button is only there when one is connected
        button = getattr(self, 'wifiSettingsButton', None)   # the status is shown once before the button is made
        if button is not None:
            button.setVisible(self._isConnected)
        self._update_stream_button()

    def _update_signal(self):
        """The status at the right of the toolbar, in three parts that each tell one thing: the connection (with the
        bars of the signal of the network the deck joined), how the video does while it streams, and a radio conflict
        when there is one. The details open from any of them."""
        if not hasattr(self, '_connection_icons'):
            return      # the status is updated once before it is made
        connection = self._camera_status()
        self.connectionIconLabel.setPixmap(self._connection_icons[connection.kind])
        self.connectionStatusLabel.setText(connection.text)

        # The bars are the signal of the network the deck joined, which it has not with only its own network
        dbm = self._signal_dbm if connection.kind == 'ok' and self._wifi_mode != WifiMode.CREATE else None
        bars = signal_bars(dbm)
        self.signalBarsLabel.setVisible(bars is not None)
        if bars is not None:
            weak = signal_quality(dbm) == 'bad'
            self.signalBarsLabel.setPixmap(bars_pixmap(bars, COLOR_MEDIUM if weak else theme_icon_colors(self)[0]))
            self.signalBarsLabel.setToolTip('Wifi signal: %s (%d dBm). Click for details.' % (signal_word(dbm), dbm))

        # A network that is lost says enough about the video, and there is no room for both
        self.videoStatusBox.setVisible(self._streaming and not self._network_lost)
        if self._streaming:
            video = video_status(self._stalled, self._health.summary(RECENT_SECONDS), self._fps)
            self.videoStatusDotLabel.setPixmap(dot_pixmap(LEVEL_COLORS[video.level]))
            self.videoStatusLabel.setText(video.text)
            self.videoStatusLabel.setStyleSheet('color: %s' % COLOR_BAD if video.level == 'bad' else '')

        overlap = self._radio_overlap()
        self.radioConflictChip.setVisible(overlap is not None)
        if overlap is not None:
            tip = '%s %s %s Click for details.' % (overlap[0], RADIO_CONFLICT_RISK, overlap[1])
            for widget in (self.radioConflictChip, self.radioConflictIconLabel, self.radioConflictLabel):
                widget.setToolTip(tip)

        # The arrow is there when there is more to tell than the status says
        more = connection.kind != 'info' or self._streaming or overlap is not None
        self.detailsArrowLabel.setVisible(more)
        for widget in self._status_parts():
            widget.setCursor(Qt.CursorShape.PointingHandCursor if more else Qt.CursorShape.ArrowCursor)
        if self._link_popup is not None and self._link_popup.isVisible():
            self._link_popup.set_settings_available(self._isConnected)
            self._link_popup.set_html(self._details())

    def _status_parts(self):
        """The parts of the status that open the details on a click"""
        return (self.connectionIconLabel, self.connectionStatusLabel, self.signalBarsLabel, self.videoStatusBox,
                self.videoStatusDotLabel, self.videoStatusLabel, self.radioConflictChip, self.radioConflictIconLabel,
                self.radioConflictLabel, self.detailsArrowLabel)

    def _deck_channel_and_clients(self):
        """The Wifi channel the deck is on, and the devices that joined its own network, None when not known"""
        status = self._deck_wifi
        if status is None or status.state != 'got_ip':
            return None, None
        return getattr(status, 'channel', None), getattr(status, 'clients', None)

    def _radio_settings_read(self, channel, speed):
        """The radio settings stored in the Crazyflie were read, over USB"""
        if self._isConnected and self._radio is None:
            self._radio = (channel, speed)
            self._update_signal()

    def _radio_overlap(self):
        """(headline, advice) when the Wifi channel of the deck may disturb the radio link to the Crazyflie, None when
        it does not or that is not known. A network that is lost still counts, as the radio can be why."""
        status = self._lost_wifi if self._network_lost else self._deck_wifi
        if self._radio is None or status is None or status.state != 'got_ip' or status.channel is None:
            return None
        return channels.overlap_text(status.channel, *self._radio, status.channel_width, status.center_freq)

    def _details(self):
        own_network = self._wifi_mode == WifiMode.CREATE
        channel, clients = self._deck_channel_and_clients()
        return details_html(self._camera_status(), self._streaming, self._stalled,
                            self._health.summary() if self._streaming else None,
                            network=self._own_network if own_network else self._network,
                            dbm=None if own_network else self._signal_dbm, own_network=own_network,
                            channel=channels.channel_text(channel, self._deck_wifi.channel_width) if channel else None,
                            clients=clients, address=self._deck_address(), radio_overlap=self._radio_overlap(),
                            recent=self._health.summary(RECENT_SECONDS) if self._streaming else None,
                            pc_on_network=self._pc_on_network)

    def _network_advice(self):
        """What to check when this computer does not seem to be on the deck's network"""
        own = self._wifi_mode == WifiMode.CREATE
        return network_advice(self._own_network if own else self._network, own)

    def _show_link_popup(self):
        if self.detailsArrowLabel.isHidden():
            return      # nothing more to tell
        if self._link_popup is None:
            self._link_popup = LinkHealthPopup(self, WIFI_DIALOG_NAME)
            self._link_popup.settingsRequested.connect(self.wifiSettingsRequested.emit)
        # As the button in the video area: the Wifi is set up over the Crazyflie
        self._link_popup.set_settings_available(self._isConnected)
        self._link_popup.set_html(self._details())
        self._link_popup.show_at(self.detailsArrowLabel)

    def _link_read(self, counters, rssi):
        """The deck was read: its stream counters (None when not streaming or not counted) and the signal"""
        self._signal_dbm = rssi
        if self._streaming:
            stats = self._stream_controller.stats()
            if stats is not None:
                self._health.add(time.monotonic(), counters, stats)
        self._update_signal()

    def _network_lost_text(self):
        name = self._deck_wifi.ssid if self._deck_wifi is not None else ''
        return NETWORK_LOST_TEXT % (' "%s"' % name if name else '')

    def _network_lost_advice(self):
        """What to do about a lost network. Once the deck says why it cannot join it again, such as a password that is
        not accepted, the dialog tells that."""
        if self._deck_wifi is not None and not self._deck_wifi.lost:
            return '%s %s' % (NETWORK_LOST_ADVICE, JOIN_FAILED_ADVICE)
        return NETWORK_LOST_ADVICE

    def _stalled_text(self, message):
        """The message for a video that stopped coming, with why when that is known"""
        if self._network_lost:
            return self._network_lost_text()
        summary = self._health.summary()
        if summary is not None and summary.cause is not None:
            return '%s. %s' % (message or STALLED_MESSAGE, CAUSES[summary.cause][1])
        return message or STALLED_MESSAGE

    def _setup_camera_settings(self):
        self._camera_panel = panel = CameraSettingsPanel()
        panel.settingChanged.connect(self._apply_camera_setting)
        # The crop window can be chosen by drawing a box on the video
        panel.selectAreaToggled.connect(self._on_select_area_toggled)
        panel.saveRequested.connect(self._save_settings_to_crazyflie)
        panel.importRequested.connect(self._import_camera_settings)
        panel.exportRequested.connect(self._export_camera_settings)
        panel.resetRequested.connect(self._reset_camera_settings)
        self._store_status = None
        self._video.selectionMade.connect(self._area_selected)
        self._video.selectionCancelled.connect(lambda: panel.set_selecting(False))
        self.cameraSettingsLayout.addWidget(panel)
        self._update_settings_enabled()

        # The settings are sent to the camera deck and read from it by a thread of the controller
        self._deck_controller = CameraDeckController(self)
        self._deck_controller.settingsRead.connect(self._camera_settings_read)
        self._deck_controller.settingApplied.connect(self._camera_setting_applied)
        self._deck_controller.settingFailed.connect(self._camera_setting_failed)
        self._deck_controller.availabilityChanged.connect(self._camera_deck_availability_changed)
        self._deck_controller.wifiStatusChanged.connect(self._deck_wifi_changed)
        self._deck_controller.storeStatusChanged.connect(self._store_status_changed)
        self._deck_controller.storeActionFinished.connect(self._store_action_finished)
        self._deck_controller.linkRead.connect(self._link_read)
        self._network_timer = QTimer(self)
        self._network_timer.setInterval(NETWORK_CHECK_MS)
        self._network_timer.timeout.connect(self._check_computer_network)
        self._network_timer.start()

    def _on_select_area_toggled(self, selecting):
        if not selecting:
            self._video.cancel_selection()
        elif self._streaming:
            self._video.start_selection(self._camera_panel.snap_selection)
        else:
            self._camera_panel.set_selecting(False)

    def _area_selected(self, rect, size):
        """A box was drawn on the video: it is the crop window to ask for"""
        self._camera_panel.set_selecting(False)
        self._camera_panel.apply_selection((rect.x(), rect.y(), rect.width(), rect.height()),
                                           (size.width(), size.height()))

    def _apply_camera_setting(self, name, value):
        logger.info('Camera setting [%s] changed to [%s]', name, value)
        # The size of the video follows the framing the deck took (_camera_setting_applied) and the frames that come
        # (_show_frame), so a framing the deck refuses does not change it
        self._deck_controller.request(name, value)

    def _camera_settings_read(self, values, unavailable):
        """The camera deck was found: show what it has, and grey out what it does not have"""
        self._camera_panel.set_unavailable(unavailable)
        self._camera_panel.set_values(values)
        if 'framing' in values:
            self.set_stream_size(*output_size(values['framing']))

    def _camera_setting_applied(self, name, value):
        """The deck made a change, show the value it has, which can be a little different from the one asked for"""
        self._camera_panel.set_values({name: value})
        if name == 'framing':
            self.set_stream_size(*output_size(value))

    def _camera_setting_failed(self, name, message, current):
        """The deck did not make a change: say why, and put the control back to what the deck has"""
        self._camera_panel.show_message(message)
        if current is not None:
            self._camera_setting_applied(name, current)

    # ---- saved settings: import, export, store in the Crazyflie and go back to the defaults

    def _store_status_changed(self, status, problem):
        self._store_status = status
        self._camera_panel.set_store_status(status, problem)

    def _store_action_finished(self, action, ok, message):
        self._camera_panel.set_store_busy(False)
        self._camera_panel.show_message(message if ok else 'Not done: ' + message)

    def _store_action_started(self):
        self._camera_panel.set_store_busy(True)
        self._camera_panel.show_message('Working...')

    def _ask(self, title, text, option=None, yes='Yes'):
        """A question to confirm, with an option to tick. Returns None for no, else whether the option was ticked."""
        box = QMessageBox(QMessageBox.Icon.Question, title, text, QMessageBox.StandardButton.Cancel, self)
        box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        checkbox = None
        if option:
            checkbox = QCheckBox(option)
            box.setCheckBox(checkbox)
        box.exec()
        if box.clickedButton() is None or box.buttonRole(box.clickedButton()) != QMessageBox.ButtonRole.AcceptRole:
            return None
        return bool(checkbox and checkbox.isChecked())

    def _export_camera_settings(self):
        names = QFileDialog.getSaveFileName(self, 'Export camera settings', self._helper.current_folder,
                                            SETTINGS_FILE_FILTER)
        if not names[0]:
            return
        self._helper.current_folder = os.path.dirname(names[0])
        path = names[0] if os.path.splitext(names[0])[1] else names[0] + '.yaml'
        self._store_action_started()
        self._deck_controller.export_settings(path)

    def _import_camera_settings(self):
        names = QFileDialog.getOpenFileName(self, 'Import camera settings', self._helper.current_folder,
                                            SETTINGS_FILE_FILTER)
        if not names[0]:
            return
        self._helper.current_folder = os.path.dirname(names[0])
        keep = self._ask('Import camera settings',
                         'Set the settings of %s on the camera deck now? The ones that are in the file replace the '
                         'ones it has.' % os.path.basename(names[0]),
                         'Also store them in the Crazyflie, to set them each time the deck comes up', 'Import')
        if keep is None:
            return
        self._store_action_started()
        self._deck_controller.import_settings(names[0], keep)

    def _save_settings_to_crazyflie(self):
        if self._ask('Store in Crazyflie',
                     'Store the settings the camera deck has now in the Crazyflie? It sets them each time the deck '
                     'comes up, and what this client stored before is replaced.', yes='Store') is None:
            return
        self._store_action_started()
        self._deck_controller.save_settings()

    def _reset_camera_settings(self):
        others = self._store_status.foreign if self._store_status is not None else []
        option = None
        if others:
            option = 'Also delete the other scripts stored for the deck (%s)' % ', '.join(i.name for i in others)
        remove_others = self._ask('Reset to default',
                                  'Delete what is stored in the Crazyflie for the camera deck, and set the defaults '
                                  'on the deck now? The settings you have now are lost.', option, 'Reset')
        if remove_others is None:
            return
        self._store_action_started()
        self._deck_controller.reset_settings(remove_others)

    def _camera_deck_availability_changed(self, available):
        logger.info('Camera deck %s', 'found' if available else 'not available')
        self._deck_available = available
        self._update_settings_enabled()
        if not available:
            self._camera_panel.set_unavailable(())
            self._store_status_changed(None, '')
            self._deck_wifi_changed(None)

    def _flight_command(self, action):
        current_z = self._helper.pose_logger.position[2]
        move_dist = 0.5
        move_vel = 0.5
        yaw_step = math.radians(45)
        yaw_duration = 1.0

        if action == CommanderAction.TAKE_OFF:
            self._helper.cf.param.set_value('commander.enHighLevel', '1')
            z_target = current_z + move_dist
            self._helper.cf.high_level_commander.takeoff(z_target, move_dist / move_vel)
        elif action == CommanderAction.LAND:
            self._helper.cf.high_level_commander.land(0, current_z / move_vel)
        elif action == CommanderAction.LEFT:
            self._helper.cf.high_level_commander.go_to(0, move_dist, 0, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.RIGHT:
            self._helper.cf.high_level_commander.go_to(0, -move_dist, 0, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.FORWARD:
            self._helper.cf.high_level_commander.go_to(move_dist, 0, 0, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.BACK:
            self._helper.cf.high_level_commander.go_to(-move_dist, 0, 0, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.UP:
            self._helper.cf.high_level_commander.go_to(0, 0, move_dist, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.DOWN:
            self._helper.cf.high_level_commander.go_to(0, 0, -move_dist, 0, move_dist / move_vel, relative=True)
        elif action == CommanderAction.YAW_LEFT:
            self._helper.cf.high_level_commander.go_to(0, 0, 0, yaw_step, yaw_duration, relative=True)
        elif action == CommanderAction.YAW_RIGHT:
            self._helper.cf.high_level_commander.go_to(0, 0, 0, -yaw_step, yaw_duration, relative=True)

    def _logging_error(self, log_conf, msg):
        QMessageBox.about(self, "Log error",
                          "Error when starting log config [%s]: %s" % (
                              log_conf.name, msg))

    def _log_data_received(self, timestamp, data, logconf):
        if self.isVisible() and self._isConnected:
            if data[self.LOG_NAME_CAN_FLY] != self._can_fly_deprecated:
                self._can_fly_deprecated = data[self.LOG_NAME_CAN_FLY]
                self._update_flight_commander(True)

            if self.LOG_NAME_SUPERVISOR_INFO in data:
                self._supervisor_info_bitfield = data[self.LOG_NAME_SUPERVISOR_INFO]

            self._update_supervisor_and_arming(True)

    def _supervisor_state(self):
        """What the supervisor reports when it needs the user's attention, as text, and if it is a problem.
        Empty when all is normal, as the arm button already shows if the Crazyflie is armed or can be."""
        if self._is_locked():
            return 'Locked, please reboot', True
        if self._is_crashed():
            return ('Crashed, flip over to recover' if self._is_tumbled() else 'Crashed, click Recover'), True
        if self._is_flying():
            return 'Flying', False
        if self._is_tumbled():
            return 'Tumbled', True
        return '', False

    def _update_supervisor_state_label(self, connected):
        text, is_problem = self._supervisor_state() if connected else ('', False)
        font = self.supervisorStateLabel.font()
        font.setBold(True)
        self.supervisorStateLabel.setFont(font)
        self.supervisorStateLabel.setText(text)
        self.supervisorStateLabel.setStyleSheet('color: %s' % COLOR_RED if is_problem else '')
        # The room is kept when hidden, so the flight controls do not move when the state changes
        shown = bool(text) and self._supervisor_info_supported
        self.supervisorTitleLabel.setVisible(shown)
        self.supervisorStateLabel.setVisible(shown)

    def _update_supervisor_and_arming(self, connected):
        self._update_supervisor_state_label(connected)
        if not connected:
            self.armButton.setStyleSheet("")
            self.armButton.setText("Arm")
            self.armButton.setEnabled(False)
            return

        if self._is_locked():
            self.armButton.setText("")
            self.armButton.setEnabled(False)
            self.armButton.setStyleSheet("")
            return

        if self._is_crashed():
            self.armButton.setText("Recover")
            if self._is_tumbled():
                self.armButton.setEnabled(False)
                self.armButton.setStyleSheet("")
            else:
                self.armButton.setEnabled(True)
                self.armButton.setStyleSheet("background-color: %s" % COLOR_RED)
            return

        if self._is_flying():
            self.armButton.setEnabled(True)
            self.armButton.setText("Emergency stop")
            self.armButton.setStyleSheet("background-color: %s" % COLOR_RED)
            return

        if self._is_armed():
            self.armButton.setStyleSheet("background-color: %s" % COLOR_RED)
            if self._auto_arming():
                self.armButton.setEnabled(False)
                self.armButton.setText("Auto armed")
            else:
                self.armButton.setEnabled(True)
                self.armButton.setText("Disarm")
        else:
            self.armButton.setText("Arm")
            if self._can_arm():
                self.armButton.setEnabled(True)
                self.armButton.setStyleSheet("background-color: lightgreen")
            else:
                self.armButton.setStyleSheet("")
                self.armButton.setEnabled(False)

    def _set_commander_enabled(self, enabled):
        """Enable the flight commands. The arm button is left out, as it has to keep working when
        the Crazyflie cannot fly: to recover from a crash and to disarm. The supervisor decides
        when it is available."""
        for button in self.commanderBox.findChildren(QAbstractButton):
            if button is not self.armButton:
                button.setEnabled(enabled)

    def _update_flight_commander(self, connected):
        self.commanderBox.setToolTip(str())
        if not connected:
            self._set_commander_enabled(False)
            self.commanderBox.setToolTip(FLIGHT_NOT_CONNECTED_TIP)
            return

        if self._can_fly_deprecated == 0:
            self._set_commander_enabled(False)
            self.commanderBox.setToolTip('The Crazyflie reports that flight is not possible')
            return

        # We cannot know if we have a positioning deck until we get params
        if not self._helper.cf.param.is_updated:
            self._set_commander_enabled(False)
            return

        #                  flowV1    flowV2     LightHouse       LPS
        position_decks = ['bcFlow', 'bcFlow2', 'bcLighthouse4', 'bcLoco', 'bcDWM1000']
        for deck in position_decks:
            if int(self._helper.cf.param.values['deck'][deck]) == 1:
                self._set_commander_enabled(True)
                break
        else:
            self.commanderBox.setToolTip('You need a positioning deck to use Command Based Flight')
            self._set_commander_enabled(False)
            return

        # To prevent conflicting commands from the controller and the flight panel
        if JoystickReader().available_devices():
            self.commanderBox.setToolTip(
                'Cannot use both a controller and Command Based Flight'
            )
            self._set_commander_enabled(False)
            return

    def connected(self, linkURI):
        self._isConnected = True
        self._radio = channels.radio_of_uri(linkURI)
        if self._radio is None and isinstance(linkURI, str) and linkURI.startswith('usb://'):
            self._radio_reader.read()
        self._video.set_banner('')
        self._update_camera_status()
        self._update_settings_enabled()
        lg = LogConfig("WifiCamera", Config().get("ui_update_period"))
        lg.add_variable(self.LOG_NAME_CAN_FLY)

        # Add supervisor info if it exists to keep backwards compatibility
        if self._helper.cf.log.toc.get_element_by_complete_name(self.LOG_NAME_SUPERVISOR_INFO):
            lg.add_variable(self.LOG_NAME_SUPERVISOR_INFO)

        # Full supervisor info is available from protocol version 7, hide it for earlier versions
        # No room is kept for it when hidden, see __init__
        self._supervisor_info_supported = self._helper.cf.platform.get_protocol_version() >= 7
        self._update_supervisor_state_label(True)

        try:
            self._helper.cf.log.add_config(lg)
            lg.data_received_cb.add_callback(self._log_data_signal.emit)
            lg.error_cb.add_callback(self._log_error_signal.emit)
            lg.start()
        except KeyError as e:
            logger.warning(str(e))
        except AttributeError as e:
            logger.warning(str(e))

        # Look for a camera deck, from the thread of the controller as the calls block
        self._deck_controller.connect_crazyflie(self._helper.cf)

    def _connection_lost(self, linkURI, message):
        """The link to the Crazyflie broke, for example it was powered off. The deck is powered through the Crazyflie,
        so the video is gone too: show the video area again, instead of the last frame. When the client disconnects
        on purpose the deck can still be powered, so the video goes on then."""
        logger.info('Connection lost to %s: %s', linkURI, message)
        self._stream_controller.stop()
        if self._streaming:
            self.set_streaming(False)

    def disconnected(self, linkURI):
        self._isConnected = False
        self._radio = None
        self._radio_reader.cancel()
        self._video.set_banner(DISCONNECTED_BANNER)
        self._deck_controller.disconnected()
        self._update_camera_status()
        self._update_settings_enabled()

        self._update_flight_commander(False)

        self._supervisor_info_bitfield = 0
        self._update_supervisor_and_arming(False)

    def _can_arm(self):
        return bool(self._supervisor_info_bitfield & 0x0001)

    def _is_armed(self):
        return bool(self._supervisor_info_bitfield & 0x0002)

    def _auto_arming(self):
        return bool(self._supervisor_info_bitfield & 0x0004)

    def _can_fly(self):
        return bool(self._supervisor_info_bitfield & 0x0008)

    def _is_flying(self):
        return bool(self._supervisor_info_bitfield & 0x0010)

    def _is_tumbled(self):
        return bool(self._supervisor_info_bitfield & 0x0020)

    def _is_locked(self):
        return bool(self._supervisor_info_bitfield & 0x0040)

    def _is_crashed(self):
        return bool(self._supervisor_info_bitfield & 0x0080)

    def updateArm(self):
        if self._is_flying():
            self._helper.cf.supervisor.send_emergency_stop()
        elif self._is_crashed():
            self._helper.cf.supervisor.send_crash_recovery_request()
        elif self._is_armed():
            self._helper.cf.supervisor.send_arming_request(False)
        elif self._can_arm():
            self.armButton.setStyleSheet("background-color: orange")
            self._helper.cf.supervisor.send_arming_request(True)

    def _all_params_updated(self):
        self._update_flight_commander(True)
        self._update_supervisor_and_arming(True)
