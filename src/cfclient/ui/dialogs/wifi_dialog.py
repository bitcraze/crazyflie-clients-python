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

import html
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
from cfclient.utils.camera_wifi import (COUNTRIES, DEFAULT_COUNTRY, CameraWifi, StaticAddress, access_point,
                                        ap_channels, country_channels, country_name, security_name, station)
from cfclient.utils.config import Config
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
# The warnings that the Wifi may disturb the radio link stand out in amber, mixed into the window color like the notice
WARNING_COLOR = QColor('#E8A317')
WARNING_TINT = 0.18
WARNING_BORDER_TINT = 0.7
WARNING_STYLE = 'QLabel { background-color: %s; border: 1px solid %s; border-radius: 4px; padding: 6px; }'
WARNING_ICON = os.path.join(ICON_PATH, 'exclamation-triangle-fill.svg')


# No network is picked from the scan: name, channel, security, channel width and center frequency
NO_NETWORK = (None,) * 5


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
REMEMBERED_HINT = ' It is remembered in the Crazyflie, and the camera deck joins it each time it is switched on.'
NOT_REMEMBERED_HINT = ' It could not be remembered in the Crazyflie: %s'
REMEMBERED_TEXT = 'Remembered in the Crazyflie: "%s"%s'
# The country is only ever the deck's own or one the user picked, never a guess
WORLD_HINT = ('World-wide leaves out channels 12 and 13, which most countries allow. Choose the country the camera '
              'deck is used in to get all the channels allowed there.')
COUNTRY_PENDING_HINT = 'The camera deck is set to %s. It changes to %s when you scan, connect or create a network.'
COUNTRY_SAVED_HINT = ('Your last choice. The camera deck is set to World-wide until you scan, connect or create a '
                      'network.')
CHANNEL_NOT_ALLOWED_HINT = ('Wifi channel %d is not allowed in %s, so the camera deck cannot join this network. '
                            'Choose the country the camera deck is used in.')
# The client remembers the country the user picked last, for the next deck
COUNTRY_CONFIG_KEY = 'wifi_country'
FORGOT_HINT = 'The network is forgotten. The camera deck stays on it until it is switched off.'
JOIN_FAILED_HINT = 'Could not connect: %s'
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
     'This computer must be able to reach that network, usually by joining it.'),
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
# The addresses that cannot be the one of a device: this network, loopback, multicast and reserved, as the deck checks
NOT_UNICAST = [ipaddress.IPv4Network(network) for network in ('0.0.0.0/8', '127.0.0.0/8', '224.0.0.0/4',
                                                              '240.0.0.0/4')]


def _is_unicast(address):
    return not any(address in network for network in NOT_UNICAST)


def manual_address_problem(address, netmask, gateway, dns=''):
    """What is wrong with an address, netmask, gateway and DNS server that were typed, None when they fit, with the
    rules of the deck. The gateway and the DNS server are not needed. Nothing is said for what has not been typed
    yet."""
    try:
        if address:
            ipaddress.IPv4Address(address)
    except ValueError:
        return 'The IPv4 address is not an address like 192.168.1.50.'
    try:
        if netmask:
            mask = ipaddress.IPv4Address(netmask)
            bits = int(mask)
            # A netmask is ones and then zeros, and the deck takes at most 30 bits, a network of 2 devices
            if bits == 0 or (bits | (bits - 1)) != 0xFFFFFFFF or bin(bits).count('1') > 30:
                raise ValueError
    except ValueError:
        return 'The netmask is not a mask like 255.255.255.0.'
    try:
        if gateway:
            ipaddress.IPv4Address(gateway)
    except ValueError:
        return 'The gateway is not an address like 192.168.1.1.'
    try:
        if dns:
            ipaddress.IPv4Address(dns)
    except ValueError:
        return 'The DNS server is not an address like 192.168.1.1.'
    if address and not _is_unicast(ipaddress.IPv4Address(address)):
        return 'The IP address is not one that a device can have, pick another.'
    if dns and not _is_unicast(ipaddress.IPv4Address(dns)):
        return 'The DNS server is not an address of a device.'
    if address and netmask:
        network = ipaddress.IPv4Network('%s/%s' % (address, netmask), strict=False)
        if ipaddress.IPv4Address(address) in (network.network_address, network.broadcast_address):
            return 'The IP address is the address of the whole network, pick another.'
        if gateway:
            host = ipaddress.IPv4Address(gateway)
            if host not in network:
                return 'The gateway is not on the same network as the IP address.'
            if host in (network.network_address, network.broadcast_address) or not _is_unicast(host):
                return 'The gateway is the address of the whole network, pick another.'
            if host == ipaddress.IPv4Address(address):
                return 'The gateway is the same as the IP address.'
    return None


