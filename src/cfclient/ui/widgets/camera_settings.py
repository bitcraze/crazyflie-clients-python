#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
#     ||          ____  _ __
#  +------+      / __ )(_) /_______________ _____  ___
#  | 0xBC |     / __  / / __/ ___/ ___/ __ `/_  / / _ \
#  +------+    / /_/ / / /_/ /__/ /  / /_/ / / /_/  __/
#   ||  ||    /_____/_/\__/\___/_/   \__,_/ /___/\___/
#
#  Copyright (C) 2026 Bitcraze AB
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
The settings of the WiFi camera deck, grouped in an accordion. Every change is
reported through settingChanged(name, value), which is where the camera lib
should be hooked up.

All ranges and options below are placeholders until the lib defines them.
"""

import math

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStyle, QVBoxLayout, QWidget)

from cfclient.ui.widgets.accordion import Accordion
from cfclient.ui.widgets.info_label import InfoLabel
from cfclient.ui.widgets.segmented_control import Segment, SegmentedControl
from cfclient.utils.camera_deck import (CROP_HEIGHT_STEP, CROP_POSITION_STEP, CROP_WIDTH_STEP, EXPOSURE_MAX_US,
                                        EXPOSURE_MIN_US, GAIN_MAX, VIEW_HEIGHT,
                                        VIEW_WIDTH, Framing, valid_scales)
from cfclient.utils.crop_selection import MIN_CROP_HEIGHT, MIN_CROP_WIDTH, crop_to_selection, selection_to_crop

__author__ = 'Bitcraze AB'
__all__ = ['CameraSettingsPanel']

# The crop window is measured in the 1280 x 720 view of the sensor, (0, 0) is the top left corner. The position is
# even, the width a multiple of 16 and the height of 8 (more when the picture is scaled down), see camera_deck.py
DEFAULT_CROP = tuple(Framing.default().crop)
# The options are fractions of the crop window, so say that, a percentage reads as a share of the sensor
SELECT_AREA_TIP = 'Drag a box on the video to choose the crop window. Esc or a right click cancels.'
SELECT_AREA_NEEDS_VIDEO = 'Start the video to choose the crop window on it.'
OUTPUT_SCALE_NAMES = {1: 'same as crop', 2: '\u00bd of crop', 3: '\u2153 of crop', 4: '\u00bc of crop'}
CROP_TOOLTIPS = {
    'X': 'Where the window starts from the left edge of the view, in pixels (even numbers)',
    'Y': 'Where the window starts from the top edge of the view, in pixels (even numbers)',
    'W': 'Width of the window, in pixels (multiples of %d)' % CROP_WIDTH_STEP,
    'H': 'Height of the window, in pixels (multiples of %d)' % CROP_HEIGHT_STEP,
}
# The exposure slider goes in steps on a logarithmic scale, as the exposure goes from a fraction of a millisecond
# to 800 ms
EXPOSURE_SLIDER_STEPS = 1000
DEFAULT_EXPOSURE_US = 10000
# The limits on the frame rate that are offered, None is no limit
FRAME_RATE_LIMITS = [None, 30, 15, 10, 5]
# The gain of red and blue, in hundredths, as far as the deck can go
WB_GAIN_RANGE = (50, int(GAIN_MAX * 100))
# What the deck has so far, see camera_api.c of the firmware. The controls for the others are greyed out until it does,
# take the name out when a setting has been added to the firmware and the client.
UNAVAILABLE_SETTINGS = ('gain', 'saturation', 'sharpness', 'lens_shading_correction')
UNAVAILABLE_TOOLTIP = 'Not available in this firmware yet'
MESSAGE_SECONDS = 8
DISABLED_OPACITY = 0.4
SCROLLBAR_GAP = 10


def _info(works, affects=(), notes=()):
    """The text of an info popover. Every setting is described the same way: how it works, what it
    affects (including the other settings) and what is good to know, such as when it is used."""
    parts = ['<b>How it works</b><br>%s' % works]
    if affects:
        parts.append('<b>What it affects</b><br>' + '<br>'.join('\u2022 ' + text for text in affects))
    if notes:
        parts.append('<b>Good to know</b><br>' + '<br>'.join('\u2022 ' + text for text in notes))
    return '<br><br>'.join(parts)


# What each setting does and what it affects. Based on the deck's settings reference, so keep them in
# line with it (S numbers in the comments).
# S03
INFO_CROP = _info(
    'Chooses which part of the sensor is used, like a digital zoom that keeps full detail. X and Y are '
    'where the window starts (its top left corner) in the 1280 x 720 view, W and H are its width and height.',
    ['Field of view: a smaller window shows less.',
     'Scaled output resolution: the sizes on offer follow the crop window.',
     'WiFi: smaller frames are easier to send, but the camera\'s frame rate stays the same.'],
    ['The video restarts briefly when this changes.',
     'The position is even, the width a multiple of 16 and the height a multiple of 8. Other values snap to '
     'the nearest.'])
# S07
INFO_RESOLUTION = _info(
    'Shrinks the picture the deck sends, with the same field of view. The options are the crop window at '
    'full size and divided by 2, 3 or 4.',
    ['Detail: a smaller picture has less detail.',
     'WiFi: smaller frames are easier to send, so more of them get through on a weak connection.',
     'Frame rate: the camera\'s own frame rate is the most you get.'],
    ['Only sizes the camera can make are offered, which depends on the size of the crop window.',
     'The video restarts briefly when this changes.'])
# S12, S13
INFO_AUTO_EXPOSURE = _info(
    'Auto lets the camera choose exposure time and gain to keep the picture evenly bright. Manual keeps '
    'the brightness fixed, for repeatable measurements.',
    ['Brightness: in manual, the picture gets too dark or too bright when the light changes.',
     'Dim light: auto exposure can pick long exposures (motion blur, lower frame rate) or high gain '
     '(grain).'],
    ['Decides whether Exposure time, Gain and Anti-flicker are used.'])
# S14
INFO_EXPOSURE_TIME = _info(
    'How long the sensor collects light for each frame, from a fraction of a millisecond up to 800 ms.',
    ['Brightness: shorter is darker, so it needs more gain (grain). Longer is brighter and cleaner.',
     'Motion: longer exposures smear moving things.',
     'Frame rate: it drops once the exposure is longer than one frame (about 33 ms at 30 fps).'],
    ['The camera rounds it to a whole number of sensor rows, so it can end up a little different.',
     'Under mains-powered lights, use a multiple of 10 ms (50 Hz) or 8.3 ms (60 Hz) to avoid dark bands.',
     'Only used with manual exposure.'])
# S15
INFO_GAIN = _info(
    'Amplifies the signal after the light is collected, like turning up the volume. It adds no light.',
    ['Brightness: brightens a dark picture without extra motion blur.',
     'Noise: the noise is amplified too, so the picture gets grainy.'],
    ['Only used with manual exposure.'])
# S23
INFO_ANTI_FLICKER = _info(
    'Mains-powered lights pulse, which shows as dark bands in the picture. Anti-flicker keeps the '
    'exposure time at whole multiples of the pulse period (10 ms at 50 Hz, 8.3 ms at 60 Hz), which '
    'removes the bands.',
    ['Picture: no dark bands under mains-powered lights.',
     'Exposure: the steps are coarse, so auto exposure relies more on gain (grain).'],
    ['Choose the mains frequency where you fly: 50 Hz in Europe, 60 Hz in North America.',
     'Not needed outdoors in daylight.',
     'Only used with auto exposure. With manual exposure, set the exposure time yourself.'])
INFO_FORCE_MIN_EXPOSURE = _info(
    'With anti-flicker on, auto exposure can still pick an exposure shorter than one flicker period (10 ms at '
    '50 Hz, 8.3 ms at 60 Hz). This setting stops it from going shorter.',
    ['Picture: no dark bands, also in bright light.',
     'Brightness: a very bright scene can get overexposed, as the exposure cannot go below one period.'],
    ['Only used with auto exposure and anti-flicker.'])
INFO_FRAME_RATE = _info(
    'Sets the most frames per second the camera makes. The camera runs slower than the limit when the crop '
    'window cannot go that fast, or when the exposure is longer than one frame. It never runs faster.',
    ['WiFi: fewer frames means less data to send, which helps on a weak connection.',
     'Smoothness: a lower frame rate looks less smooth.',
     'Exposure: an exposure longer than one frame lowers the frame rate below the limit.'],
    ['The frame rate the camera runs at now is shown next to the title.',
     'A limit above what the camera can do has no effect.'])
# S40, S110
INFO_COLOR_MODE = _info(
    'Grayscale sends a black and white picture instead of a color one.',
    ['WiFi: it should need less data than color, which helps on a weak connection.',
     'Color saturation: not used in grayscale.',
     'White balance: still changes the brightness, so it still matters.'],
    ['Suits computer vision that only uses brightness.',
     'The video restarts briefly when this changes.'])
# S26
INFO_WHITE_BALANCE = _info(
    'Corrects the color of the light so that white looks white. Auto adapts when you move between '
    'lights. Manual keeps the colors fixed.',
    ['Colors: auto can shift them when one color fills the view, manual gives a tint if the light '
     'changes.',
     'Brightness: it also changes the brightness, so it matters in grayscale too.'],
    ['Manual suits fixed lighting.',
     'Decides whether the red and blue gains are used.',
     'Applied before color saturation.'])
# S27
INFO_GAIN_RED = _info(
    'Boosts or reduces red relative to green.',
    ['Colors: raise it to warm up a bluish picture.'],
    ['Only used with manual white balance.'])
INFO_GAIN_BLUE = _info(
    'Boosts or reduces blue relative to green.',
    ['Colors: raise it to cool down a yellowish picture.'],
    ['Only used with manual white balance.'])
# S30
INFO_SATURATION = _info(
    'Sets how vivid the colors are: 0% is gray, 100% is the normal strength and higher is more intense.',
    ['Colors: changes their strength, not the brightness.'],
    ['Applied after white balance.',
     'Not used in grayscale.'])
# S33
INFO_SHARPNESS = _info(
    'Makes edges look crisper by boosting the contrast along them.',
    ['Detail: higher values help marker and tag detection. Lower values give a softer picture, which '
     'suits noisy, low-light scenes.',
     'Noise: higher values amplify it and draw bright or dark halos along edges.',
     'WiFi: sharper pictures compress worse, so the frames get larger, which matters on a weak connection.'])
# S36
INFO_LENS_SHADING = _info(
    'Brightens the corners of the picture to cancel the darkening that the lens causes (vignetting).',
    ['Brightness: it becomes even across the frame.',
     'Noise: it becomes more visible in the corners.'],
    ['The correction has to be calibrated for each lens: a wrong calibration gives over-bright corners '
     'or colored edges.'])


def _wrap(layout):
    """Put a layout in a widget, so that the whole row can be enabled/disabled"""
    layout.setContentsMargins(0, 0, 0, 0)
    widget = QWidget()
    widget.setLayout(layout)
    return widget


def _set_row_enabled(widget, enabled):
    """Enable or disable a row, fading it when disabled as Qt's own disabled look is subtle.
    The info icons stay usable, as the explanation of a setting is most needed when it is not available.
    A row of a setting that the firmware does not have yet, or of a panel that is locked, stays disabled."""
    if widget.property('unavailable') or widget.property('locked'):
        enabled = False
    selection_button = widget.findChild(QPushButton, 'selectAreaButton')
    effect = widget.graphicsEffect()
    if effect is None:
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(1.0 if enabled else DISABLED_OPACITY)
    for child in widget.findChildren(QWidget):
        if not isinstance(child, InfoLabel):
            child.setEnabled(enabled)
    if selection_button is not None:
        # Selecting on the video needs the video: the panel says when there is one
        selection_button.setEnabled(enabled and bool(selection_button.property('available')))


def _mark_unavailable(widget):
    """The firmware does not have this setting yet: the row is greyed out and says so"""
    widget.setProperty('unavailable', True)
    widget.setToolTip(UNAVAILABLE_TOOLTIP)
    _set_row_enabled(widget, False)


def _mark_available(widget):
    widget.setProperty('unavailable', False)
    widget.setToolTip('')


def _set_row_tooltip(widget, text):
    if not widget.property('unavailable'):
        widget.setToolTip(text)


def exposure_us(position):
    """The exposure in microseconds at a position of the exposure slider, it goes in steps on a logarithmic scale"""
    return round(EXPOSURE_MIN_US * (EXPOSURE_MAX_US / EXPOSURE_MIN_US) ** (position / EXPOSURE_SLIDER_STEPS))


def exposure_position(microseconds):
    """The position of the exposure slider for an exposure in microseconds"""
    microseconds = min(max(microseconds, EXPOSURE_MIN_US), EXPOSURE_MAX_US)
    return round(math.log(microseconds / EXPOSURE_MIN_US) / math.log(EXPOSURE_MAX_US / EXPOSURE_MIN_US)
                 * EXPOSURE_SLIDER_STEPS)


def format_exposure(microseconds):
    if microseconds < 1000:
        return '%d \u00b5s' % microseconds
    if microseconds < 10000:
        return '%.1f ms' % (microseconds / 1000)
    return '%d ms' % round(microseconds / 1000)


def _label(text, info=None):
    """A row's label, followed by an info icon that explains the setting when there is a description"""
    row = QHBoxLayout()
    row.setSpacing(4)
    label = QLabel(text)
    # Keep the icon next to the text, also in rows where the label has the whole width
    label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
    row.addWidget(label)
    if info:
        row.addWidget(InfoLabel(info, None, InfoLabel.Position.INLINE))
    return row


