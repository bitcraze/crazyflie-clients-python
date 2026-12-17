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
The status of the Wifi camera tab, at the right of its toolbar, and the details that open on a click. It answers what
the user wants to know, in words: whether the video can be had and what to do if not, how smooth the video is while it
streams and why it is not, and whether the Wifi may disturb the radio link to the Crazyflie. The numbers come last, in
the details. Here is what it says; the tab shows it. How the frames get through is summed up in stream_health.py.
"""

import os
from collections import namedtuple
from html import escape as _escape

from PyQt6.QtCore import QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import cfclient
from cfclient.utils.stream_health import CAUSES, DECK_CAUSES, drop_quality, signal_quality

__author__ = 'Bitcraze AB'
__all__ = ['ConnectionStatus', 'VideoStatus', 'devices_text', 'network_advice', 'warning_html', 'video_status',
           'signal_bars', 'signal_word', 'bars_pixmap', 'dot_pixmap', 'details_html', 'LinkHealthPopup', 'percent']

COLOR_GOOD = '#5CC059'
COLOR_MEDIUM = '#E8A317'
COLOR_BAD = '#F01111'
COLOR_NEUTRAL = '#9A9A9A'
LEVEL_COLORS = {'good': COLOR_GOOD, 'medium': COLOR_MEDIUM, 'bad': COLOR_BAD, 'neutral': COLOR_NEUTRAL}

# The kinds of connection status, by the icon they get: 'info' is a step not taken yet, 'warn' something to do,
# 'ok' ready. kind is one of them, text what the status says, the network or the step, and advice what to do about a
# 'warn', for the details.
ConnectionStatus = namedtuple('ConnectionStatus', 'kind text advice', defaults=('',))
# How the video does, while it streams: level is a key of LEVEL_COLORS, text what it says
VideoStatus = namedtuple('VideoStatus', 'level text')

WARNING_ICON = os.path.join(cfclient.module_path, 'ui', 'icons', 'exclamation-triangle-fill.svg')
MEASURING_TEXT = 'This takes a few seconds.'
PRESS_STREAM_TEXT = 'Press Stream to start the video.'
NO_COUNTERS_TEXT = 'This camera deck firmware does not tell what happens to the frames on the deck.'
RADIO_CONFLICT_TITLE = 'Radio conflict'
RADIO_CONFLICT_RISK = 'The Crazyflie can lose its connection while it flies.'
# The signal, in dBm, from which the bars are filled: four from the first, one below the last
BARS_FROM_DBM = (-55, -65, -75)
SIGNAL_WORDS = {'good': 'Good', 'medium': 'Fair', 'bad': 'Weak'}
VIDEO_WORDS = {'good': 'Smooth', 'medium': 'Some stutter', 'bad': 'Poor'}
POPUP_MARGIN = 10
POPUP_WIDTH = 340


def escape(text):
    """Text for the rich text of the details: quotes can stay as they are"""
    return _escape(text, quote=False)


def percent(share):
    """A share as a percentage for the user: 0%, <1% or a whole number"""
    if not share:
        return '0%'
    if share < 0.01:
        return '<1%'
    return '%d%%' % round(share * 100)


def devices_text(clients):
    """How many devices have joined the deck's own network"""
    if not clients:
        return 'no devices'
    return '1 device' if clients == 1 else '%d devices' % clients


def network_advice(network, own_network):
    """What to check when this computer does not seem to be on the network of the camera deck. It is advice, not a
    rule: a router can connect two networks, as two names of one office network can be, and then the video comes
    anyway. The deck's own network has no router, so there it is said plainly."""
    name = '"%s"' % network if network else 'the network of the camera deck'
    if own_network:
        return 'Join %s on this computer to get the video.' % name
    return ('This computer seems to be on another network than the camera deck. The video comes if the router '
            'connects the two. If it does not come, join %s on this computer.' % name)


def signal_bars(dbm):
    """How many of the four bars a signal fills, None when it is not known"""
    if dbm is None:
        return None
    return 4 - sum(dbm < limit for limit in BARS_FROM_DBM)


def signal_word(dbm):
    """Good, Fair or Weak, None when the signal is not known"""
    quality = signal_quality(dbm)
    return SIGNAL_WORDS[quality] if quality is not None else None


def video_status(stalled, summary, fps):
    """What the video part of the status says while the video streams: how smooth the video is over the last seconds
    and the frames per second that arrive. Neutral until there is enough to tell."""
    if stalled:
        return VideoStatus('bad', 'Video stalled')
    fps_text = '%d fps' % round(fps or 0)
    quality = drop_quality(summary.dropped) if summary is not None else None
    if quality is None:
        return VideoStatus('neutral', 'Streaming \u00b7 %s' % fps_text)
    return VideoStatus(quality, '%s \u00b7 %s' % (VIDEO_WORDS[quality], fps_text))