# The deck's own network starts on channel 6, the firmware's default, which every country has. The channels to choose
# from are the ones of the country.
DEFAULT_CHANNEL = 6
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 63

# Configure 2.x reads the radio settings from the same memory when the Crazyflie connects, and cflib drops a read that
# starts while another one goes on, so the dialog waits this long before it reads them itself, in milliseconds
RADIO_READ_DELAY_MS = 1500

SCAN_TEXT = 'Scan for Networks'
# A scan while the deck is on a network, or trying to join one, can stop the deck so that it has to be restarted (seen
# with the firmware of December 2026), so it is only done when the deck is on no network
SCAN_ON_NETWORK_HINT = ('Disconnect the camera deck from its network to scan. Scanning while it is on a network can '
                        'make it stop answering.')
DECK_OFF_NETWORK_STATES = ('disconnected',)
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
        if not self.icon().isNull():
            room -= self.iconSize().width() + NETWORK_BUTTON_PADDING // 2
        name_room = room - metrics.horizontalAdvance(self._note)
        if name_room < NETWORK_NAME_MIN_WIDTH:
            option.text = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, room)
        else:
            option.text = metrics.elidedText(self._name, Qt.TextElideMode.ElideRight, name_room) + self._note
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)


def country_items():
    """The countries of the list, as (text, code): World-wide first, the others by name"""
    others = sorted((code for code in COUNTRIES if code != DEFAULT_COUNTRY), key=country_name)
    return [('%s (%s)' % (country_name(code), code), code) for code in [DEFAULT_COUNTRY] + others]