def _current_text(control):
    """The text of the selected segment of a control made by CameraSettingsPanel._segmented"""
    return control.texts[control.current_index()]


def _inline_row(text, control, info=None):
    """A label on the left and its control on the right"""
    row = QHBoxLayout()
    row.addLayout(_label(text, info))
    row.addStretch()
    row.addWidget(control)
    return _wrap(row)


def _stacked_row(text, control, info=None):
    """A label with its control below"""
    column = QVBoxLayout()
    column.addLayout(_label(text, info))
    column.addWidget(control)
    return _wrap(column)


class CameraSettingsPanel(QWidget):
    settingChanged = pyqtSignal(str, object)
    # The user wants to choose the crop window on the video (True), or does not any more (False)
    selectAreaToggled = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)

        # While the controls are set from the deck, nothing is sent back
        self._loading = False
        self._controls = {}       # setting name -> the control (a segmented control or a slider)
        self._rows = {}           # setting name -> the row, to grey it out
        self._refreshers = []     # redo the enabling of the rows of a section
        self._unavailable = set(UNAVAILABLE_SETTINGS)
        self._set_framing = None
        self._select_button = None
        self._current_crop = lambda: DEFAULT_CROP
        self._apply_crop = None
        self._locked = False
        self._lock_tip = ''

        self._accordion = Accordion()
        self._add_framing()
        self._add_exposure()
        self._add_colour()
        self._add_image_quality()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._accordion)
        # Let the group box show through, otherwise the area gets its own slightly different color
        self._accordion.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self._scroll_bar = scroll.verticalScrollBar()
        self._scroll_bar.rangeChanged.connect(self._update_scroll_padding)
        self._update_scroll_padding()

        # A short message about the last problem with a setting, it goes away after a while
        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setVisible(False)
        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.timeout.connect(lambda: self._message.setVisible(False))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._message)
        layout.addWidget(scroll)
        self.set_unavailable(())

    def set_selection_available(self, available):
        """Say whether there is a video to choose the crop window on, which is what the Select area button needs"""
        button = self._select_button
        button.setProperty('available', available)
        row = self._rows['framing']
        button.setEnabled(available and not row.property('locked') and not row.property('unavailable'))
        button.setToolTip(SELECT_AREA_TIP if available else SELECT_AREA_NEEDS_VIDEO)
        if not available:
            self.set_selecting(False)

    def set_selecting(self, selecting):
        """Show that the user is choosing on the video or is not, without telling anybody"""
        self._select_button.blockSignals(True)
        self._select_button.setChecked(selecting)
        self._select_button.blockSignals(False)

    def snap_selection(self, rect, picture_size):
        """A box drawn on the picture as the deck will make it: the box (x, y, width, height, in pixels of the
        picture) and a text for its size. For showing it while it is drawn."""
        crop = self._current_crop()
        window = selection_to_crop(rect, picture_size, crop)
        return crop_to_selection(window, picture_size, crop), '%d x %d' % window[2:]

    def apply_selection(self, rect, picture_size):
        """Use a box drawn on the picture as the crop window. Nothing happens if it is the window that is set."""
        crop = self._current_crop()
        window = selection_to_crop(rect, picture_size, crop)
        if window != crop and self._apply_crop is not None:
            self._apply_crop(window)

    def set_unavailable(self, names):
        """Grey out the settings the camera deck does not have, besides the ones the firmware has not got in
        any version yet. The rest are available."""
        self._unavailable = set(UNAVAILABLE_SETTINGS) | set(names)
        for name, row in self._rows.items():
            if name in self._unavailable:
                _mark_unavailable(row)
            else:
                _mark_available(row)
        self._frame_rate_label.setVisible('frame_rate' not in self._unavailable)
        for refresh in self._refreshers:
            refresh()
        self._apply_lock_tip()

    def set_locked(self, locked, tip=''):
        """Lock the controls, for when the settings cannot be changed. The sections can still be opened and the info
        icons read, to see what there is, and the values are still shown. The tip says why it is locked."""
        self._locked = locked
        self._lock_tip = tip
        for row in self._rows.values():
            row.setProperty('locked', locked)
            _set_row_enabled(row, True)
        for refresh in self._refreshers:
            refresh()
        self._apply_lock_tip()

    def _apply_lock_tip(self):
        for row in self._rows.values():
            if not row.property('unavailable'):
                row.setToolTip(self._lock_tip if self._locked else '')

    def set_values(self, values):
        """Show the values the camera deck has, a dict of the setting names of camera_deck.py. Nothing is sent."""
        self._loading = True
        try:
            for name, value in values.items():
                self._show_value(name, value)
        finally:
            self._loading = False

    def _show_value(self, name, value):
        control = self._controls.get(name)
        if name == 'framing':
            if self._set_framing is not None:
                self._set_framing(value)
        elif name == 'exposure_time':
            control.setValue(exposure_position(value))
        elif name == 'frame_rate':
            self._frame_rate_label.setText('Now %d fps' % value)
        elif name == 'max_frame_rate' and control is not None:
            # A limit that is not on offer, set by something else, is shown as the nearest one
            nearest = min(control.values, key=lambda limit: abs((limit or 1000) - (value or 1000)))
            control.set_current_index(control.values.index(nearest))
        elif name in ('wb_gain_red', 'wb_gain_blue'):
            control.setValue(min(max(round(value * 100), WB_GAIN_RANGE[0]), WB_GAIN_RANGE[1]))
        elif control is not None and value in control.values:
            control.set_current_index(control.values.index(value))

    def show_message(self, text):
        """A short message about a problem, which goes away after a while"""
        self._message.setText(text[:1].upper() + text[1:])
        self._message.setVisible(bool(text))
        self._message_timer.start(MESSAGE_SECONDS * 1000)

    def _update_scroll_padding(self, *_):
        """Keep the contents clear of the scroll bar. Some styles draw it on top of the contents
        instead of next to them, so then it needs room for the bar as well."""
        padding = 0
        if self._scroll_bar.maximum() > 0:
            padding = SCROLLBAR_GAP
            if self.style().styleHint(QStyle.StyleHint.SH_ScrollBar_Transient, None, self._scroll_bar):
                padding += self._scroll_bar.sizeHint().width()
        self._accordion.layout().setContentsMargins(0, 0, padding, 0)

    def _emit(self, name, value):
        if not self._loading:
            self.settingChanged.emit(name, value)

    def _segmented(self, name, options, values=None):
        control = SegmentedControl()
        control.set_segments([Segment(text) for text in options])
        control.texts = list(options)  # for current_text(), the control only knows the index
        values = values if values is not None else options
        control.currentIndexChanged.connect(lambda i: self._emit(name, values[i]))
        control.values = list(values)  # to set it from a value of the setting
        self._controls[name] = control
        return control

    def _slider(self, name, text, low, high, value, to_text, scale=1, info=None, page_step=None, to_value=None):
        """A label with the current value on the right and a slider below.
        The slider works in integers, the emitted value is divided by scale, or made by to_value."""
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(value)
        if page_step is not None:
            # How far a click next to the handle moves it, Qt's default of 10 is too much for short ranges
            slider.setPageStep(page_step)

        value_label = QLabel(to_text(value))
        head = QHBoxLayout()
        head.addLayout(_label(text, info))
        head.addStretch()
        head.addWidget(value_label)

        column = QVBoxLayout()
        column.addLayout(head)
        column.addWidget(slider)

        def changed(v):
            value_label.setText(to_text(v))
            self._emit(name, to_value(v) if to_value else v if scale == 1 else v / scale)

        slider.valueChanged.connect(changed)
        self._controls[name] = slider
        return _wrap(column), slider

    def _add_framing(self):
        section = self._accordion.add_section('Framing', '')

        # Two per row, four in a row is too wide for the panel with some themes and fonts
        spin_boxes = []
        steps = (CROP_POSITION_STEP, CROP_POSITION_STEP, CROP_WIDTH_STEP, CROP_HEIGHT_STEP)
        crop = QGridLayout()
        for index, (label, value, step) in enumerate(zip(('X', 'Y', 'W', 'H'), DEFAULT_CROP, steps)):
            box = QSpinBox()
            box.setSingleStep(step)
            box.setRange(0, VIEW_WIDTH)
            box.setValue(value)
            box.setMinimumWidth(0)
            # Snap typed values when the entry is done, not after every digit, or typing 100 would
            # become 0 after the first digit
            box.setKeyboardTracking(False)
            spin_boxes.append(box)
            label_widget = QLabel(label)
            for widget in (label_widget, box):
                widget.setToolTip(CROP_TOOLTIPS[label])
            row, column = divmod(index, 2)
            crop.addWidget(label_widget, row, column * 2)
            crop.addWidget(box, row, column * 2 + 1)
            crop.setColumnStretch(column * 2 + 1, 1)
        x, y, w, h = spin_boxes

        reset = QPushButton('Reset')
        reset.setToolTip('Go back to the default window, %d x %d' % DEFAULT_CROP[2:])
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        select = QPushButton('Select area')
        select.setObjectName('selectAreaButton')
        select.setCheckable(True)
        select.setProperty('available', False)
        select.setEnabled(False)
        select.setCursor(Qt.CursorShape.PointingHandCursor)
        select.setToolTip(SELECT_AREA_NEEDS_VIDEO)
        select.toggled.connect(self.selectAreaToggled.emit)
        self._select_button = select
        head = _label('Sensor crop window', INFO_CROP)
        head.addStretch()
        head.addWidget(select)
        head.addWidget(reset)
        column = QVBoxLayout()
        column.addLayout(head)
        column.addWidget(_wrap(crop))
        crop_row = _wrap(column)
        self._rows['framing'] = crop_row
        section.content_layout.addWidget(crop_row)

        resolution = QComboBox()
        resolution_row = _stacked_row('Scaled output resolution', resolution, INFO_RESOLUTION)
        section.content_layout.addWidget(resolution_row)
        self._rows['framing_resolution'] = resolution_row
        # The picture is scaled down by a whole number, the same on both axes to keep its proportions. Only the
        # numbers that the window size allows are offered, as the deck turns down the others.

        def update_limits():
            """Snap to what the deck accepts (a typed number goes to the nearest step), and keep the window
            inside the view"""
            for box in spin_boxes:
                box.blockSignals(True)
            values = [(box.value() + step // 2) // step * step for box, step in zip(spin_boxes, steps)]
            left = min(values[0], VIEW_WIDTH - MIN_CROP_WIDTH)
            top = min(values[1], VIEW_HEIGHT - MIN_CROP_HEIGHT)
            max_width = (VIEW_WIDTH - left) // CROP_WIDTH_STEP * CROP_WIDTH_STEP
            max_height = (VIEW_HEIGHT - top) // CROP_HEIGHT_STEP * CROP_HEIGHT_STEP
            width = min(max(values[2], MIN_CROP_WIDTH), max_width)
            height = min(max(values[3], MIN_CROP_HEIGHT), max_height)
            x.setRange(0, VIEW_WIDTH - MIN_CROP_WIDTH)
            y.setRange(0, VIEW_HEIGHT - MIN_CROP_HEIGHT)
            w.setRange(MIN_CROP_WIDTH, max_width)
            h.setRange(MIN_CROP_HEIGHT, max_height)
            for box, value in zip(spin_boxes, (left, top, width, height)):
                box.setValue(value)
            for box in spin_boxes:
                box.blockSignals(False)

        def update_resolutions():
            previous = resolution.currentData() or 1
            scales = valid_scales(w.value(), h.value())
            resolution.blockSignals(True)
            resolution.clear()
            for scale in scales:
                size = (w.value() // scale, h.value() // scale)
                resolution.addItem('%d x %d  (%s)' % (size + (OUTPUT_SCALE_NAMES[scale],)), scale)
            resolution.setCurrentIndex(max(0, scales.index(previous) if previous in scales else 0))
            resolution.blockSignals(False)

        def announce_framing():
            scale = resolution.currentData()
            if scale is None:
                return
            section.set_summary('%d x %d' % (w.value() // scale, h.value() // scale))
            # The crop window and the scale are set together, so they are told together
            self._emit('framing', (tuple(b.value() for b in spin_boxes), scale))

        def crop_changed(_=None):
            update_limits()
            update_resolutions()
            reset.setEnabled(tuple(b.value() for b in spin_boxes) != DEFAULT_CROP)
            announce_framing()

        def apply_crop(window):
            """Set a window and tell the deck, as when the numbers are typed"""
            for box, value in zip(spin_boxes, window):
                box.blockSignals(True)
                box.setRange(0, VIEW_WIDTH)  # the current limits depend on the old window
                box.setValue(value)
                box.blockSignals(False)
            crop_changed()

        def reset_crop():
            apply_crop(DEFAULT_CROP)

        def set_framing(framing):
            """Show the framing the deck has, without sending anything"""
            for box, value in zip(spin_boxes, framing.crop):
                box.blockSignals(True)
                box.setRange(0, VIEW_WIDTH)  # the limits depend on the old window
                box.setValue(value)
                box.blockSignals(False)
            update_limits()
            scale = framing.scale[0] if framing.scale[0] == framing.scale[1] else 1
            update_resolutions_to(scale)
            reset.setEnabled(tuple(b.value() for b in spin_boxes) != DEFAULT_CROP)
            size = (w.value() // resolution.currentData(), h.value() // resolution.currentData())
            section.set_summary('%d x %d' % size)

        def update_resolutions_to(scale):
            update_resolutions()
            index = resolution.findData(scale)
            resolution.blockSignals(True)
            resolution.setCurrentIndex(max(index, 0))
            resolution.blockSignals(False)

        self._set_framing = set_framing
        self._apply_crop = apply_crop
        self._current_crop = lambda: tuple(b.value() for b in spin_boxes)

        update_limits()
        update_resolutions()
        reset.setEnabled(False)
        section.set_summary('%d x %d' % (w.value() // resolution.currentData(), h.value() // resolution.currentData()))
        for box in spin_boxes:
            box.valueChanged.connect(crop_changed)
        reset.clicked.connect(reset_crop)
        resolution.currentIndexChanged.connect(lambda _: announce_framing())

    def _add_exposure(self):
        section = self._accordion.add_section('Exposure', 'Auto')
        layout = section.content_layout

        auto = self._segmented('auto_exposure', ['Auto', 'Manual'], [True, False])
        auto_row = _inline_row('Exposure mode', auto, INFO_AUTO_EXPOSURE)
        self._rows['auto_exposure'] = auto_row
        layout.addWidget(auto_row)

        exposure_time, _ = self._slider('exposure_time', 'Exposure time', 0, EXPOSURE_SLIDER_STEPS,
                                        exposure_position(DEFAULT_EXPOSURE_US),
                                        lambda v: format_exposure(exposure_us(v)), info=INFO_EXPOSURE_TIME,
                                        page_step=EXPOSURE_SLIDER_STEPS // 20, to_value=exposure_us)
        gain, _ = self._slider('gain', 'Gain', 100, 1600, 200, lambda v: '%.2f×' % (v / 100), scale=100,
                               info=INFO_GAIN)
        self._rows['exposure_time'] = exposure_time
        self._rows['gain'] = gain
        layout.addWidget(exposure_time)
        layout.addWidget(gain)

        anti_flicker = self._segmented('anti_flicker', ['Off', '50 Hz', '60 Hz'], ['off', '50hz', '60hz'])
        anti_flicker_row = _inline_row('Anti-flicker', anti_flicker, INFO_ANTI_FLICKER)
        self._rows['anti_flicker'] = anti_flicker_row
        layout.addWidget(anti_flicker_row)

        force_min = self._segmented('anti_flicker_force_min', ['Any', 'Flicker period'], [False, True])
        force_min_row = _inline_row('Shortest exposure', force_min, INFO_FORCE_MIN_EXPOSURE)
        self._rows['anti_flicker_force_min'] = force_min_row
        layout.addWidget(force_min_row)

        frame_rate = self._segmented('max_frame_rate', ['No limit', '30', '15', '10', '5'], FRAME_RATE_LIMITS)
        # The frame rate the camera runs at now, which is not the limit: it is lower when the exposure is long
        self._frame_rate_label = QLabel()
        head = QHBoxLayout()
        head.addLayout(_label('Frame rate limit', INFO_FRAME_RATE))
        head.addStretch()
        head.addWidget(self._frame_rate_label)
        column = QVBoxLayout()
        column.addLayout(head)
        column.addWidget(frame_rate)
        frame_rate_row = _wrap(column)
        self._rows['max_frame_rate'] = frame_rate_row
        layout.addWidget(frame_rate_row)

        def update():
            is_auto = auto.current_index() == 0
            _set_row_enabled(exposure_time, not is_auto)
            _set_row_enabled(gain, not is_auto)
            for widget in (exposure_time, gain):
                _set_row_tooltip(widget, 'Exposure time and gain are set automatically' if is_auto else '')
            # Anti-flicker only limits the exposure times that auto exposure picks
            _set_row_enabled(anti_flicker_row, is_auto)
            _set_row_tooltip(anti_flicker_row, 'Only used with auto exposure' if not is_auto else '')
            # The shortest exposure is one flicker period when anti-flicker is on
            flicker_on = anti_flicker.current_index() != 0
            _set_row_enabled(force_min_row, is_auto and flicker_on)
            _set_row_tooltip(force_min_row, '' if is_auto and flicker_on else 'Only used with auto exposure and '
                                                                              'anti-flicker')
            summary = _current_text(auto)
            if is_auto and 'anti_flicker' not in self._unavailable:
                # Name the anti-flicker setting, "Auto · Off" does not say what is off
                flicker = 'off' if anti_flicker.current_index() == 0 else _current_text(anti_flicker)
                summary = '%s · Anti-flicker %s' % (summary, flicker)
            section.set_summary(summary)

        auto.currentIndexChanged.connect(lambda _: update())
        anti_flicker.currentIndexChanged.connect(lambda _: update())
        self._refreshers.append(update)
        update()

    def _add_colour(self):
        section = self._accordion.add_section('Color', 'Auto WB')
        layout = section.content_layout

        color_mode = self._segmented('color_mode', ['Color', 'Grayscale'], ['color', 'grayscale'])
        color_row = _inline_row('Color mode', color_mode, INFO_COLOR_MODE)
        self._rows['color_mode'] = color_row
        layout.addWidget(color_row)

        auto = self._segmented('auto_white_balance', ['Auto', 'Manual'], [True, False])
        auto_row = _inline_row('White balance mode', auto, INFO_WHITE_BALANCE)
        self._rows['auto_white_balance'] = auto_row
        layout.addWidget(auto_row)

        gain_widgets = []
        # Only red and blue, white balance adjusts them relative to green
        for colour, info in (('Red', INFO_GAIN_RED), ('Blue', INFO_GAIN_BLUE)):
            widget, _ = self._slider('wb_gain_%s' % colour.lower(), '%s gain' % colour, *WB_GAIN_RANGE, 100,
                                     lambda v: '%.2f×' % (v / 100), scale=100, info=info)
            gain_widgets.append(widget)
            self._rows['wb_gain_%s' % colour.lower()] = widget
            layout.addWidget(widget)

        saturation, _ = self._slider('saturation', 'Color saturation', 0, 200, 100, lambda v: '%d%%' % v, scale=100,
                                     info=INFO_SATURATION)
        self._rows['saturation'] = saturation
        layout.addWidget(saturation)

        def update():
            is_auto = auto.current_index() == 0
            for widget in gain_widgets:
                _set_row_enabled(widget, not is_auto)
                _set_row_tooltip(widget, 'White balance gains are set automatically' if is_auto else '')
            section.set_summary('Auto WB' if is_auto else 'Manual WB')

        def update_color_mode():
            # Saturation only scales the color information, which grayscale leaves out
            is_color = color_mode.current_index() == 0
            _set_row_enabled(saturation, is_color)
            _set_row_tooltip(saturation, '' if is_color else 'Not used in grayscale')

        auto.currentIndexChanged.connect(lambda _: update())
        color_mode.currentIndexChanged.connect(lambda _: update_color_mode())
        self._refreshers.extend((update, update_color_mode))
        update_color_mode()
        update()

    def _add_image_quality(self):
        section = self._accordion.add_section('Image Quality', '')
        layout = section.content_layout

        sharpness, slider = self._slider('sharpness', 'Sharpness', -2, 2, 0, lambda v: '%+d' % v if v else '0',
                                         info=INFO_SHARPNESS, page_step=1)
        self._rows['sharpness'] = sharpness
        layout.addWidget(sharpness)

        lens_shading = self._segmented('lens_shading_correction', ['Off', 'On'], [False, True])
        lens_shading_row = _inline_row('Lens shading correction', lens_shading, INFO_LENS_SHADING)
        self._rows['lens_shading_correction'] = lens_shading_row
        layout.addWidget(lens_shading_row)

        def update(*_):
            parts = []
            if 'sharpness' not in self._unavailable:
                parts.append('Sharpness %d' % slider.value())
            if 'lens_shading_correction' not in self._unavailable:
                parts.append('Lens shading %s' % _current_text(lens_shading))
            section.set_summary(' · '.join(parts))

        slider.valueChanged.connect(update)
        lens_shading.currentIndexChanged.connect(update)
        self._refreshers.append(update)
        update()
