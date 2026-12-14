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
The link indicator of the Wifi camera tab: the signal of the network the camera deck has joined and, while the video
streams, how many of its frames get through. Clicking it opens a breakdown of where the frames are lost, see
stream_health.py.
"""

from html import escape

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout

import os

import cfclient
from cfclient.utils.stream_health import CAUSES, DECK_CAUSES, signal_quality

__author__ = 'Bitcraze AB'
__all__ = ['indicator_text', 'breakdown_html', 'LinkHealthPopup', 'percent']

NOT_STREAMING_TEXT = 'Start the stream to see how many frames get through.'
MEASURING_TEXT = 'Measuring, this takes a few seconds...'
NO_COUNTERS_TEXT = 'This camera deck firmware does not tell what happens to the frames on the deck.'
WARNING_ICON = os.path.join(cfclient.module_path, 'ui', 'icons', 'exclamation-triangle-fill.svg')
NO_CLIENTS_TEXT = 'Join this computer to it in the Wifi settings of the operating system to see the video.'
POPUP_MARGIN = 10
POPUP_WIDTH = 340


def percent(share):
    """A share as a percentage for the user: 0%, <1% or a whole number"""
    if not share:
        return '0%'
    if share < 0.01:
        return '<1%'
    return '%d%%' % round(share * 100)


def clients_text(clients):
    """How many devices have joined the deck's own network"""
    if not clients:
        return 'No device joined'
    return '1 device joined' if clients == 1 else '%d devices joined' % clients


def indicator_text(dbm, summary, clients=None):
    """The text next to the icon: the signal (or for the deck's own network the devices that joined it), and the
    frames lost while the video streams"""
    parts = []
    if dbm is not None:
        parts.append('%d dBm' % dbm)
    elif clients is not None:
        parts.append(clients_text(clients))
    if summary is not None and summary.dropped is not None:
        parts.append('%s dropped' % percent(summary.dropped))
    return ' · '.join(parts) or '-- dBm'


def _network_text(dbm, own_network, channel, clients):
    """The last line of the breakdown: the signal and the channel, or for the deck's own network the devices that
    joined it"""
    on_channel = ', channel %d' % channel if channel else ''
    if own_network:
        joined = clients_text(clients).lower() if clients is not None else 'devices joined not known'
        text = 'Network of the camera deck%s: %s.' % (on_channel, joined)
        if clients == 0:
            text += ' ' + NO_CLIENTS_TEXT
        return text
    if dbm is None:
        return 'Signal: not known%s' % on_channel
    return 'Signal: %d dBm (%s)%s' % (dbm, signal_quality(dbm), on_channel)


def _row(name, value, note=''):
    note = '&nbsp;&nbsp;<span style="color: gray">%s</span>' % escape(note) if note else ''
    return '<tr><td>%s</td><td align="right">&nbsp;&nbsp;&nbsp;%s</td><td>%s</td></tr>' % (escape(name), value, note)


def breakdown_html(summary, dbm, streaming, own_network=False, channel=None, clients=None, radio_overlap=None):
    """Where the frames went over the last seconds, the signal, and what helps, as rich text. radio_overlap is
    (headline, advice) when the Wifi may disturb the radio link to the Crazyflie, which comes first."""
    parts = []
    if radio_overlap is not None:
        parts.append('<table cellspacing="0" cellpadding="0"><tr><td valign="top"><img src="%s" width="16" '
                     'height="16"></td><td>&nbsp;&nbsp;</td><td><b>%s</b> %s</td></tr></table><hr>' % (
                         WARNING_ICON, escape(radio_overlap[0]), escape(radio_overlap[1])))
    if not streaming:
        parts.append('<p>%s</p>' % NOT_STREAMING_TEXT)
    elif summary is None:
        parts.append('<p>%s</p>' % MEASURING_TEXT)
    else:
        parts.append('<p><b>Video, last %d s</b></p>' % round(summary.seconds))
        rows = []
        if summary.encoded is not None:
            rows.append(_row('Made by the camera deck', summary.encoded))
            for key in DECK_CAUSES:
                count = getattr(summary, key)
                # The skipped ones are always shown, the reasons to drop a frame only when they happened
                if count or key == 'skipped':
                    rows.append(_row(CAUSES[key][0], count))
        packets = ''
        if summary.packet_loss:
            packets = '%s of the packets' % percent(summary.packet_loss)
        rows.append(_row(CAUSES['lost'][0], summary.lost, packets))
        rows.append(_row('Shown', summary.shown, '%.1f fps' % summary.fps))
        parts.append('<table cellspacing="0" cellpadding="1">%s</table>' % ''.join(rows))
        if summary.encoded is None:
            parts.append('<p style="color: gray">%s</p>' % NO_COUNTERS_TEXT)
        if summary.cause is not None:
            _, what, helps = CAUSES[summary.cause]
            if summary.cause == 'lost' and summary.packet_loss and summary.packets_per_frame:
                what += ' %s of the packets do not arrive, and a frame needs all of its %d packets.' % (
                    percent(summary.packet_loss), summary.packets_per_frame)
            parts.append('<p><b>%s</b> %s</p>' % (escape(what), escape(helps)))
    parts.append('<p>%s</p>' % escape(_network_text(dbm, own_network, channel, clients)))
    return ''.join(parts)


class LinkHealthPopup(QFrame):
    """The breakdown, below the indicator, until a click elsewhere"""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(POPUP_MARGIN, POPUP_MARGIN, POPUP_MARGIN, POPUP_MARGIN)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setFixedWidth(POPUP_WIDTH)
        layout.addWidget(self.label)

    def set_html(self, html):
        self.label.setText(html)
        self.adjustSize()

    def show_at(self, anchor):
        """Open under the anchor widget, right aligned with it, and within the screen"""
        self.adjustSize()
        point = anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height()))
        screen = anchor.screen().availableGeometry() if anchor.screen() is not None else None
        if screen is not None:
            point.setX(max(screen.left(), min(point.x(), screen.right() - self.width())))
            if point.y() + self.height() > screen.bottom():
                point.setY(anchor.mapToGlobal(QPoint(0, 0)).y() - self.height())
        self.move(point)
        self.show()