def _transparent_pixmap(width, height):
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(0, 0, 0, 0))
    return pixmap


def bars_pixmap(filled, color, size=16):
    """Four bars that rise to the right, the filled ones in color and the rest faint"""
    pixmap = _transparent_pixmap(size, size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    step = size / 4.2
    for i in range(4):
        height = size * (0.25 + 0.22 * i)
        fill = QColor(color)
        if i >= filled:
            fill.setAlphaF(0.3)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(1 + i * step, size - 1 - height, step * 0.72, height), 0.8, 0.8)
    painter.end()
    return pixmap


def dot_pixmap(color, size=10):
    """A round dot, which tells how the video does by its color"""
    pixmap = _transparent_pixmap(size, size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    painter.end()
    return pixmap


def _dot(level):
    return '<span style="color: %s">\u25cf</span> ' % LEVEL_COLORS[level]


def _row(name, value):
    return '<tr><td>%s</td><td>&nbsp;&nbsp;&nbsp;</td><td><b>%s</b></td></tr>' % (escape(name), escape(str(value)))


def warning_html(text):
    """Text with the warning triangle before it, as rich text, for advice that should not be missed"""
    return ('<table cellspacing="0" cellpadding="0"><tr><td valign="top"><img src="%s" width="16" height="16"></td>'
            '<td>&nbsp;&nbsp;</td><td>%s</td></tr></table>' % (WARNING_ICON, escape(text)))


def _conflict_html(radio_overlap):
    headline, advice = radio_overlap
    return ('<table cellspacing="0" cellpadding="0"><tr><td valign="top"><img src="%s" width="16" height="16"></td>'
            '<td>&nbsp;&nbsp;</td><td><b>%s</b></td></tr></table><p><b>%s %s</b> %s</p>' % (
                WARNING_ICON, RADIO_CONFLICT_TITLE, escape(headline), RADIO_CONFLICT_RISK, escape(advice)))


def _video_html(stalled, summary):
    """The headline of the details while the video streams, and why it is not smooth and what helps"""
    if stalled:
        text = 'No video has come from the camera deck for a few seconds.'
        if summary is not None and summary.cause is not None:
            text += ' ' + CAUSES[summary.cause][1]
        return '<p><b>%sVideo stalled</b></p><p>%s</p>' % (_dot('bad'), escape(text))
    quality = drop_quality(summary.dropped) if summary is not None else None
    if quality is None:
        return '<p><b>%sMeasuring the video...</b></p><p>%s</p>' % (_dot('neutral'), MEASURING_TEXT)
    if quality == 'good':
        text = ('All the frames the camera deck makes arrive.' if not summary.dropped else
                'Almost all the frames arrive.')
        return '<p><b>%sSmooth video</b></p><p>%s</p>' % (_dot('good'), text)
    # The headline is the state alone, as the status says it: the numbers are in the details, over one window
    html = '<p><b>%s%s</b></p>' % (_dot(quality), 'Some stutter' if quality == 'medium' else 'Poor video')
    if summary.cause is not None:
        _, what, helps = CAUSES[summary.cause]
        # What happens stands out, what helps follows it
        html += '<p><b>%s</b> %s</p>' % (escape(what), escape(helps))
    return html


def _connection_html(connection, network, own_network, dbm, clients, pc_on_network):
    """The headline of the details while the video does not stream: the connection, and what to do next"""
    kind, text, advice = connection
    if kind == 'ok':
        if own_network:
            headline = 'Camera deck network "%s"' % network if network else 'Camera deck network'
            # Nobody joined is nobody to see the video, this computer included
            if not pc_on_network or clients == 0:
                return '<p><b>%s</b></p>%s' % (escape(headline), warning_html(network_advice(network, True)))
            more = PRESS_STREAM_TEXT
        else:
            headline = 'Connected to "%s"' % network if network else 'Connected'
            quality = signal_quality(dbm)
            more = {'good': 'The signal is good. ', 'medium': 'The signal is fair. ',
                    'bad': 'The signal is weak, so the video may stutter. Move the Crazyflie closer to the router, '
                           'or the router closer to it. '}.get(quality, '')
            if not pc_on_network:
                # The advice stands apart, with the warning triangle, from what to do
                signal = '<p>%s</p>' % escape(more.strip()) if more else ''
                return '<p><b>%s</b></p>%s%s<p>%s</p>' % (escape(headline), signal,
                                                          warning_html(network_advice(network, False)),
                                                          PRESS_STREAM_TEXT)
            more += PRESS_STREAM_TEXT
        return '<p><b>%s</b></p><p>%s</p>' % (escape(headline), escape(more))
    html = '<p><b>%s</b></p>' % escape(text)
    if advice:
        html += '<p>%s</p>' % escape(advice)
    return html


_SAME = object()


def details_html(connection, streaming, stalled=False, summary=None, network=None, dbm=None, own_network=False,
                 channel=None, clients=None, address=None, radio_overlap=None, recent=_SAME, pc_on_network=True):
    """The details that open from the status, as rich text: a radio conflict first, as it is about the Crazyflie, then
    the headline that says the same as the status with why and what helps, then the numbers. While the video streams the
    headline is about the video, unless the deck is off the network, which is why the video stopped.

    connection is the ConnectionStatus, summary the Summary of the stream (None until there is one), network the
    name of the network of the deck, dbm the signal of the network it joined, own_network whether it is the deck's
    own, clients the devices that joined it, address the deck's address and radio_overlap (headline, advice) when the
    Wifi may disturb the radio link. recent is the Summary of the last seconds, which the status says how the video
    does from, and so the headline too: the same as summary when not given. pc_on_network is whether this computer
    seems to be on the network of the deck, which only gives advice."""
    parts = []
    if radio_overlap is not None:
        parts.append(_conflict_html(radio_overlap))
    if streaming and connection.kind != 'warn':
        parts.append(_video_html(stalled, summary if recent is _SAME else recent))
    elif connection.kind != 'info' or radio_overlap is None:
        parts.append(_connection_html(connection, network, own_network, dbm, clients, pc_on_network))
    if radio_overlap is not None and len(parts) > 1:
        parts.insert(1, '<hr>')

    rows = []
    if dbm is not None and not own_network:
        rows.append(_row('Signal', '%s (%d dBm)' % (signal_word(dbm), dbm)))
    if channel:
        rows.append(_row('Wifi channel', channel))
    if own_network and clients is not None:
        rows.append(_row('Devices joined', clients))
    if streaming and summary is not None:
        if summary.encoded is not None:
            made_fps = summary.encoded / summary.seconds
            rows.append(_row('Made by the deck', '%d (%.0f fps)' % (summary.encoded, made_fps)))
            for key in DECK_CAUSES:
                count = getattr(summary, key)
                # The skipped ones are always there, the reasons to drop a frame only when they happened
                if count or key == 'skipped':
                    rows.append(_row(CAUSES[key][0], count))
        rows.append(_row(CAUSES['lost'][0], summary.lost))
        rows.append(_row('Shown', '%d (%.1f fps)' % (summary.shown, summary.fps)))
        # Frames and packets are not the same: a frame is lost when one of its packets is, so this gets a row of its
        # own, and only when packets are missing
        if summary.packet_loss:
            rows.append(_row('Packets missing', percent(summary.packet_loss)))
    elif address and not streaming:
        rows.append(_row('Camera deck address', address))
    if rows:
        title = 'Details, last %d s' % round(summary.seconds) if streaming and summary is not None else 'Details'
        parts.append('<hr><p><b>%s</b></p><table cellspacing="0" cellpadding="1">%s</table>' % (title, ''.join(rows)))
        if streaming and summary is not None and summary.encoded is None:
            parts.append('<p>%s</p>' % NO_COUNTERS_TEXT)
    return ''.join(parts)


class LinkHealthPopup(QFrame):
    """The details, below the status, until a click elsewhere. A button at the bottom opens the Wifi settings of the
    camera deck, where much of what the details tell is changed; it closes the details."""

    settingsRequested = pyqtSignal()

    def __init__(self, parent=None, settings_text='Wifi Settings'):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(POPUP_MARGIN, POPUP_MARGIN, POPUP_MARGIN, POPUP_MARGIN)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setFixedWidth(POPUP_WIDTH)
        layout.addWidget(self.label)
        layout.addSpacing(POPUP_MARGIN)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.settingsButton = QPushButton(settings_text)
        self.settingsButton.clicked.connect(self._settings_clicked)
        buttons.addWidget(self.settingsButton)
        layout.addLayout(buttons)

    def set_settings_available(self, available):
        """The Wifi settings can only be opened when there is a Crazyflie to set them up through"""
        self.settingsButton.setVisible(available)
        self.adjustSize()

    def _settings_clicked(self):
        self.close()
        self.settingsRequested.emit()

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
