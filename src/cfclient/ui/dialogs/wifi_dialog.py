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

import ipaddress
import logging
import os
import threading
from enum import Enum

from PyQt6 import QtWidgets, uic
from PyQt6.QtCore import QEvent, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (QApplication, QPushButton, QSizePolicy, QStyle, QStyleOptionButton,
                             QStylePainter)

import cfclient
from cflib.crazyflie.mem import MemoryElement
from cfclient.ui.widgets.segmented_control import Segment, SegmentedControl
from cfclient.utils import radio_wifi_channels as channels
from cfclient.utils.camera_deck import CameraDeckError
from cfclient.utils.camera_wifi import CameraWifi, security_name
from cfclient.utils.wifi_mode import AddressMode, WifiMode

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
CONNECTING_HINT = 'Connecting to "%s"... this can take up to half a minute.'
# The address is what this computer can reach the deck on
JOINED_HINT = ('The camera deck joined "%s" and has the address %s. You can now connect to the Crazyflie over '
               'radio again.')
LEFT_HINT = 'The camera deck left the network.'
JOIN_FAILED_HINT = 'Could not connect: %s'
NOT_AVAILABLE_HINT = 'The camera deck cannot create a network yet, this needs a newer firmware.'
SETUP_DONE_HINT = 'The Wifi settings are saved. You can now connect to the Crazyflie over radio again.'
# The computer has to join the deck's own network too, which only it can do
SETUP_CREATED_HINT = ('The network "%s" is created. Connect this computer to it in the Wifi settings of your '
                      'operating system, and connect to the Crazyflie over radio again.')
SETUP_FAILED_HINT = 'The Wifi settings could not be set up: %s'

# The Wifi modes of the camera deck, in the order they are shown. Infrastructure is joining a network that is there
# (the deck is a station), access point is the deck making its own network. The second description line is shown in
# bold, as the thing the user has to take care of. The credentials in the Wifi settings are the ones of the network
# that is joined, or of the one that is made.
MODES = [WifiMode.JOIN, WifiMode.CREATE]
MODE_NAMES = ['Infrastructure', 'Access point']
# Shown on the segments, which are rich text
MODE_LABELS = ['Infrastructure<br>(Recommended)', 'Access point']
MODE_DESCRIPTIONS = [
    ('The Wifi Camera deck joins an existing Wifi network, such as a router.',
     'This computer must be on the same network.'),
    ('The Wifi Camera deck creates its own Wifi network, useful where there is no router.',
     'This computer must join the deck\'s network, and loses its other Wifi connection.'),
]

# How the deck gets its address, in the order they are shown: the ones of infrastructure first and the one of the
# access point last, like the Wifi modes. A network that is made needs a server that gives out the
# addresses, which the deck is, and a network that is joined has one already, or the address is set by hand.
ADDRESS_MODES = [AddressMode.AUTO, AddressMode.MANUAL, AddressMode.SHARED]
ADDRESS_LABELS = ['Auto<br>(DHCP client)', 'Manual', 'Shared<br>(DHCP server)']
ADDRESS_DESCRIPTIONS = {
    AddressMode.SHARED: 'The camera deck gives an address to each device that joins its network (DHCP server).',
    AddressMode.AUTO: 'The camera deck gets its address from the network, normally from the router (DHCP client).',
    AddressMode.MANUAL: 'You set the address of the camera deck. It has to be free on the network and fit its '
                        'subnet.',
}
# Which address modes each Wifi mode can have, the first is the one it starts with
ADDRESS_MODES_OF = {
    WifiMode.JOIN: (AddressMode.AUTO, AddressMode.MANUAL),
    WifiMode.CREATE: (AddressMode.SHARED,),
}
ADDRESS_DISABLED_TIPS = {
    WifiMode.JOIN: 'Only for an access point, a network that is joined has its own server for addresses',
    WifiMode.CREATE: 'The camera deck is the server for addresses on its own network',
}
MANUAL_NOT_AVAILABLE_HINT = 'The camera deck cannot take an address from you yet, this needs a newer firmware.'


