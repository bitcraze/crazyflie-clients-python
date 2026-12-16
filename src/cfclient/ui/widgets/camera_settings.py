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

The color matrix, the gamma curve and the lens shading gains are not in it, they are tables of numbers for tuning,
which a settings file can carry (see camera_settings_file.py).
"""

import math

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStyle, QVBoxLayout, QWidget)

from cfclient.ui.widgets.accordion import Accordion
from cfclient.ui.widgets.info_label import InfoLabel
from cfclient.ui.widgets.segmented_control import Segment, SegmentedControl
from cfclient.utils.camera_deck import (AE_DEFAULTS, AE_PERIODS_MAX, AE_PERIODS_MIN, AE_RANGE_MAX, AE_SPEED_MAX,
                                        AE_TARGET_MAX, AE_ZONE_COUNT, AE_ZONE_WEIGHT_MAX, AWB_FINE_SPEED_MAX,
                                        AWB_MAX_BRIGHTNESS_MAX, AWB_MIN_BRIGHTNESS_MAX, AWB_SPEED_MAX,
                                        AWB_TOLERANCE_MAX, CROP_HEIGHT_STEP,
                                        CROP_POSITION_STEP, CROP_WIDTH_STEP, DEFAULT_FRAMING, EXPOSURE_MAX_US,
                                        GAIN_ANALOG_MAX, GAIN_ANALOG_MIN, GAIN_ANALOG_UNIT,
                                        GAIN_DIGITAL_VALUES, GAIN_MAX, JPEG_QUALITY_MAX, JPEG_QUALITY_MIN,
                                        NOISE_REDUCTION_STRENGTH_MAX,
                                        PICTURE_DEFAULTS, SATURATION_MAX, SHARPNESS_MAX, VIEW_HEIGHT,
                                        VIEW_WIDTH, crop_steps, valid_scales)
from cfclient.utils.crop_selection import crop_to_selection, min_crop, selection_to_crop

__author__ = 'Bitcraze AB'
__all__ = ['CameraSettingsPanel']

# The crop window is measured in the 1280 x 720 view of the sensor, (0, 0) is the top left corner. The position is
# even, the width a multiple of 16 and the height of 8 (more when the picture is scaled down), see camera_deck.py
DEFAULT_CROP = tuple(DEFAULT_FRAMING.crop)
# The options are fractions of the crop window, so say that, a percentage reads as a share of the sensor
SELECT_AREA_TIP = 'Drag a box on the video to choose the crop window. Esc or a right click cancels.'
SELECT_AREA_NEEDS_VIDEO = 'Start the video to choose the crop window on it.'
OUTPUT_SCALE_NAMES = {1: 'same as crop', 2: '\u00bd of crop', 3: '\u2153 of crop', 4: '\u00bc of crop'}
# When columns or rows are skipped or binned the picture is smaller than the crop to start with
OUTPUT_SCALE_NAMES_REDUCED = {1: 'not scaled', 2: '\u00bd scale', 3: '\u2153 scale', 4: '\u00bc scale'}
CROP_TOOLTIPS = {
    'X': 'Where the window starts from the left edge of the view, in pixels (even numbers)',
    'Y': 'Where the window starts from the top edge of the view, in pixels (even numbers)',
    'W': 'Width of the window, in pixels (multiples of %d)' % CROP_WIDTH_STEP,
    'H': 'Height of the window, in pixels (multiples of %d)' % CROP_HEIGHT_STEP,
}
# The exposure slider goes in steps on a logarithmic scale, as the exposure goes from a fraction of a millisecond
# to 800 ms
EXPOSURE_SLIDER_STEPS = 1000
# Where the exposure slider starts, as its scale is logarithmic and cannot start at 0. It is below one sensor row, so
# the deck makes it one row and the slider shows what the deck uses.
EXPOSURE_SLIDER_MIN_US = 10
DEFAULT_EXPOSURE_US = 10000
# The limits on the frame rate that are offered, None is no limit
FRAME_RATE_LIMITS = [None, 30, 15, 10, 5]
# The gain of red and blue, in hundredths, as far as the deck can go
WB_GAIN_RANGE = (50, int(GAIN_MAX * 100))
UNAVAILABLE_TOOLTIP = 'Not available in this firmware yet'
MESSAGE_SECONDS = 8
STORE_SAVE_TIP = ('Store the settings the deck has now in the Crazyflie, which sets them each time the deck comes up. '
                  'Only what is not the default is stored.')
STORE_RESET_TIP = 'Delete what is stored in the Crazyflie and set the defaults on the deck now'
STORE_IMPORT_TIP = 'Set the settings of a file on the deck, and store them in the Crazyflie if you want'
STORE_EXPORT_TIP = 'Write the settings the deck has now to a file'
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
INFO_ORIENTATION = _info(
    'Mirror swaps left and right, flip swaps top and bottom. Both are off for the upright picture, turn them on '
    'when the camera deck is mounted the other way up or looks into a mirror.',
    ['Crop window: it is taken after mirroring and flipping, so the same window can show another part of the '
     'scene when either one changes.',
     'Recordings and screenshots: they show the picture as it is sent.'],
    ['Both on is the same as turning the picture half a turn.'])
INFO_SKIP = _info(
    'The sensor reads only every 2nd, 3rd or 4th column or row of the crop window and leaves the others out, so '
    'the picture is smaller with the same field of view. Columns and rows are set apart.',
    ['Frame rate: skipping rows makes the sensor read less, so the camera can send more frames per second.',
     'Detail: what is left out is lost, thin lines can look jagged. Binning blends instead, so it looks smoother.',
     'Crop window: its width and height have to be multiples of 16 and 8 times the skip (and the binning), so '
     'they are rounded to those.',
     'Scaled output resolution: it is smaller still by the factor chosen there.'],
    ['Skipping only columns or only rows changes the proportions of the picture.',
     'Skipping columns is not possible together with binning. With the newest camera deck firmware, skipping rows '
     'is not either.',
     'The video restarts briefly when this changes.'])
INFO_BINNING = _info(
    'The sensor blends every two neighbouring columns into one, so the picture is half as wide with the same '
    'field of view, and less noisy than when columns are skipped.',
    ['Crop window: its width has to be a multiple of 32, and the sizes on offer follow it.',
     'Skip: columns cannot be skipped at the same time. Rows can, except with the newest camera deck firmware. '
     'Binning takes columns only, so skipping rows by 2 as well keeps the proportions where it is allowed.',
     'Scaled output resolution: a quarter needs the crop to start at a multiple of 16.'],
    ['The picture is narrower than it is tall in proportion unless rows are skipped by 2.',
     'The video restarts briefly when this changes.'])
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
    ['The camera rounds it to a whole number of sensor rows, so it can end up a little different. The shortest is '
     'one row, a few tens of microseconds.',
     'Under mains-powered lights, use a multiple of 10 ms (50 Hz) or 8.3 ms (60 Hz) to avoid dark bands.',
     'Only used with manual exposure.'])
# S15
INFO_GAIN = _info(
    'Amplifies the signal of the sensor before the picture is made, like turning up the volume. It adds no light.',
    ['Brightness: brightens a dark picture without extra motion blur.',
     'Noise: the noise is amplified too, so the picture gets grainy.'],
    ['Only used with manual exposure.',
     'The sensor has the gains in steps, so the value you set is rounded to the nearest one.'])
INFO_GAIN_DIGITAL = _info(
    'Amplifies the finished picture by 1, 2 or 4 times. Like the analog gain it adds no light.',
    ['Brightness: brightens a picture that the analog gain cannot brighten enough.',
     'Noise: the noise is amplified too, and the steps are coarse.'],
    ['Only used with manual exposure.', 'Use the analog gain first.'])
INFO_AE_TARGET = _info(
    'The brightness, from 0 to 255, that auto exposure tries to give the picture.',
    ['Picture: a higher target gives a brighter picture.',
     'Exposure and gain: a brighter picture needs a longer exposure or more gain, which gives more blur or grain.'],
    ['Only used with auto exposure.',
     'The brightness that the camera measures now is shown above, also with manual exposure.'])
INFO_AE_SPEED = _info(
    'How quickly auto exposure reacts when the light changes: 0 is the slowest and 15 the fastest.',
    ['Fast: the picture follows the light quickly, and can jump in brightness.',
     'Slow: a steadier picture, which is slower to catch up.'],
    ['Only used with auto exposure.', 'It is the scale of the sensor itself.'])
INFO_AE_DETECT = _info(
    'How far the brightness has to be from the target before auto exposure starts to adjust.',
    ['Small: it reacts to small changes, so it adjusts more often.',
     'Large: it ignores small changes, so the picture is steadier but can stay further from the target.'],
    ['Only used with auto exposure.'])
INFO_AE_CONVERGE = _info(
    'How close to the target the brightness has to get before auto exposure stops adjusting.',
    ['Small: it adjusts until it is close to the target, which can take longer.',
     'Large: it stops earlier, which is steadier but less exact.'],
    ['Only used with auto exposure.',
     'A range wider than the one above is accepted, and then it decides both.'])
INFO_AE_PERIODS = _info(
    'The longest exposure that auto exposure may use, in flicker periods of the mains: 10 ms at 50 Hz and 8.3 ms at '
    '60 Hz, also when anti-flicker is off.',
    ['Motion blur: a shorter limit gives less blur, but more gain (grain) in the dark.',
     'Frame rate: a long exposure lowers it.'],
    ['Only used with auto exposure.',
     'Whole periods only, so the limit cannot bring back the flicker bands when anti-flicker is on.'])
INFO_AE_ZONES = _info(
    'Auto exposure measures the brightness in a grid of 4 x 4 zones. A zone with a higher weight counts more, and 0 '
    'leaves it out. Click a zone to raise its weight, right click to lower it.',
    ['Picture: what counts is exposed right, for example the middle, or the ground and not the sky.'],
    ['Only used with auto exposure.', 'Only the ratio between the weights counts, and at least one zone has to count.',
     'For a crop narrower than 256 pixels the grid lies over lines that are wider than the picture.'])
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
INFO_AWB_SCENE = _info(
    'The average red, green and blue that auto white balance looks at, before the white balance gains.',
    ['Nothing, it is only read.'],
    ['It is measured also with manual white balance.'])
INFO_AWB_SPEED = _info(
    'How big steps auto white balance takes while red or blue is far from green. Higher is faster.',
    ['Colors: fast follows a change of light quickly, and can make the colors jump.'],
    ['Only used with auto white balance.'])
INFO_AWB_FINE_SPEED = _info(
    'How big steps auto white balance takes while red or blue is close to green. Higher is faster.',
    ['Colors: how quickly it settles on the last bit.'],
    ['Only used with auto white balance.'])
INFO_AWB_TOLERANCE = _info(
    'Auto white balance stops adjusting once red and blue are this close to green.',
    ['Small: more exact colors, which can keep moving a little.',
     'Large: steadier colors, which can keep a slight tint.'],
    ['Only used with auto white balance.'])
INFO_AWB_MIN_BRIGHTNESS = _info(
    'Pixels darker than this do not count for white balance.',
    ['Colors: leaves out dark areas, which are mostly noise.',
     'Measured color: it is made from the same pixels.'])
INFO_AWB_MAX_BRIGHTNESS = _info(
    'Pixels brighter than this do not count for white balance.',
    ['Colors: leaves out overexposed areas, which have lost their color.',
     'Measured color: it is made from the same pixels.'])
# S30
INFO_SATURATION = _info(
    'Sets how vivid the colors are: 0% is gray, 100% is the normal strength and higher is more intense.',
    ['Colors: changes their strength, not the brightness.'],
    ['Applied after white balance.',
     'Not used in grayscale.'])
# S33
INFO_JPEG_QUALITY = _info(
    'How well each frame is compressed. Higher gives a sharper picture and larger frames.',
    ['Detail: low values blur fine detail and show blocks.',
     'WiFi: a frame is lost if any part of it is lost, so larger frames are lost more often on a weak connection. '
     'Lower it if the video stutters.'],
    ['Changing it restarts the video for a moment, so it is sent when the slider is let go.',
     'The deck starts at 40.'])
INFO_SHARPNESS = _info(
    'Makes edges look crisper by boosting the contrast along them. 0 is no sharpening.',
    ['Detail: higher values help marker and tag detection. Lower values give a softer picture, which '
     'suits noisy, low-light scenes.',
     'Noise: higher values amplify it and draw bright or dark halos along edges.',
     'WiFi: sharper pictures compress worse, so the frames get larger, which matters on a weak connection.'])
INFO_NOISE_REDUCTION = _info(
    'Smooths away the grain of the picture.',
    ['Detail: fine detail is smoothed too.',
     'WiFi: a smoother picture compresses better, so the frames get smaller.'],
    ['Off is the only way to leave the pixels unfiltered, a strength of 0 still smooths a little.'])
INFO_NOISE_STRENGTH = _info(
    'How much the noise reduction smooths.',
    ['Detail and grain: higher gives less grain and less detail.'],
    ['Only used with noise reduction on.'])
# S36
INFO_LENS_SHADING = _info(
    'Brightens the corners of the picture to cancel the darkening that the lens causes (vignetting).',
    ['Brightness: it becomes even across the frame.',
     'Noise: it becomes more visible in the corners.'],
    ['The correction has to be calibrated for each lens: a wrong calibration gives over-bright corners '
     'or colored edges.',
     'Nothing changes while the calibration is all zeros, which is what the deck starts with. It is not in '
     'this panel, it can be set by importing a settings file.'])


class ZoneGrid(QWidget):
    """The metering zones of auto exposure: a grid of 4 x 4 buttons that show the weight of a zone, 0 to 3. A click
    raises the weight, a right click lowers it, and a zone that counts more is shown darker."""

    changed = pyqtSignal(object)
    SIDE = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._weights = [1] * AE_ZONE_COUNT
        self._buttons = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(3)
        for index in range(AE_ZONE_COUNT):
            button = QPushButton()
            button.setFixedHeight(26)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.clicked.connect(lambda _, i=index: self._step(i, 1))
            button.customContextMenuRequested.connect(lambda _, i=index: self._step(i, -1))
            grid.addWidget(button, *divmod(index, self.SIDE))
            self._buttons.append(button)
        self._show()

    def weights(self):
        return tuple(self._weights)

    def set_weights(self, weights):
        """Show the weights, nothing is announced"""
        self._weights = [min(max(int(weight), 0), AE_ZONE_WEIGHT_MAX) for weight in weights]
        self._show()

    def _step(self, index, direction):
        weight = (self._weights[index] + direction) % (AE_ZONE_WEIGHT_MAX + 1)
        weights = list(self._weights)
        weights[index] = weight
        if not any(weights):
            return          # the deck refuses all zones at 0, so the last one that counts stays
        self._weights = weights
        self._show()
        self.changed.emit(self.weights())

    def _show(self):
        for button, weight in zip(self._buttons, self._weights):
            button.setText(str(weight))
            # A tint that gets stronger with the weight, which is the same on a light and a dark theme
            # A border for every zone, so that one at 0 is still a button
            button.setStyleSheet('QPushButton { background-color: rgba(70, 130, 220, %d%%);'
                                 ' border: 1px solid rgba(128, 128, 128, 140); border-radius: 3px; }'
                                 % round(100 * weight / AE_ZONE_WEIGHT_MAX * 0.7))
            button.setToolTip('Weight %d of %d. Click to raise it, right click to lower it.'
                              % (weight, AE_ZONE_WEIGHT_MAX))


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
    ratio = EXPOSURE_MAX_US / EXPOSURE_SLIDER_MIN_US
    return round(EXPOSURE_SLIDER_MIN_US * ratio ** (position / EXPOSURE_SLIDER_STEPS))


def exposure_position(microseconds):
    """The position of the exposure slider for an exposure in microseconds"""
    microseconds = min(max(microseconds, EXPOSURE_SLIDER_MIN_US), EXPOSURE_MAX_US)
    return round(math.log(microseconds / EXPOSURE_SLIDER_MIN_US) / math.log(EXPOSURE_MAX_US / EXPOSURE_SLIDER_MIN_US)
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


def _subheading(text, tip):
    """The title of a group of rows inside a section. The tip says when the group is used."""
    label = QLabel(text)
    label.setToolTip(tip)
    label.setContentsMargins(0, 6, 0, 0)
    return label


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
    # The buttons of the saved settings, the tab asks the user what it needs to and does it
    saveRequested = pyqtSignal()
    importRequested = pyqtSignal()
    exportRequested = pyqtSignal()
    resetRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        # While the controls are set from the deck, nothing is sent back
        self._loading = False
        self._controls = {}       # setting name -> the control (a segmented control or a slider)
        self._rows = {}           # setting name -> the row, to grey it out
        self._refreshers = []     # redo the enabling of the rows of a section
        self._unavailable = set()
        self._set_framing = None
        self._select_button = None
        self._scales = {}         # setting name -> the factor from the value of the setting to the slider
        self._brightness = None   # what auto exposure measures now, None until it has been read
        self._zone_grid = None
        self._current_crop = lambda: DEFAULT_CROP
        self._current_steps = lambda: (CROP_WIDTH_STEP, CROP_HEIGHT_STEP)
        self._apply_crop = None
        self._locked = False
        self._lock_tip = ''
        self._store_busy = False
        # Whether binning refuses skipping of rows too, as on firmware with camera contract 0.2
        self._binning_excludes_rows = False
        self._store_buttons = []
        self._store_label = None

        self._accordion = Accordion()
        self._add_framing()
        self._add_exposure()
        self._add_colour()
        self._add_image_quality()
        self._store_bar = self._saved_settings_bar()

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
        layout.addWidget(self._store_bar)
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
        window = selection_to_crop(rect, picture_size, crop, self._current_steps())
        return crop_to_selection(window, picture_size, crop), '%d x %d' % window[2:]

    def apply_selection(self, rect, picture_size):
        """Use a box drawn on the picture as the crop window. Nothing happens if it is the window that is set."""
        crop = self._current_crop()
        window = selection_to_crop(rect, picture_size, crop, self._current_steps())
        if window != crop and self._apply_crop is not None:
            self._apply_crop(window)

    def set_binning_excludes_rows(self, excludes):
        """Whether the deck refuses binning with skipping of rows, and not only of columns"""
        self._binning_excludes_rows = excludes
        for refresh in self._refreshers:
            refresh()

    def set_unavailable(self, names):
        """Grey out the settings the camera deck does not have. The rest are available."""
        self._unavailable = set(names)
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
        elif name == 'ae_brightness':
            self._brightness = value
            self._update_brightness_text()
        elif name == 'awb_scene_color':
            self._scene_color_label.setText('R %d \u00b7 G %d \u00b7 B %d' % tuple(value))
        elif name == 'ae_zones':
            self._zone_grid.set_weights(value)
            self._refresh_tuning()
        elif name == 'max_frame_rate' and control is not None:
            # A limit that is not on offer, set by something else, is shown as the nearest one
            nearest = min(control.values, key=lambda limit: abs((limit or 1000) - (value or 1000)))
            control.set_current_index(control.values.index(nearest))
        elif name in ('wb_gain_red', 'wb_gain_blue'):
            control.setValue(min(max(round(value * 100), WB_GAIN_RANGE[0]), WB_GAIN_RANGE[1]))
        elif isinstance(control, QSlider):
            control.setValue(round(value * self._scales.get(name, 1)))
        elif control is not None and value in control.values:
            control.set_current_index(control.values.index(value))

    def _refresh_tuning(self):
        for refresh in self._refreshers:
            refresh()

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

    def _segmented(self, name, options, values=None, emit=True):
        """emit is False for a control whose change is told by the code that makes it"""
        control = SegmentedControl()
        control.set_segments([Segment(text) for text in options])
        control.texts = list(options)  # for current_text(), the control only knows the index
        values = values if values is not None else options
        if emit:
            control.currentIndexChanged.connect(lambda i: self._emit(name, values[i]))
        control.values = list(values)  # to set it from a value of the setting
        self._controls[name] = control
        return control

    def _slider(self, name, text, low, high, value, to_text, scale=1, info=None, page_step=None, to_value=None,
                on_release=False):
        """A label with the current value on the right and a slider below.
        The slider works in integers, the emitted value is divided by scale, or made by to_value. With on_release a
        drag sends the value only when the handle is let go, for a setting that is costly to change."""
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setTracking(not on_release)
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
        if on_release:
            # The value shows while the handle is dragged, it is sent once when it is let go
            slider.sliderMoved.connect(lambda v: value_label.setText(to_text(v)))
        self._controls[name] = slider
        self._scales[name] = scale
        return _wrap(column), slider

    def _add_framing(self):
        section = self._accordion.add_section('Framing', '')

        # Two per row, four in a row is too wide for the panel with some themes and fonts
        spin_boxes = []
        crop = QGridLayout()
        for index, (label, value, step) in enumerate(zip(('X', 'Y', 'W', 'H'), DEFAULT_CROP,
                                                         (CROP_POSITION_STEP, CROP_POSITION_STEP, CROP_WIDTH_STEP,
                                                          CROP_HEIGHT_STEP))):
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
        reset.setToolTip('Go back to the whole view, %d x %d, with nothing skipped or binned' % DEFAULT_CROP[2:])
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

        # What the sensor leaves out or blends before the picture is made. Binning and skipping of columns cannot go
        # together, nor of rows on newer firmware, which is shown by turning the other one off.
        skip_x = self._segmented('skip_x', ['1\u00d7', '2\u00d7', '3\u00d7', '4\u00d7'], [1, 2, 3, 4], emit=False)
        skip_y = self._segmented('skip_y', ['1\u00d7', '2\u00d7', '3\u00d7', '4\u00d7'], [1, 2, 3, 4], emit=False)
        bin_x = self._segmented('binning_x', ['Off', '2\u00d7'], [1, 2], emit=False)
        skip_x_row = _inline_row('Skip columns', skip_x, INFO_SKIP)
        skip_y_row = _inline_row('Skip rows', skip_y, INFO_SKIP)
        bin_x_row = _inline_row('Bin columns', bin_x, INFO_BINNING)
        for name, row in (('skip_x', skip_x_row), ('skip_y', skip_y_row), ('binning_x', bin_x_row)):
            self._rows[name] = row
            section.content_layout.addWidget(row)

        def factors():
            return ((skip_x.values[skip_x.current_index()], skip_y.values[skip_y.current_index()]),
                    (bin_x.values[bin_x.current_index()], 1))

        def steps():
            """The steps of X, Y, W and H"""
            return (CROP_POSITION_STEP, CROP_POSITION_STEP) + crop_steps(*factors())

        def update_exclusive():
            skip, binning = factors()
            binned = binning[0] == 2
            rows_too = self._binning_excludes_rows
            skipped = skip[0] > 1 or (rows_too and skip[1] > 1)
            _set_row_enabled(skip_x_row, not binned)
            _set_row_enabled(skip_y_row, not (binned and rows_too))
            _set_row_enabled(bin_x_row, not skipped)
            if not self._locked:
                _set_row_tooltip(skip_x_row, 'Not together with binning' if binned else '')
                _set_row_tooltip(skip_y_row, 'Not together with binning' if binned and rows_too else '')
                _set_row_tooltip(bin_x_row, ('Not together with skipping of columns or rows' if rows_too
                                             else 'Not together with skipping of columns') if skipped else '')

        for name, text in (('mirror', 'Mirror'), ('flip', 'Flip')):
            control = self._segmented(name, ['Off', 'On'], [False, True])
            row = _inline_row(text, control, INFO_ORIENTATION)
            self._rows[name] = row
            section.content_layout.addWidget(row)
        # The picture is scaled down by a whole number, the same on both axes to keep its proportions. Only the
        # numbers that the window size allows are offered, as the deck turns down the others.

        def update_limits():
            """Snap to what the deck accepts (a typed number goes to the nearest step), and keep the window
            inside the view"""
            for box in spin_boxes:
                box.blockSignals(True)
            current = steps()
            step_width, step_height = current[2:]
            least_width, least_height = min_crop(current[2:])
            values = [(box.value() + step // 2) // step * step for box, step in zip(spin_boxes, current)]
            left = min(values[0], VIEW_WIDTH - least_width)
            top = min(values[1], VIEW_HEIGHT - least_height)
            max_width = (VIEW_WIDTH - left) // step_width * step_width
            max_height = (VIEW_HEIGHT - top) // step_height * step_height
            width = min(max(values[2], least_width), max_width)
            height = min(max(values[3], least_height), max_height)
            x.setRange(0, VIEW_WIDTH - least_width)
            y.setRange(0, VIEW_HEIGHT - least_height)
            w.setRange(least_width, max_width)
            h.setRange(least_height, max_height)
            for box, step in zip((w, h), (step_width, step_height)):
                box.setSingleStep(step)
            for box, value in zip(spin_boxes, (left, top, width, height)):
                box.setValue(value)
            for box in spin_boxes:
                box.blockSignals(False)

        def update_resolutions():
            previous = resolution.currentData() or 1
            skip, binning = factors()
            scales = valid_scales(w.value(), h.value(), skip, binning, x.value())
            full = (w.value() // (skip[0] * binning[0]), h.value() // (skip[1] * binning[1]))
            names = OUTPUT_SCALE_NAMES if full == (w.value(), h.value()) else OUTPUT_SCALE_NAMES_REDUCED
            resolution.blockSignals(True)
            resolution.clear()
            for scale in scales:
                size = (full[0] // scale, full[1] // scale)
                resolution.addItem('%d x %d  (%s)' % (size + (names[scale],)), scale)
            resolution.setCurrentIndex(max(0, scales.index(previous) if previous in scales else 0))
            resolution.blockSignals(False)

        def announce_framing():
            scale = resolution.currentData()
            if scale is None:
                return
            show_summary()
            # The crop window, the scale, the skip and the binning are set together, so they are told together
            self._emit('framing', (tuple(b.value() for b in spin_boxes), scale) + factors())

        def show_summary():
            skip, binning = factors()
            scale = resolution.currentData() or 1
            section.set_summary('%d x %d' % (w.value() // (skip[0] * binning[0] * scale),
                                             h.value() // (skip[1] * binning[1] * scale)))

        def is_default():
            return tuple(b.value() for b in spin_boxes) == DEFAULT_CROP and factors() == ((1, 1), (1, 1))

        def crop_changed(_=None):
            update_limits()
            update_resolutions()
            reset.setEnabled(not is_default())
            announce_framing()

        def factors_changed(_=None):
            update_exclusive()
            crop_changed()

        def apply_crop(window):
            """Set a window and tell the deck, as when the numbers are typed"""
            for box, value in zip(spin_boxes, window):
                box.blockSignals(True)
                box.setRange(0, VIEW_WIDTH)  # the current limits depend on the old window
                box.setValue(value)
                box.blockSignals(False)
            crop_changed()

        def reset_crop():
            for control in (skip_x, skip_y, bin_x):
                control.set_current_index(0, emit=False)
            update_exclusive()
            apply_crop(DEFAULT_CROP)

        def set_framing(framing):
            """Show the framing the deck has, without sending anything"""
            for box, value in zip(spin_boxes, framing.crop):
                box.blockSignals(True)
                box.setRange(0, VIEW_WIDTH)  # the limits depend on the old window
                box.setValue(value)
                box.blockSignals(False)
            for control, value in ((skip_x, framing.skip[0]), (skip_y, framing.skip[1]), (bin_x, framing.binning[0])):
                if value in control.values:
                    control.set_current_index(control.values.index(value), emit=False)
            update_exclusive()
            update_limits()
            scale = framing.scale[0] if framing.scale[0] == framing.scale[1] else 1
            update_resolutions_to(scale)
            reset.setEnabled(not is_default())
            show_summary()

        def update_resolutions_to(scale):
            update_resolutions()
            index = resolution.findData(scale)
            resolution.blockSignals(True)
            resolution.setCurrentIndex(max(index, 0))
            resolution.blockSignals(False)

        self._set_framing = set_framing
        self._apply_crop = apply_crop
        self._current_crop = lambda: tuple(b.value() for b in spin_boxes)
        self._current_steps = lambda: steps()[2:]
        self._refreshers.append(update_exclusive)

        update_exclusive()
        update_limits()
        update_resolutions()
        reset.setEnabled(False)
        show_summary()
        for control in (skip_x, skip_y, bin_x):
            control.currentIndexChanged.connect(factors_changed)
        for box in spin_boxes:
            box.valueChanged.connect(crop_changed)
        reset.clicked.connect(reset_crop)
        resolution.currentIndexChanged.connect(lambda _: announce_framing())

    def _add_exposure(self):
        section = self._accordion.add_section('Exposure', 'Auto')
        layout = section.content_layout

        layout.addWidget(_subheading('Frame rate', 'Used in both exposure modes'))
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

        layout.addSpacing(10)                   # sets the mode apart from the frame rate above it
        auto = self._segmented('auto_exposure', ['Auto', 'Manual'], [True, False])
        auto_row = _inline_row('Exposure mode', auto, INFO_AUTO_EXPOSURE)
        self._rows['auto_exposure'] = auto_row
        layout.addWidget(auto_row)

        layout.addWidget(_subheading('Manual exposure', 'Used when the exposure mode is Manual'))
        exposure_time, _ = self._slider('exposure_time', 'Exposure time', 0, EXPOSURE_SLIDER_STEPS,
                                        exposure_position(DEFAULT_EXPOSURE_US),
                                        lambda v: format_exposure(exposure_us(v)), info=INFO_EXPOSURE_TIME,
                                        page_step=EXPOSURE_SLIDER_STEPS // 20, to_value=exposure_us)
        gain, _ = self._slider('gain', 'Analog gain', GAIN_ANALOG_MIN, GAIN_ANALOG_MAX, 24,
                               lambda v: '%.2f×' % (v / GAIN_ANALOG_UNIT), scale=GAIN_ANALOG_UNIT, info=INFO_GAIN,
                               page_step=GAIN_ANALOG_UNIT)
        digital = self._segmented('gain_digital', ['1×', '2×', '4×'], list(GAIN_DIGITAL_VALUES))
        digital_gain = _inline_row('Digital gain', digital, INFO_GAIN_DIGITAL)
        self._rows['exposure_time'] = exposure_time
        self._rows['gain'] = gain
        self._rows['gain_digital'] = digital_gain
        layout.addWidget(exposure_time)
        layout.addWidget(gain)
        layout.addWidget(digital_gain)

        layout.addWidget(_subheading('Auto exposure', 'Used when the exposure mode is Auto'))
        anti_flicker = self._segmented('anti_flicker', ['Off', '50 Hz', '60 Hz'], ['off', '50hz', '60hz'])
        anti_flicker_row = _inline_row('Anti-flicker', anti_flicker, INFO_ANTI_FLICKER)
        self._rows['anti_flicker'] = anti_flicker_row
        layout.addWidget(anti_flicker_row)

        force_min = self._segmented('anti_flicker_force_min', ['Any', 'Flicker period'], [False, True])
        force_min_row = _inline_row('Shortest exposure', force_min, INFO_FORCE_MIN_EXPOSURE)
        self._rows['anti_flicker_force_min'] = force_min_row
        layout.addWidget(force_min_row)

        self._add_auto_exposure(layout)

        def update():
            is_auto = auto.current_index() == 0
            _set_row_enabled(exposure_time, not is_auto)
            _set_row_enabled(gain, not is_auto)
            _set_row_enabled(digital_gain, not is_auto)
            for widget in (exposure_time, gain, digital_gain):
                _set_row_tooltip(widget, 'Exposure time and gains are set automatically' if is_auto else '')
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

    def _add_auto_exposure(self, layout):
        """The rows that tune how auto exposure steers, added to the layout of the Exposure section"""

        # What auto exposure measures now, next to what it steers to. It is measured also with manual exposure.
        self._brightness_label = QLabel()
        head = QHBoxLayout()
        head.addLayout(_label('Measured brightness', INFO_AE_TARGET))
        head.addStretch()
        head.addWidget(self._brightness_label)
        brightness_row = _wrap(head)
        self._rows['ae_brightness'] = brightness_row
        layout.addWidget(brightness_row)

        specs = (
            ('ae_target', 'Target brightness', 0, AE_TARGET_MAX, lambda v: '%d' % v, INFO_AE_TARGET, 16),
            ('ae_speed', 'Speed', 0, AE_SPEED_MAX, lambda v: '%d' % v, INFO_AE_SPEED, 1),
            ('ae_detect_range', 'Start adjusting at', 0, AE_RANGE_MAX, lambda v: '\u00b1%d' % v, INFO_AE_DETECT, 4),
            ('ae_converge_range', 'Stop adjusting within', 0, AE_RANGE_MAX, lambda v: '\u00b1%d' % v,
             INFO_AE_CONVERGE, 4),
            ('ae_max_periods', 'Longest exposure', AE_PERIODS_MIN, AE_PERIODS_MAX,
             lambda v: '%d flicker period%s' % (v, '' if v == 1 else 's'), INFO_AE_PERIODS, 1),
        )
        tuning = [brightness_row]
        for name, text, low, high, to_text, info, page in specs:
            row, _ = self._slider(name, text, low, high, AE_DEFAULTS[name], to_text, info=info, page_step=page)
            self._rows[name] = row
            tuning.append(row)
            layout.addWidget(row)

        self._zone_grid = ZoneGrid()
        self._zone_grid.changed.connect(lambda weights: self._emit('ae_zones', weights))
        zones = QVBoxLayout()
        zones.addLayout(_label('Metering zones', INFO_AE_ZONES))
        zones.addWidget(self._zone_grid)
        zones_row = _wrap(zones)
        self._rows['ae_zones'] = zones_row
        tuning.append(zones_row)
        layout.addWidget(zones_row)

        reset = QPushButton('Reset tuning')
        reset.setToolTip('Go back to what the camera deck starts with: target %d, speed %d, zones all at 1 and so on'
                         % (AE_DEFAULTS['ae_target'], AE_DEFAULTS['ae_speed']))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_row = QHBoxLayout()
        reset_row.addStretch()
        reset_row.addWidget(reset)
        layout.addLayout(reset_row)

        def values():
            current = {name: self._controls[name].value() for name, *_ in specs}
            current['ae_zones'] = self._zone_grid.weights()
            return current

        def update(*_):
            is_auto = self._controls['auto_exposure'].current_index() == 0
            for widget in tuning[1:]:
                _set_row_enabled(widget, is_auto)
                _set_row_tooltip(widget, '' if is_auto else 'Only used with auto exposure')
            self._update_brightness_text()
            reset.setEnabled(values() != AE_DEFAULTS)

        def reset_all():
            for name, *_ in specs:
                self._controls[name].setValue(AE_DEFAULTS[name])      # tells the deck if it changes
            if self._zone_grid.weights() != AE_DEFAULTS['ae_zones']:
                self._zone_grid.set_weights(AE_DEFAULTS['ae_zones'])
                self._emit('ae_zones', AE_DEFAULTS['ae_zones'])
            update()

        for name, *_ in specs:
            self._controls[name].valueChanged.connect(update)
        self._zone_grid.changed.connect(update)
        self._controls['auto_exposure'].currentIndexChanged.connect(update)
        reset.clicked.connect(reset_all)
        self._refreshers.append(update)
        update()

    def _update_brightness_text(self):
        target = self._controls['ae_target'].value()
        if self._brightness is None:
            self._brightness_label.setText('target %d' % target)
        else:
            self._brightness_label.setText('%d (target %d)' % (self._brightness, target))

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

        saturation, _ = self._slider('saturation', 'Color saturation', 0, int(SATURATION_MAX * 100), 100,
                                     lambda v: '%d%%' % v, scale=100, info=INFO_SATURATION)
        self._rows['saturation'] = saturation
        layout.addWidget(saturation)

        auto_tuning = self._add_white_balance_tuning(layout)

        def update():
            is_auto = auto.current_index() == 0
            for widget in gain_widgets:
                _set_row_enabled(widget, not is_auto)
                _set_row_tooltip(widget, 'White balance gains are set automatically' if is_auto else '')
            for widget in auto_tuning:
                _set_row_enabled(widget, is_auto)
                _set_row_tooltip(widget, '' if is_auto else 'Only used with auto white balance')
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

    def _add_white_balance_tuning(self, layout):
        """The rows that tune what auto white balance does, added to the layout of the Color section. Returns the
        ones that are only used with auto white balance."""
        layout.addWidget(_subheading('White balance tuning', 'What auto white balance looks at and how it adjusts'))
        self._scene_color_label = QLabel()
        head = QHBoxLayout()
        head.addLayout(_label('Measured color', INFO_AWB_SCENE))
        head.addStretch()
        head.addWidget(self._scene_color_label)
        scene_row = _wrap(head)
        self._rows['awb_scene_color'] = scene_row
        layout.addWidget(scene_row)

        specs = (
            ('awb_speed', 'Speed', AWB_SPEED_MAX, INFO_AWB_SPEED, 16),
            ('awb_fine_speed', 'Fine speed', AWB_FINE_SPEED_MAX, INFO_AWB_FINE_SPEED, 1),
            ('awb_tolerance', 'Tolerance', AWB_TOLERANCE_MAX, INFO_AWB_TOLERANCE, 1),
            ('awb_min_brightness', 'Darkest counted', AWB_MIN_BRIGHTNESS_MAX, INFO_AWB_MIN_BRIGHTNESS, 4),
            ('awb_max_brightness', 'Brightest counted', AWB_MAX_BRIGHTNESS_MAX, INFO_AWB_MAX_BRIGHTNESS, 16),
        )
        rows = {}
        for name, text, high, info, page in specs:
            row, _ = self._slider(name, text, 0, high, PICTURE_DEFAULTS[name], lambda v: '%d' % v, info=info,
                                  page_step=page)
            rows[name] = self._rows[name] = row
            layout.addWidget(row)
        return [rows[name] for name in ('awb_speed', 'awb_fine_speed', 'awb_tolerance')]

    def _saved_settings_bar(self):
        """The buttons of the saved settings in a row above the sections, with a line about what is stored"""
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for text, tip, signal in (('Store', STORE_SAVE_TIP, self.saveRequested),
                                  ('Import', STORE_IMPORT_TIP, self.importRequested),
                                  ('Export', STORE_EXPORT_TIP, self.exportRequested),
                                  ('Reset', STORE_RESET_TIP, self.resetRequested)):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(signal)
            buttons.addWidget(button)
            self._store_buttons.append(button)

        self._store_label = QLabel('Looking at what is stored...')
        self._store_label.setWordWrap(True)
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addLayout(buttons)
        column.addWidget(self._store_label)
        bar = _wrap(column)
        bar.layout().setContentsMargins(0, 0, 0, 6)
        self._rows['saved_settings'] = bar
        self._refreshers.append(self._update_store_buttons)
        return bar

    def set_store_status(self, status, problem=''):
        """Show what the Crazyflie has stored for the deck (a StoreStatus), or why that is not known"""
        if status is None and not problem:
            text, tip = 'Connect a Crazyflie with a camera deck to save settings', ''
        elif status is None:
            text, tip = 'Cannot store settings in this Crazyflie', problem
        else:
            others = len(status.foreign)
            if status.ours:
                plural = '' if len(status.ours) == 1 else 's'
                text = 'Stored: %d script%s, %d bytes' % (len(status.ours), plural, status.size)
            else:
                text = 'Nothing stored, the deck starts with its defaults'
            tip = '%d bytes free in the Crazyflie' % status.free
            if others:
                text += ' \u00b7 %d other script%s' % (others, '' if others == 1 else 's')
                tip += '. Other scripts stored for the deck: %s' % ', '.join(i.name for i in status.foreign)
        self._store_label.setText(text)
        self._store_label.setToolTip(tip)

    def set_store_busy(self, busy):
        """Disable the buttons of the saved settings while one of them is working"""
        self._store_busy = busy
        self._update_store_buttons()

    def _update_store_buttons(self):
        for button in self._store_buttons:
            button.setEnabled(not self._store_busy and not self._locked)

    def _add_image_quality(self):
        section = self._accordion.add_section('Image Quality', '')
        layout = section.content_layout

        quality, _ = self._slider('jpeg_quality', 'JPEG quality', JPEG_QUALITY_MIN, JPEG_QUALITY_MAX,
                                  PICTURE_DEFAULTS['jpeg_quality'], lambda v: '%d' % v, info=INFO_JPEG_QUALITY,
                                  page_step=10, on_release=True)
        self._rows['jpeg_quality'] = quality
        layout.addWidget(quality)

        sharpness, slider = self._slider('sharpness', 'Sharpness', 0, SHARPNESS_MAX, PICTURE_DEFAULTS['sharpness'],
                                         lambda v: '%d' % v, info=INFO_SHARPNESS, page_step=64)
        self._rows['sharpness'] = sharpness
        layout.addWidget(sharpness)

        noise_reduction = self._segmented('noise_reduction', ['Off', 'On'], [False, True])
        noise_reduction_row = _inline_row('Noise reduction', noise_reduction, INFO_NOISE_REDUCTION)
        self._rows['noise_reduction'] = noise_reduction_row
        layout.addWidget(noise_reduction_row)

        strength, _ = self._slider('noise_reduction_strength', 'Noise reduction strength', 0,
                                   NOISE_REDUCTION_STRENGTH_MAX, PICTURE_DEFAULTS['noise_reduction_strength'],
                                   lambda v: '%d' % v, info=INFO_NOISE_STRENGTH, page_step=4)
        self._rows['noise_reduction_strength'] = strength
        layout.addWidget(strength)

        lens_shading = self._segmented('lens_shading', ['Off', 'On'], [False, True])
        lens_shading_row = _inline_row('Lens shading correction', lens_shading, INFO_LENS_SHADING)
        self._rows['lens_shading'] = lens_shading_row
        layout.addWidget(lens_shading_row)

        def update(*_):
            reducing = noise_reduction.current_index() == 1
            _set_row_enabled(strength, reducing)
            _set_row_tooltip(strength, '' if reducing else 'Only used with noise reduction on')
            parts = []
            if 'sharpness' not in self._unavailable:
                parts.append('Sharpness %d' % slider.value())
            if 'noise_reduction' not in self._unavailable:
                parts.append('Noise reduction %s' % _current_text(noise_reduction).lower())
            section.set_summary(' · '.join(parts))

        slider.valueChanged.connect(update)
        noise_reduction.currentIndexChanged.connect(update)
        self._refreshers.append(update)
        update()
