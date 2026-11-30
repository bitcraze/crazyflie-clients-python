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
Shows the frames of a video stream, scaled to fill the widget, with a line of text over the corner for the numbers.
The picture can be turned half a turn, for a camera that is mounted upside down.
The widget is as large as the picture, so nothing is cropped or stretched.
"""

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QWidget

__author__ = 'Bitcraze AB'
__all__ = ['VideoWidget']

OVERLAY_MARGIN = 6
OVERLAY_PADDING = 4


class VideoWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._image = None
        self._overlay = ''
        self._banner = ''
        self._rotated = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def set_rotated(self, rotated):
        """Show the picture turned half a turn, for a camera that is mounted upside down"""
        self._rotated = rotated
        self.update()

    def set_image(self, image):
        self._image = image
        self.update()

    def clear(self):
        self._image = None
        self._overlay = ''
        self.update()

    def set_overlay(self, text):
        """A short text over the top left corner of the picture, for the frame rate and so on"""
        self._overlay = text
        self.update()

    def set_banner(self, text):
        """A notice over the top of the picture, across the whole width, for something the user should not miss.
        It stays until it is set to an empty text, also when the picture is cleared."""
        self._banner = text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#181818'))
        if self._image is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.save()
            if self._rotated:
                painter.translate(self.width(), self.height())
                painter.rotate(180)
            painter.drawImage(self.rect(), self._image)
            painter.restore()
        metrics = painter.fontMetrics()
        banner_height = metrics.height() + 4 * OVERLAY_PADDING if self._banner else 0
        if self._overlay:
            width = metrics.horizontalAdvance(self._overlay) + 2 * OVERLAY_PADDING
            box = QRect(OVERLAY_MARGIN, banner_height + OVERLAY_MARGIN, width, metrics.height() + 2 * OVERLAY_PADDING)
            painter.fillRect(box, QColor(0, 0, 0, 140))
            painter.setPen(QColor('#e0e0e0'))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._overlay)
        if self._banner:
            box = QRect(0, 0, self.width(), banner_height)
            painter.fillRect(box, QColor(0, 0, 0, 190))
            painter.setPen(QColor('#ffffff'))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._banner)