def networks_from_scan(access_points):
    """One network per name from the access points of a scan, a list of (name, channel, signal, security, channel width,
    center frequency). A network can have several access points: the strongest one is shown. Hidden networks, which have
    no name, are left out as there is nothing to pick them by."""
    best = {}
    for ap in sorted(access_points, key=lambda ap: ap.rssi, reverse=True):
        if ap.ssid and ap.ssid not in best:
            best[ap.ssid] = (ap.ssid, ap.channel, ap.rssi, ap.security, ap.channel_width, ap.center_freq)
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
    _forget_finished_signal = pyqtSignal(str)
    _status_read_signal = pyqtSignal(object, str)
    # What is remembered, and which read it is the answer to
    _remembered_read_signal = pyqtSignal(object, int)

    def __init__(self, helper, *args, wifi_factory=None, config=None):
        super(WifiCameraDialog, self).__init__(*args)
        self.setupUi(self)

        self._helper = helper
        # Gives the Wifi of the camera deck to scan and join with, the one of the Crazyflie if it is not told. These
        # calls block, so they are made from a thread.
        self._wifi_factory = wifi_factory or (lambda: CameraWifi.from_crazyflie(self._helper.cf))
        self._scanning = False
        self._joining = False
        self._link_kind = LinkKind.NONE
        # What the Wifi of the deck is doing ('disconnected', 'got_ip', ...), None when it is not known
        self._deck_state = None
        # The radio channel and speed of the Crazyflie, None until they have been read
        self._radio_channel = None
        self._radio_speed = None
        # The Wifi channel of the network the deck is on, with its width and center frequency
        self._deck_wifi_channel = (None, None, None)
        self._scan_networks = []
        # Name, channel, security, channel width and center frequency of the network picked from a scan
        self._selected_network = NO_NETWORK
        # Why the deck is off its network, while that is shown as the hint
        self._fail_hint = ''
        # What was last sent to the deck, to say what to do next when it has worked
        self._last_setup = None
        # What came of remembering the network in the Crazyflie after the last join: '' for it did not matter,
        # 'ok', or why not
        self._remember_result = ''
        # Counts the reads of the remembered network, as only the answer to the newest one is shown
        self._remembered_reads = 0
        # Where the user's last choice of country is kept, with get and set like the client's Config
        self._config = config if config is not None else Config()
        # The country the deck is set to, None until it has been read, and if the user picked one in the list since
        self._deck_country = None
        self._country_chosen = False

        self._banner_style = ''
        self._warning_style = ''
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
        for edit in (self.ipAddressEdit, self.netmaskEdit, self.gatewayEdit, self.dnsEdit):
            edit.textChanged.connect(self._update_manual_hint)
            edit.textChanged.connect(self._update_connect_button)
        # What was picked for a network that is joined, to go back to when the mode is changed back
        self._joined_address_mode = AddressMode.AUTO

        for text, code in country_items():
            self.countryCombo.addItem(text, code)
        self._select_country(self._saved_country() or DEFAULT_COUNTRY)
        self.countryCombo.activated.connect(self._on_country_chosen)

        # Only the user's own choice of channel is left alone when the radio channel becomes known
        self._channel_chosen = False
        self._fill_create_channels()
        self.createChannelCombo.currentIndexChanged.connect(self._update_channel_guidance)
        self.createChannelCombo.activated.connect(self._on_channel_chosen)
        self.countryCombo.currentIndexChanged.connect(self._on_country_changed)
        self._update_country_hint()

        self.scanButton.clicked.connect(self._on_scan_clicked)
        self.connectButton.clicked.connect(self._on_connect_clicked)
        self.networkNameEdit.textChanged.connect(self._update_connect_button)
        self.passwordEdit.textChanged.connect(self._update_connect_button)
        self.disconnectButton.clicked.connect(self._on_disconnect_clicked)
        self.forgetButton.clicked.connect(self._on_forget_clicked)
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
        self._forget_finished_signal.connect(self._on_forget_finished)
        self._status_read_signal.connect(self._on_status_read)
        self._remembered_read_signal.connect(self._on_remembered_read)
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

        def warning_tinted(amount):
            return QColor(*(round(w * (1 - amount) + a * amount)
                            for w, a in ((window.red(), WARNING_COLOR.red()), (window.green(), WARNING_COLOR.green()),
                                         (window.blue(), WARNING_COLOR.blue()))))

        style = WARNING_STYLE % (warning_tinted(WARNING_TINT).name(), warning_tinted(WARNING_BORDER_TINT).name())
        if style != self._warning_style:
            self._warning_style = style
            for label in self._warning_labels():
                label.setStyleSheet(style)

    def _warning_labels(self):
        return (self.createChannelHintLabel, self.joinChannelHintLabel, self.statusChannelLabel)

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
        elif kind == LinkKind.RADIO and channels.radio_of_uri(uri) is not None:
            # The Crazyradio is on the channel of the Crazyflie, so the address says which one is in use
            self.set_radio_settings(*channels.radio_of_uri(uri))
        if kind == LinkKind.NONE:
            # The next Crazyflie can have another deck, which has a country of its own
            self._deck_country = None
            self._country_chosen = False
            self._select_country(self._saved_country() or DEFAULT_COUNTRY)
            self._show_status(None)
            self._show_remembered(None)
        else:
            self._read_status()
            self._read_remembered()
        self.linkBanner.setVisible(not usb)
        if not usb:
            self.linkBannerLabel.setText(LINK_BANNER_TEXTS[kind])
            # Never leave a typed password behind when the settings can no longer be sent
            self._clear_passwords()
            self.statusHintLabel.setText('')
        # The status stays readable, the rest needs USB
        for widget in (self._mode_selector, self.countryCombo, self.joinPanel, self.createPanel,
                       self.networkSettingsPanel,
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
        if self._link_kind == LinkKind.USB:
            self._read_radio_settings()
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
        logger.info('Address mode [%s]', address_mode.name)
        if address_mode != AddressMode.SHARED:
            self._joined_address_mode = address_mode
        self.addressDescriptionLabel.setText(ADDRESS_DESCRIPTIONS[address_mode])
        self.manualPanel.setVisible(address_mode == AddressMode.MANUAL)
        self._update_manual_hint()
        self._update_connect_button()
        self._fit_size()

    def _manual_texts(self):
        return tuple(edit.text().strip() for edit in (self.ipAddressEdit, self.netmaskEdit, self.gatewayEdit,
                                                      self.dnsEdit))

    def _manual_address_ready(self):
        """Whether the address that was typed can be used, which it can when it is not set by hand. The gateway and the
        DNS server are not needed."""
        if self._address_mode() != AddressMode.MANUAL:
            return True
        address, netmask, gateway, dns = self._manual_texts()
        return bool(address and netmask) and manual_address_problem(address, netmask, gateway, dns) is None

    def _update_manual_hint(self, *_):
        problem = None
        if self._address_mode() == AddressMode.MANUAL:
            problem = manual_address_problem(*self._manual_texts())
        self._set_label(self.manualHintLabel, problem or '')

    def _on_create_clicked(self):
        name = self.createNameEdit.text()
        is_open = self.createSecurityCombo.currentIndex() == 1
        password = '' if is_open else self.createPasswordEdit.text()
        if self._joining or not name:
            return
        channel = self.createChannelCombo.currentData()
        # Never log the password
        logger.info('Create network [%s] on channel [%s] in [%s]', name, channel, self._country())
        self._start(access_point(name, password, channel, self._country()), 'create')

    def _update_create_button(self):
        is_open = self.createSecurityCombo.currentIndex() == 1
        self.createPasswordEdit.setEnabled(not is_open)
        self.createPasswordLabel.setEnabled(not is_open)
        password_ok = is_open or len(self.createPasswordEdit.text()) >= PASSWORD_MIN_LENGTH
        self.createButton.setEnabled(bool(self.createNameEdit.text()) and password_ok and not self._joining)

    def _deck_on_network(self):
        """If the deck is on a network or busy with one, so that it must not scan. Not known is not on one."""
        return self._deck_state is not None and self._deck_state not in DECK_OFF_NETWORK_STATES

    def _on_scan_clicked(self):
        if self._scanning or self._joining or self._deck_on_network():
            return
        logger.info('Scan for networks clicked')
        self._scanning = True
        self.scanButton.setText(SCANNING_TEXT)
        self._update_busy()
        self._set_hint('')
        threading.Thread(target=self._scan, args=(self._country(),), name='wifi-scan', daemon=True).start()

    def _scan(self, country):
        """Scan with the camera deck in the country, in a thread as it takes seconds"""
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            self._scan_finished_signal.emit(wifi.scan(country), '')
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
            self._set_hint('The scan did not work: %s.' % error.rstrip('.'))
            return
        # The deck took the country for the scan
        self._deck_country = self._country()
        self._update_country_hint()
        networks = networks_from_scan(access_points)
        self.set_scan_results(networks)
        self._set_hint('' if networks else 'No networks found.')

    def _on_connect_clicked(self):
        name = self.networkNameEdit.text()
        password = self.passwordEdit.text()
        if self._joining or not name:
            return
        static = None
        if self._address_mode() == AddressMode.MANUAL:
            address, netmask, gateway, dns = self._manual_texts()
            static = StaticAddress(address, netmask, gateway, dns)
        # Never log the password
        logger.info('Connect clicked for network [%s] in [%s]', name, self._country())
        self._start(station(name, password, static, self._country()), 'join')

    def _start(self, setup, kind):
        """Set the deck up and bring the network up, in a thread as it takes seconds"""
        self._last_setup = (kind, setup.ssid)
        remember = self.rememberCheck.isChecked()
        # The password is not kept in the dialog after it has been handed on
        self._clear_passwords()
        self._joining = True
        self._remember_result = ''
        self._update_busy()
        self._set_hint(CONNECTING_HINT % setup.ssid)
        threading.Thread(target=self._join, args=(setup, remember), name='wifi-join', daemon=True).start()

    def _join(self, setup, remember):
        """Tell the deck the network and join it, and remember it, in a thread as it takes seconds"""
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            status = wifi.start(setup)
            if remember:
                try:
                    wifi.remember(setup)
                    self._remember_result = 'ok'
                except CameraDeckError as e:
                    self._remember_result = e.message
            self._join_finished_signal.emit(status, '')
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
        kind, name = self._last_setup or ('join', '')
        name = status.ssid or name
        if kind == 'create':
            hint = SETUP_CREATED_HINT % name
        else:
            hint = JOINED_HINT % (name, status.ip)
        if self._remember_result == 'ok':
            hint += REMEMBERED_HINT
            self._read_remembered()
        elif self._remember_result:
            hint += NOT_REMEMBERED_HINT % self._remember_result
        self._set_hint(hint)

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

    def show_deck_wifi(self, status):
        """What the Wifi of the deck does changed, a WifiStatus or None when it is not known. The camera tab reads it
        now and then, so that a network that is lost while the dialog is open does not stay shown as connected."""
        if self._link_kind != LinkKind.NONE:
            self._on_status_read(status, '')

    def _on_status_read(self, status, error):
        if status is not None and not self._joining:
            self._show_status(status)

    def _show_status(self, status):
        """Show what the Wifi of the deck is doing, None when it is not known"""
        state = status.state if status is not None else 'disconnected'
        self._deck_state = status.state if status is not None else None
        self._update_busy()
        if status is not None and status.country:
            self._show_deck_country(status.country)
        # The channel the deck is on, joined or its own, which the radio of the Crazyflie has to keep away from
        on_network = status is not None and state in ('got_ip', 'connected')
        if on_network:
            self.set_wifi_channel(status.channel, status.channel_width, status.center_freq)
        else:
            self.set_wifi_channel(None)
        own = status is not None and status.mode == 'access_point'
        if state == 'got_ip':
            if own:
                self.set_status('Network %s is running' % (status.ssid or 'of the camera deck'), True)
            else:
                self.set_status('Connected to %s' % (status.ssid or 'a network'), True)
        elif state in ('connecting', 'connected'):
            self.set_status('Starting the network...' if own else 'Connecting...')
        elif state == 'failed':
            # The deck keeps trying to join, until it is told to stop
            self.set_status('Not connected, trying again')
            if status.reason and not self._joining:
                self._fail_hint = status.reason
                self._set_hint(status.reason)
        else:
            self.set_status('Not Connected')
        if state != 'failed' and self._fail_hint:
            # Why it failed is over, unless something else is told by now
            if self.statusHintLabel.text() == self._fail_hint:
                self._set_hint('')
            self._fail_hint = ''
        self.disconnectButton.setVisible(state in ('got_ip', 'connecting', 'connected', 'failed'))
        self._fit_size()

    # ---- the network that is remembered in the Crazyflie

    def _read_remembered(self):
        self._remembered_reads += 1
        threading.Thread(target=self._remembered, args=(self._remembered_reads,), name='wifi-remembered',
                         daemon=True).start()

    def _remembered(self, read):
        try:
            wifi = self._wifi_factory()
            if wifi is not None:
                self._remembered_read_signal.emit(wifi.remembered(), read)
        except Exception:
            logger.debug('Could not look for a remembered network', exc_info=True)

    def _on_remembered_read(self, remembered, read):
        # An older read can answer after a newer one, and then it no longer tells what is remembered
        if read == self._remembered_reads:
            self._show_remembered(remembered)

    def _show_remembered(self, remembered):
        """Show the network that is remembered, a Remembered or None"""
        self.rememberedLabel.setVisible(remembered is not None)
        self.forgetButton.setVisible(remembered is not None)
        if remembered is not None:
            notes = (['network of the deck'] if remembered.access_point else []) + \
                ([country_name(remembered.country)] if remembered.country else [])
            self.rememberedLabel.setText(REMEMBERED_TEXT % (remembered.ssid,
                                                            ' (%s)' % ', '.join(notes) if notes else ''))
        self._fit_size()

    def _on_forget_clicked(self):
        self.forgetButton.setEnabled(False)
        self._remembered_reads += 1
        threading.Thread(target=self._forget, args=(self._remembered_reads,), name='wifi-forget',
                         daemon=True).start()

    def _forget(self, read):
        try:
            wifi = self._wifi_factory()
            if wifi is None:
                raise CameraDeckError('unavailable', 'No camera deck with Wifi found on this Crazyflie')
            wifi.forget()
            self._remembered_read_signal.emit(wifi.remembered(), read)
            self._forget_finished_signal.emit('')
        except CameraDeckError as e:
            self._forget_finished_signal.emit(e.message)
        except Exception:
            logger.exception('Forgetting the network failed')
            self._forget_finished_signal.emit('The network could not be forgotten.')

    def _on_forget_finished(self, error):
        self.forgetButton.setEnabled(True)
        self._set_hint('Could not forget the network: %s' % error if error else FORGOT_HINT)

    def _update_busy(self):
        """The buttons that start something are off while something is going on"""
        on_network = self._deck_on_network()
        self.scanButton.setEnabled(not self._scanning and not self._joining and not on_network)
        self.scanButton.setToolTip(SCAN_ON_NETWORK_HINT if on_network else '')
        self._set_label(self.scanHintLabel, SCAN_ON_NETWORK_HINT if on_network else '')
        self._update_connect_button()
        self._update_create_button()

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

    def _on_scan_result_clicked(self, name, channel=None, security=None, width=None, center=None):
        self._selected_network = (name, channel, security, width, center)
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
            self._selected_network = NO_NETWORK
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
                                      and self._manual_address_ready() and self._network_channel_allowed())

    def set_status(self, text, connected=False):
        self.statusLabel.setText(text)
        icon = 'check-circle-fill.svg' if connected else 'x-circle-fill.svg'
        self.statusIconLabel.setPixmap(
            QIcon(os.path.join(ICON_PATH, icon)).pixmap(STATUS_ICON_SIZE, STATUS_ICON_SIZE))

    def set_scan_results(self, networks):
        """Show the networks found by a scan, as names, or tuples of (name, wifi channel, signal in dBm, security,
        channel width, center frequency) of which the last ones can be left out"""
        self._scan_networks = []
        for network in networks:
            network = network if isinstance(network, tuple) else (network,)
            self._scan_networks.append((network + (None,) * 5)[:6])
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
        for name, channel, rssi, security, width, center in self._scan_networks:
            notes = []
            if channel is not None:
                notes.append('channel %d' % channel)
            if width and width > channels.DEFAULT_WIFI_WIDTH_MHZ:
                notes.append('%d MHz' % width)
            if rssi is not None:
                notes.append('%d dBm' % rssi)
            if security in SECURITY_NOTES:
                notes.append(SECURITY_NOTES[security])
            overlaps = False
            if channel is not None and channel not in country_channels(self._country()):
                notes.append('not allowed in %s' % country_name(self._country()))
            elif channel is not None and self._conflicts_with_radio(channel, width, center):
                overlaps = True
            button = _NetworkButton(name, ', '.join(notes))
            if security is not None:
                button.setToolTip('%s, %s' % (button.toolTip(), security_name(security)))
            if overlaps:
                # An icon, which is not cut off like the end of the text can be
                button.setIcon(QIcon(WARNING_ICON))
                button.setToolTip('%s\n%s' % (button.toolTip(), ' '.join(channels.overlap_text(
                    channel, self._radio_channel, self._radio_speed, width, center))))
            button.clicked.connect(lambda checked=False, n=name, c=channel, sec=security, w=width, f=center:
                                   self._on_scan_result_clicked(n, c, sec, w, f))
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

    # ---- The country -----------------------------------------------------------------------------------
    # The country decides the Wifi channels the deck may use. The list shows the deck's own country, or the one the user
    # picked, which is sent with the next scan, connect or create. It is never guessed, from the computer or otherwise.

    def _country(self):
        return self.countryCombo.currentData() or DEFAULT_COUNTRY

    def _select_country(self, code):
        """Show a country in the list, one that is not known as its code"""
        index = self.countryCombo.findData(code)
        if index < 0:
            self.countryCombo.addItem(code, code)
            index = self.countryCombo.count() - 1
        self.countryCombo.setCurrentIndex(index)

    def _saved_country(self):
        """The country the user picked last, '' for none"""
        try:
            code = self._config.get(COUNTRY_CONFIG_KEY)
        except KeyError:
            return ''
        return code if code in COUNTRIES else ''

    def _on_country_chosen(self, _):
        self._country_chosen = True
        try:
            self._config.set(COUNTRY_CONFIG_KEY, self._country())
        except KeyError:
            logger.warning('Could not keep the country')
        self._update_country_hint()

    def _show_deck_country(self, code):
        """The deck is set to the country. The list follows it, unless the user picked one, or the deck is on World-wide
        and the user picked one for an earlier deck."""
        self._deck_country = code
        if not self._country_chosen:
            saved = self._saved_country()
            self._select_country(saved if code == DEFAULT_COUNTRY and saved else code)
        self._update_country_hint()

    def _on_country_changed(self, _):
        self._fill_create_channels()
        self._update_country_hint()
        self._update_connect_button()
        self._update_channel_guidance()

    def _update_country_hint(self):
        country = self._country()
        if self._deck_country is not None and country != self._deck_country:
            if self._deck_country == DEFAULT_COUNTRY and not self._country_chosen:
                text = COUNTRY_SAVED_HINT
            else:
                text = COUNTRY_PENDING_HINT % (country_name(self._deck_country), country_name(country))
        elif country == DEFAULT_COUNTRY:
            text = WORLD_HINT
        else:
            text = ''
        self._set_label(self.countryHintLabel, text)
        self._fit_size()

    def _create_channels(self):
        return ap_channels(self._country())

    def _fill_create_channels(self):
        """The channels of the country for the deck's own network. The one that was picked stays if the country has
        it."""
        combo = self.createChannelCombo
        allowed = self._create_channels()
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for channel in allowed:
            combo.addItem(str(channel), channel)
        if current not in allowed:
            current = min(allowed, key=lambda channel: abs(channel - DEFAULT_CHANNEL))
            self._channel_chosen = False
        combo.setCurrentIndex(combo.findData(current))
        combo.blockSignals(False)
        self._pick_safe_default_channel()

    def _network_channel_allowed(self):
        """If the deck may join the network picked from the scan in the country, True for a network that was typed"""
        channel = self._selected_network[1]
        return channel is None or channel in country_channels(self._country())

    # ---- Radio and Wifi channels --------------------------------------------------------------------
    # The radio of the Crazyflie and the Wifi of the deck are both on 2.4 GHz, so their channels have to
    # be apart. Only advice, nothing is blocked.
    # TODO(hardware test): the distances are estimates, see radio_wifi_channels.py. They have to be tested
    # with a real deck and Crazyradio, and the texts below may need to change with the results.

    def _read_radio_settings(self):
        """Read the radio channel and speed from the Crazyflie, as Configure 2.x does. Only while the dialog is open,
        and without getting in the way of Configure 2.x, which reads them from the same memory when the Crazyflie
        connects: the values it read are used, and else the dialog reads them a moment later."""
        if not self.isVisible():
            return          # read when the dialog is shown
        mem = self._radio_memory()
        if mem is None:
            return
        if mem.valid and 'radio_channel' in mem.elements:
            self._radio_memory_read(mem)
        else:
            QTimer.singleShot(RADIO_READ_DELAY_MS, self._read_radio_memory_later)

    def _read_radio_memory_later(self):
        if self._link_kind != LinkKind.USB or not self.isVisible():
            return
        mem = self._radio_memory()
        if mem is None:
            return
        if mem.valid and 'radio_channel' in mem.elements:
            self._radio_memory_read(mem)
        else:
            # A read that is still going on is not started again by cflib, and the one that goes on is not ours
            mem.update(self._radio_memory_read)

    def _radio_memory(self):
        """The memory of the Crazyflie with the radio settings, None if it has none"""
        try:
            mems = self._helper.cf.mem.get_mems(MemoryElement.TYPE_I2C)
        except Exception as e:
            logger.warning('Could not read the radio settings: %s', e)
            return None
        return mems[0] if mems else None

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
        working = channels.compatible_wifi_channels(self._radio_channel, self._radio_speed, self._create_channels())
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

    def set_wifi_channel(self, channel, width=None, center=None):
        """Tell the dialog the Wifi channel the deck is on now, None when not on a network, with its width and center
        frequency in MHz, None when not known"""
        self._deck_wifi_channel = (channel, width, center)
        self._update_channel_guidance()

    def _radio(self):
        """The radio channel and speed to compare with, the Crazyflie's default when they are not known"""
        if self._radio_channel is None:
            return channels.DEFAULT_RADIO_CHANNEL, channels.DEFAULT_RADIO_SPEED
        return self._radio_channel, self._radio_speed

    def _conflicts_with_radio(self, wifi_channel, width=None, center=None):
        """If the Wifi channel overlaps the radio channel, False when the radio channel is not known"""
        if self._radio_channel is None:
            return False
        return channels.conflicts(self._radio_channel, self._radio_speed, wifi_channel, width, center)

    def _update_channel_guidance(self, *_):
        """Warn where a Wifi channel may disturb the radio link: the channel picked for the deck's own network, the one
        of the network picked from the scan, and the one the deck is on now. Only advice, nothing is blocked."""
        radio_channel, speed = self._radio()
        warning_icon = QIcon(WARNING_ICON)
        # Create: the Wifi channel is chosen here, so the advice is another Wifi channel. The deck's own network is
        # always 20 MHz wide.
        for index in range(self.createChannelCombo.count()):
            channel = self.createChannelCombo.itemData(index)
            overlaps = self._conflicts_with_radio(channel)
            self.createChannelCombo.setItemText(index, '%d  (may disturb the radio)' % channel if overlaps
                                                else str(channel))
            self.createChannelCombo.setItemIcon(index, warning_icon if overlaps else QIcon())
        selected = self.createChannelCombo.currentData()
        warning = None
        if selected is not None and self._conflicts_with_radio(selected):
            headline, _ = channels.overlap_text(selected, radio_channel, speed)
            working = channels.compatible_wifi_channels(radio_channel, speed, self._create_channels())
            advice = 'Pick Wifi channel %s instead.' % (channels.format_ranges(working) or 'none')
            warning = (headline, advice + self._speed_tip())
        self._set_warning(self.createChannelHintLabel, warning)

        # Join: the network decides the Wifi channel, so it is the radio channel that can be changed
        _, network_channel, _, width, center = self._selected_network
        if not self._network_channel_allowed():
            warning = ('This network cannot be joined in %s.' % country_name(self._country()),
                       CHANNEL_NOT_ALLOWED_HINT % (network_channel, country_name(self._country())))
        elif network_channel is not None and self._conflicts_with_radio(network_channel, width, center):
            warning = channels.overlap_text(network_channel, radio_channel, speed, width, center)
        else:
            warning = None
        self._set_warning(self.joinChannelHintLabel, warning)

        # The network the deck is on now
        wifi, width, center = self._deck_wifi_channel
        warning = None
        if wifi is not None and self._conflicts_with_radio(wifi, width, center):
            warning = channels.overlap_text(wifi, radio_channel, speed, width, center)
        self._set_warning(self.statusChannelLabel, warning)

        self._update_scan_buttons()
        self._fit_size()

    def _speed_tip(self):
        # From the client's user guide: the slowest speed collides with Wifi more easily
        if self._radio_channel is not None and self._radio_speed == 0:
            return ' A faster radio speed (1 or 2 Mbit/s) also lowers the risk.'
        return ''

    def _set_warning(self, label, warning):
        """Show a warning, (headline, advice), in a box with an icon, or nothing for None"""
        if warning is None:
            self._set_label(label, '')
            return
        headline, advice = warning
        label.setTextFormat(Qt.TextFormat.RichText)
        self._set_label(label, '<table cellspacing="0" cellpadding="0"><tr><td valign="top"><img src="%s" width="16" '
                               'height="16"></td><td>&nbsp;&nbsp;</td><td><b>%s</b> %s</td></tr></table>' % (
                                   WARNING_ICON, html.escape(headline), html.escape(advice)))

    @staticmethod
    def _set_label(label, text):
        label.setText(text)
        label.setVisible(bool(text))