def manual_address_problem(address, netmask, gateway):
    """What is wrong with an address, netmask and gateway that were typed, None when they fit. Nothing is said for
    what has not been typed yet."""
    try:
        if address:
            ipaddress.IPv4Address(address)
    except ValueError:
        return 'The IPv4 address is not an address like 192.168.1.50.'
    try:
        if netmask:
            mask = ipaddress.IPv4Address(netmask)
            bits = int(mask)
            # A netmask is ones and then zeros
            if bits == 0 or (bits | (bits - 1)) != 0xFFFFFFFF:
                raise ValueError
    except ValueError:
        return 'The netmask is not a mask like 255.255.255.0.'
    try:
        if gateway:
            ipaddress.IPv4Address(gateway)
    except ValueError:
        return 'The gateway is not an address like 192.168.1.1.'
    if address and netmask and gateway:
        network = ipaddress.IPv4Network('%s/%s' % (address, netmask), strict=False)
        if ipaddress.IPv4Address(gateway) not in network:
            return 'The gateway is not on the same network as the IP address.'
        if ipaddress.IPv4Address(address) in (network.network_address, network.broadcast_address):
            return 'The IP address is the address of the whole network, pick another.'
    return None


# The Wifi channels to choose from for the deck's own network, from the region of the deck, see
# radio_wifi_channels.py. Channel 6 is the SDK's default.
CHANNELS = channels.WIFI_CHANNELS_ALLOWED
DEFAULT_CHANNEL = 6
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 63

SCAN_TEXT = 'Scan for Networks'
SCANNING_TEXT = 'Scanning...'
# How many of the networks of a scan are in view, the others are scrolled to, so that a long list does not make the
# dialog taller than the screen
SCAN_VISIBLE_ROWS = 6
NETWORK_BUTTON_PADDING = 12
# The shortest the name of a network is cut to before the rest is cut instead
NETWORK_NAME_MIN_WIDTH = 60

# The security types of a scan, from camera_deck.py. The camera deck takes open, WPA, WPA2 and WPA3 networks, normally
# detected from the network (S79 of the settings reference), and the others are not mentioned.
SECURITY_OPEN = 0
SECURITY_WEP = 1
SECURITY_ENTERPRISE = 5
SECURITY_NOTES = {SECURITY_OPEN: 'open', SECURITY_WEP: 'WEP', SECURITY_ENTERPRISE: 'enterprise'}
SECURITY_HINTS = {
    SECURITY_WEP: 'This network uses WEP, an old and weak kind of security. The camera deck may not be able to '
                  'join it.',
    SECURITY_ENTERPRISE: 'This network asks for a user name and a password (WPA-Enterprise). The camera deck may '
                         'not be able to join it.',
}


class _NetworkButton(QPushButton):
    """A network of a scan. The name is cut with ... when there is no room, so that a long name does not make the
    dialog wider, and the rest of the text stays. The whole text is in the tooltip."""

    def __init__(self, name, note):
        super().__init__('%s  (%s)' % (name, note) if note else name)
        self._name = name
        self._note = '  (%s)' % note if note else ''
        self.setToolTip(self.text())
        # The width is what the layout gives, not what the text wants
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        return QSize(0, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        metrics = self.fontMetrics()
        room = self.width() - 2 * NETWORK_BUTTON_PADDING
        name_room = room - metrics.horizontalAdvance(self._note)
        if name_room < NETWORK_NAME_MIN_WIDTH:
            option.text = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, room)
        else:
            option.text = metrics.elidedText(self._name, Qt.TextElideMode.ElideRight, name_room) + self._note
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)


def networks_from_scan(access_points):
    """One network per name from the access points of a scan, a list of (name, channel, signal, security). A network
    can have several access points: the strongest one is shown. Hidden networks, which have no name, are left out as
    there is nothing to pick them by."""
    best = {}
    for ap in sorted(access_points, key=lambda ap: ap.rssi, reverse=True):
        if ap.ssid and ap.ssid not in best:
            best[ap.ssid] = (ap.ssid, ap.channel, ap.rssi, ap.security)
    return list(best.values())


