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

A box can be drawn on the picture to choose a part of it: the widget turns the box into pixels of the picture as the
camera made it, also when it is shown turned, and tells where it is. What to do with it is up to the user of the widget.
"""

from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

__author__ = 'Bitcraze AB'
__all__ = ['VideoWidget']

OVERLAY_MARGIN = 6
OVERLAY_PADDING = 4
# A box drawn with less than this many pixels on a side is a click, not a choice
MIN_SELECTION_PIXELS = 8
DIM_COLOR = QColor(0, 0, 0, 120)
SELECTION_COLOR = QColor('#ffffff')


class VideoWidget(QWidget):
    # A box was drawn: its (x, y, width, height) in pixels of the picture, and the size of the picture
    selectionMade = pyqtSignal(QRectF, QSize)
    # Choosing was ended without a box, with Esc or a right click
    selectionCancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._selecting = False
        self._snap = None
        self._drag_start = None
        self._drag_end = None
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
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

    def image_size(self):
        """The size of the picture in pixels, None if there is none"""
        return QSize(self._image.width(), self._image.height()) if self._image is not None else None

    # ---- choosing a part of the picture with a box

    def start_selection(self, snap=None):
        """Let the user draw a box on the picture. snap(rect, picture_size) can change the box to what it will be
        (for example to the steps of a camera) and give a text for it: it returns (rect, text), the rect and the
        picture size as in selectionMade. The box is shown as it returns it, and is told as the user drew it."""
        if self._image is None:
            return
        self._selecting = True
        self._snap = snap
        self._drag_start = self._drag_end = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self.update()

    def cancel_selection(self):
        """End choosing, without a box"""
        if not self._selecting:
            return
        self._end_selection()
        self.selectionCancelled.emit()

    def is_selecting(self):
        return self._selecting

    def _end_selection(self):
        self._selecting = False
        self._drag_start = self._drag_end = None
        self.unsetCursor()
        self.update()

    def _drag_rect(self):
        """The box that is being drawn, in coordinates of the widget, None if there is none"""
        if self._drag_start is None or self._drag_end is None:
            return None
        # From corner to corner, so the width is the distance of the corners
        left, top = min(self._drag_start.x(), self._drag_end.x()), min(self._drag_start.y(), self._drag_end.y())
        return QRect(left, top, abs(self._drag_end.x() - self._drag_start.x()),
                     abs(self._drag_end.y() - self._drag_start.y()))

    def _to_picture(self, rect):
        """A box in coordinates of the widget as a box in pixels of the picture (QRectF), which is not turned"""
        scale_x = self._image.width() / self.width()
        scale_y = self._image.height() / self.height()
        x, y, width, height = rect.x(), rect.y(), rect.width(), rect.height()
        if self._rotated:
            x, y = self.width() - (x + width), self.height() - (y + height)
        return QRectF(x * scale_x, y * scale_y, width * scale_x, height * scale_y)

    def _to_widget(self, rect):
        """The other way round of _to_picture()"""
        scale_x = self.width() / self._image.width()
        scale_y = self.height() / self._image.height()
        x, y, width, height = rect.x() * scale_x, rect.y() * scale_y, rect.width() * scale_x, rect.height() * scale_y
        if self._rotated:
            x, y = self.width() - (x + width), self.height() - (y + height)
        return QRectF(x, y, width, height)

    def _box_to_show(self):
        """The box to draw, in coordinates of the widget, and its text. Snapped to what it will be, if it can be."""
        drag = self._drag_rect()
        if drag is None or self._image is None:
            return None, ''
        box = QRectF(drag)
        text = '%d x %d' % (round(self._to_picture(drag).width()), round(self._to_picture(drag).height()))
        if self._snap is not None:
            picture = self._to_picture(drag)
            snapped, text = self._snap((picture.x(), picture.y(), picture.width(), picture.height()),
                                       (self._image.width(), self._image.height()))
            box = self._to_widget(QRectF(*snapped))
        return box, text

    def _clamped(self, position):
        return QPoint(min(max(position.x(), 0), self.width() - 1), min(max(position.y(), 0), self.height() - 1))

    def mousePressEvent(self, event):
        if not self._selecting:
            return super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.RightButton:
            self.cancel_selection()
        elif event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = self._drag_end = self._clamped(event.position().toPoint())
            self.update()

    def mouseMoveEvent(self, event):
        if self._selecting and self._drag_start is not None:
            self._drag_end = self._clamped(event.position().toPoint())
            self.update()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._selecting or self._drag_start is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        self._drag_end = self._clamped(event.position().toPoint())
        drag = self._drag_rect()
        self._drag_start = self._drag_end = None
        if drag.width() < MIN_SELECTION_PIXELS or drag.height() < MIN_SELECTION_PIXELS:
            self.update()                       # a click: nothing was chosen, go on choosing
            return
        picture = self._to_picture(drag)
        size = QSize(self._image.width(), self._image.height())
        self._end_selection()
        self.selectionMade.emit(picture, size)

    def keyPressEvent(self, event):
        if self._selecting and event.key() == Qt.Key.Key_Escape:
            self.cancel_selection()
        else:
            super().keyPressEvent(event)

    def _draw_picture(self, painter):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        if self._rotated:
            painter.translate(self.width(), self.height())
            painter.rotate(180)
        painter.drawImage(self.rect(), self._image)
        painter.restore()

    def _draw_selection(self, painter):
        """The picture dimmed, with the box on it as it is: what is outside is not used"""
        painter.fillRect(self.rect(), DIM_COLOR)
        box, text = self._box_to_show()
        if box is None:
            return
        inside = box.toAlignedRect()
        painter.save()
        painter.setClipRect(inside)
        self._draw_picture(painter)
        painter.restore()
        painter.setPen(QPen(SELECTION_COLOR, 1))
        painter.drawRect(inside.adjusted(0, 0, -1, -1))
        metrics = painter.fontMetrics()
        label = QRect(inside.left(), inside.top(), metrics.horizontalAdvance(text) + 2 * OVERLAY_PADDING,
                      metrics.height() + 2 * OVERLAY_PADDING)
        label.moveTop(inside.top() - label.height() if inside.top() >= label.height() else inside.top())
        painter.fillRect(label, QColor(0, 0, 0, 190))
        painter.setPen(SELECTION_COLOR)
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#181818'))
        if self._image is not None:
            self._draw_picture(painter)
            if self._selecting:
                self._draw_selection(painter)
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