wifi_camera_dialog_class = uic.loadUiType(cfclient.module_path +
                                          "/ui/dialogs/wifi_dialog.ui")[0]


class WifiCameraDialog(QtWidgets.QWidget, wifi_camera_dialog_class):
    """Dialog for connecting to and controlling WiFi cameras"""

    _link_connected_signal = pyqtSignal(str)
    _link_disconnected_signal = pyqtSignal(str)
    _radio_settings_signal = pyqtSignal(int, int)
    _scan_finished_signal = pyqtSignal(object, str)
    _join_finished_signal = pyqtSignal(object, str)
    _leave_finished_signal = pyqtSignal(object, str)
    _status_read_signal = pyqtSignal(object, str)

    def __init__(self, helper, *args, wifi_factory=None):
        super(WifiCameraDialog, self).__init__(*args)
        self.setupUi(self)

        self._helper = helper
        # Gives the Wifi of the camera deck to scan and join with, the one of the Crazyflie if it is not told. These
        # calls block, so they are made from a thread.
        self._wifi_factory = wifi_factory or (lambda: CameraWifi.from_crazyflie(self._helper.cf))
        self._scanning = False
        self._joining = False
        self._link_kind = LinkKind.NONE
        # The radio channel and speed of the Crazyflie, None until they have been read
        self._radio_channel = None
        self._radio_speed = None
        # The Wifi channel of the network the deck is on, and of the network picked from the scan
        self._deck_wifi_channel = None
        self._scan_networks = []
        self._selected_network = (None, None, None)     # name, channel and security of the one picked from a scan
        # What was last sent to the deck, to say what to do next when it has worked
        self._last_setup = None

        self._banner_style = ''
        self._apply_banner_style()

        # Text uses the client's default font size, only the key labels are bold
        for label in (self.statusLabel,):
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        self.statusIconLabel.setFixedSize(STATUS_ICON_SIZE, STATUS_ICON_SIZE)

        self._mode_selector = SegmentedControl()
        self._mode_selector.set_segments([Segment(label) for label in MODE_LABELS])
        self.modeSelectorLayout.addWidget(self._mode_selector)
        self._mode_selector.currentIndexChanged.connect(self._on_mode_changed)
        self.modeSelectorLayout.addStretch()

        self._address_selector = SegmentedControl()
        self._address_selector.set_segments([Segment(label) for label in ADDRESS_LABELS], current=0)
        self.addressSelectorLayout.addWidget(self._address_selector)
        self._address_selector.currentIndexChanged.connect(self._on_address_changed)
        self.addressSelectorLayout.addStretch()
        for edit in (self.ipAddressEdit, self.netmaskEdit, self.gatewayEdit):
            edit.textChanged.connect(self._update_manual_hint)
            edit.textChanged.connect(self._update_connect_button)
        # What was picked for a network that is joined, to go back to when the mode is changed back
        self._joined_address_mode = AddressMode.AUTO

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
        self.passwordEdit.textChanged.connect(self._update_connect_button)
        self.disconnectButton.clicked.connect(self._on_disconnect_clicked)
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
        self._scan_finished_signal.connect(self._on_scan_finished)
        self._join_finished_signal.connect(self._on_join_finished)
        self._leave_finished_signal.connect(self._on_leave_finished)
        self._status_read_signal.connect(self._on_status_read)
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
        if kind == LinkKind.NONE:
            self._show_status(None)
        else:
            self._read_status()
        self.linkBanner.setVisible(not usb)
        if not usb:
            self.linkBannerLabel.setText(LINK_BANNER_TEXTS[kind])
            # Never leave a typed password behind when the settings can no longer be sent
            self._clear_passwords()
            self.statusHintLabel.setText('')
        # The status stays readable, the rest needs USB
        for widget in (self._mode_selector, self.joinPanel, self.createPanel, self.networkSettingsPanel,
                       self.actionPanel):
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

    def _wifi_mode(self):
        return MODES[self._mode_selector.current_index()]

    def _address_mode(self):
        return ADDRESS_MODES[self._address_selector.current_index()]

    def _on_mode_changed(self, mode):
        # TODO: apply the mode through the camera lib
        logger.info('Wifi mode [%s]', MODE_NAMES[mode])
        description, emphasis = MODE_DESCRIPTIONS[mode]
        self.modeDescriptionLabel.setText('<p>%s</p><p><b>%s</b></p>' % (description, emphasis))
        wifi_mode = MODES[mode]
        self.joinPanel.setVisible(wifi_mode == WifiMode.JOIN)
        self.createPanel.setVisible(wifi_mode == WifiMode.CREATE)
        self.connectButton.setVisible(wifi_mode == WifiMode.JOIN)
        self.createButton.setVisible(wifi_mode == WifiMode.CREATE)
        self._update_address_modes()

    def _update_address_modes(self):
        """The network settings that the Wifi mode can have: the others are off, and one that cannot be had is left"""
        wifi_mode = self._wifi_mode()
        allowed = ADDRESS_MODES_OF[wifi_mode]
        for index, address_mode in enumerate(ADDRESS_MODES):
            self._address_selector.set_segment_enabled(index, address_mode in allowed,
                                                       ADDRESS_DISABLED_TIPS[wifi_mode])
        if self._address_mode() not in allowed:
            wanted = self._joined_address_mode if self._joined_address_mode in allowed else allowed[0]
            self._address_selector.set_current_index(ADDRESS_MODES.index(wanted), emit=False)
        self._on_address_changed(self._address_selector.current_index())

    def _on_address_changed(self, index):
        address_mode = ADDRESS_MODES[index]
        # TODO: apply the network settings through the camera lib
        logger.info('Address mode [%s]', address_mode.name)
        if address_mode != AddressMode.SHARED:
            self._joined_address_mode = address_mode
        self.addressDescriptionLabel.setText(ADDRESS_DESCRIPTIONS[address_mode])
        self.manualPanel.setVisible(address_mode == AddressMode.MANUAL)
        self._update_manual_hint()
        self._update_connect_button()
        self._fit_size()

    def _manual_address_ready(self):
        """Whether the address that was typed can be used, which it can when it is not set by hand"""
        if self._address_mode() != AddressMode.MANUAL:
            return True
        address, netmask, gateway = (edit.text().strip() for edit in
                                     (self.ipAddressEdit, self.netmaskEdit, self.gatewayEdit))
        return bool(address and netmask and gateway) and manual_address_problem(address, netmask, gateway) is None

    def _update_manual_hint(self, *_):
        problem = None
        if self._address_mode() == AddressMode.MANUAL:
            problem = manual_address_problem(*(edit.text().strip() for edit in
                                               (self.ipAddressEdit, self.netmaskEdit, self.gatewayEdit)))
        self._set_label(self.manualHintLabel, problem or '')

    def _on_create_clicked(self):
        # TODO: create the network through cf.wifi, when the firmware can
        logger.info('Create network [%s] on channel [%s]', self.createNameEdit.text(),
                    self.createChannelCombo.currentData())
        self._last_setup = ('create', self.createNameEdit.text())
        self._clear_passwords()
        self._set_hint(NOT_AVAILABLE_HINT)

    def _update_create_button(self):
        is_open = self.createSecurityCombo.currentIndex() == 1
        self.createPasswordEdit.setEnabled(not is_open)
        self.createPasswordLabel.setEnabled(not is_open)
        password_ok = is_open or len(self.createPasswordEdit.text()) >= PASSWORD_MIN_LENGTH
        self.createButton.setEnabled(bool(self.createNameEdit.text()) and password_ok)

    def _on_scan_clicked(self):
        if self._scanning or self._joining:
            return
        logger.info('Scan for networks clicked')
        self._scanning = True
        self.scanButton.setText(SCANNING_TEXT)
        self._update_busy()
        self._set_hint('')
        threading.Thread(target=self._scan, name='wifi-scan', daemon=True).start()

    def _scan(self):
        """Scan with the camera deck, in a thread as it takes seconds"""
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            self._scan_finished_signal.emit(wifi.scan(), '')
        except CameraDeckError as e:
            self._scan_finished_signal.emit([], e.message)
        except Exception:
            logger.exception('The scan failed')
            self._scan_finished_signal.emit([], 'The scan failed')

    def _on_scan_finished(self, access_points, error):
        self._scanning = False
        self.scanButton.setText(SCAN_TEXT)
        self._update_busy()
        if error:
            self._set_hint('The scan did not work: %s.' % error)
            return
        networks = networks_from_scan(access_points)
        self.set_scan_results(networks)
        self._set_hint('' if networks else 'No networks found.')

    def _on_connect_clicked(self):
        name = self.networkNameEdit.text()
        password = self.passwordEdit.text()
        if self._joining or not name:
            return
        if self._address_mode() == AddressMode.MANUAL:
            # TODO: send the address, netmask and gateway through cf.wifi, when the firmware can
            logger.info('Connect clicked with a manual address, not possible yet')
            self._clear_passwords()
            self._set_hint(MANUAL_NOT_AVAILABLE_HINT)
            return
        # Never log the password
        logger.info('Connect clicked for network [%s]', name)
        self._last_setup = ('join', name)
        # The password is not kept in the dialog after it has been handed on
        self._clear_passwords()
        self._joining = True
        self._update_busy()
        self._set_hint(CONNECTING_HINT % name)
        threading.Thread(target=self._join, args=(name, password), name='wifi-join', daemon=True).start()

    def _join(self, name, password):
        """Tell the deck the network and join it, in a thread as it takes seconds"""
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            self._join_finished_signal.emit(wifi.join(name, password), '')
        except CameraDeckError as e:
            self._join_finished_signal.emit(None, e.message)
        except Exception:
            logger.exception('Joining the network failed')
            self._join_finished_signal.emit(None, 'The camera deck could not join the network.')

    def _on_join_finished(self, status, error):
        self._joining = False
        self._update_busy()
        if error:
            self._set_hint(JOIN_FAILED_HINT % error)
            return
        self._show_status(status)
        name = status.ssid or (self._last_setup or ('', ''))[1]
        self._set_hint(JOINED_HINT % (name, status.ip))

    def _on_disconnect_clicked(self):
        self.disconnectButton.setEnabled(False)
        threading.Thread(target=self._leave, name='wifi-leave', daemon=True).start()

    def _leave(self):
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            wifi.leave()
            self._leave_finished_signal.emit(wifi.status(), '')
        except CameraDeckError as e:
            self._leave_finished_signal.emit(None, e.message)
        except Exception:
            logger.exception('Leaving the network failed')
            self._leave_finished_signal.emit(None, 'The camera deck could not leave the network.')

    def _on_leave_finished(self, status, error):
        self.disconnectButton.setEnabled(True)
        if error:
            self._set_hint('Could not disconnect: %s' % error)
            return
        self._show_status(status)
        self._set_hint(LEFT_HINT)

    def _read_status(self):
        """Ask the deck what its Wifi is doing, in a thread. Nothing is shown if it does not answer."""
        threading.Thread(target=self._status, name='wifi-status', daemon=True).start()

    def _status(self):
        try:
            wifi = self._wifi_factory()
            if wifi is not None:
                self._status_read_signal.emit(wifi.status(), '')
        except CameraDeckError as e:
            self._status_read_signal.emit(None, e.message)
        except Exception:
            logger.debug('Could not read the Wifi of the camera deck', exc_info=True)

    def _on_status_read(self, status, error):
        if status is not None and not self._joining:
            self._show_status(status)

    def _show_status(self, status):
        """Show what the Wifi of the deck is doing, None when it is not known"""
        state = status.state if status is not None else 'disconnected'
        if state == 'got_ip':
            self.set_status('Connected to %s' % (status.ssid or 'a network'), True)
        elif state in ('connecting', 'connected'):
            self.set_status('Connecting...')
        else:
            self.set_status('Not Connected')
        self.disconnectButton.setVisible(state in ('got_ip', 'connecting', 'connected'))
        self._fit_size()

    def _update_busy(self):
        """The buttons that start something are off while something is going on"""
        self.scanButton.setEnabled(not self._scanning and not self._joining)
        self._update_connect_button()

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

    def _on_scan_result_clicked(self, name, channel=None, security=None):
        self._selected_network = (name, channel, security)
        self.networkNameEdit.setText(name)
        self._update_security_state()
        self._update_connect_button()
        if security != SECURITY_OPEN:
            self.passwordEdit.setFocus()
        self._update_channel_guidance()

    def _update_security_state(self):
        """The password is not needed for an open network, and some kinds of security the deck may not manage"""
        security = self._selected_network[2]
        is_open = security == SECURITY_OPEN
        if is_open:
            self.passwordEdit.clear()
        self.passwordEdit.setEnabled(not is_open)
        self.passwordLabel.setEnabled(not is_open)
        self.passwordEdit.setPlaceholderText('No password needed' if is_open else '')
        self._set_label(self.joinSecurityHintLabel, SECURITY_HINTS.get(security, ''))

    def _on_network_name_edited(self, text):
        # The channel is only known for a network picked from the scan, not for one that is typed
        if text != self._selected_network[0]:
            self._selected_network = (None, None, None)
            self._update_security_state()
            self._update_channel_guidance()
            self._update_connect_button()

    def _update_connect_button(self, *_):
        """A network needs a name, and a password of the right length unless it is open (or not known to be secured,
        as for a name that was typed). The deck only accepts 8 to 63 characters."""
        password = self.passwordEdit.text()
        secured = self._selected_network[2] not in (None, SECURITY_OPEN)
        password_ok = (not password and not secured) or PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH
        self.connectButton.setEnabled(bool(self.networkNameEdit.text()) and password_ok and not self._joining
                                      and self._manual_address_ready())

    def set_status(self, text, connected=False):
        self.statusLabel.setText(text)
        icon = 'check-circle-fill.svg' if connected else 'x-circle-fill.svg'
        self.statusIconLabel.setPixmap(
            QIcon(os.path.join(ICON_PATH, icon)).pixmap(STATUS_ICON_SIZE, STATUS_ICON_SIZE))

    def set_scan_results(self, networks):
        """Show the networks found by a scan, as names, or tuples of (name, wifi channel, signal in dBm, security)
        of which the last ones can be left out"""
        self._scan_networks = []
        for network in networks:
            name, channel, rssi, security = ((network if isinstance(network, tuple) else (network,)) +
                                             (None, None, None))[:4]
            self._scan_networks.append((name, channel, rssi, security))
        self._update_scan_buttons()

    def _update_scan_buttons(self):
        layout = self.scanResultsLayout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        buttons = []
        for name, channel, rssi, security in self._scan_networks:
            notes = []
            if channel is not None:
                notes.append('channel %d' % channel)
            if rssi is not None:
                notes.append('%d dBm' % rssi)
            if security in SECURITY_NOTES:
                notes.append(SECURITY_NOTES[security])
            if channel is not None and self._conflicts_with_radio(channel):
                notes.append('may overlap radio')
            button = _NetworkButton(name, ', '.join(notes))
            if security is not None:
                button.setToolTip('%s, %s' % (button.toolTip(), security_name(security)))
            button.clicked.connect(lambda checked=False, n=name, c=channel, sec=security:
                                   self._on_scan_result_clicked(n, c, sec))
            layout.addWidget(button)
            buttons.append(button)
        self._size_scan_list(buttons)

    def _size_scan_list(self, buttons):
        """Room for a few networks, the rest of a long list is scrolled to"""
        scroll = self.scanResultsScroll
        scroll.setVisible(bool(buttons))
        if buttons:
            rows = min(len(buttons), SCAN_VISIBLE_ROWS)
            row = buttons[0].sizeHint().height()
            scroll.setFixedHeight(rows * row + (rows - 1) * self.scanResultsLayout.spacing())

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
        name, network_channel, _ = self._selected_network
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
