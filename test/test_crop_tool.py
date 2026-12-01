"""
Tests of choosing the crop window by drawing a box on the video, and of going back to the default window.
Run with: uv run python -m unittest discover test
"""

import importlib
import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui.widgets.camera_settings import DEFAULT_CROP, CameraSettingsPanel  # noqa: E402
from cfclient.utils.camera_deck import VIEW_HEIGHT, VIEW_WIDTH  # noqa: E402

tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
app = QApplication.instance() or QApplication([])


def panel_with_signals():
    panel = CameraSettingsPanel()
    sent = []
    panel.settingChanged.connect(lambda name, value: sent.append((name, value)))
    return panel, sent


class PanelTest(unittest.TestCase):
    def test_the_button_needs_a_video(self):
        panel, _ = panel_with_signals()
        button = panel._select_button
        self.assertFalse(button.isEnabled())
        panel.set_selection_available(True)
        self.assertTrue(button.isEnabled())
        panel.set_selection_available(False)
        self.assertFalse(button.isEnabled())

    def test_a_locked_panel_cannot_select_even_with_a_video(self):
        panel, _ = panel_with_signals()
        panel.set_selection_available(True)
        panel.set_locked(True, 'because')
        self.assertFalse(panel._select_button.isEnabled())
        panel.set_locked(False)
        self.assertTrue(panel._select_button.isEnabled())

    def test_unlocking_does_not_enable_it_without_a_video(self):
        panel, _ = panel_with_signals()
        panel.set_locked(True, 'because')
        panel.set_locked(False)
        self.assertFalse(panel._select_button.isEnabled())

    def test_a_box_becomes_the_crop_window_and_is_sent_like_typed_numbers(self):
        panel, sent = panel_with_signals()
        panel.apply_selection((0, 0, 640, 360), (1280, 720))
        self.assertEqual(sent[-1], ('framing', ((0, 0, 640, 360), 1)))
        self.assertEqual(panel._current_crop(), (0, 0, 640, 360))

    def test_a_second_box_is_a_part_of_the_window_that_is_set(self):
        panel, sent = panel_with_signals()
        panel.apply_selection((0, 0, 640, 360), (1280, 720))                   # the picture is the top left quarter
        panel.apply_selection((320, 180, 320, 180), (640, 360))
        window = sent[-1][1][0]
        self.assertEqual(window[:2], (320, 180))
        self.assertEqual(window[2], 320)

    def test_a_box_that_is_the_window_that_is_set_changes_nothing(self):
        panel, sent = panel_with_signals()
        panel.apply_selection((0, 0, 1280, 720), (1280, 720))
        self.assertEqual(sent, [])

    def test_the_default_window_comes_back_with_the_reset_button(self):
        panel, sent = panel_with_signals()
        panel.apply_selection((100, 100, 400, 300), (1280, 720))
        self.assertNotEqual(panel._current_crop(), DEFAULT_CROP)
        panel._rows['framing'].findChild(type(panel._select_button), 'selectAreaButton')   # the row has the button
        reset = [b for b in panel._rows['framing'].findChildren(type(panel._select_button)) if b.text() == 'Reset'][0]
        self.assertTrue(reset.isEnabled())
        reset.click()
        self.assertEqual(panel._current_crop(), DEFAULT_CROP)
        self.assertEqual(sent[-1][1][0], DEFAULT_CROP)
        self.assertFalse(reset.isEnabled())
        self.assertEqual(DEFAULT_CROP, (0, 0, VIEW_WIDTH, VIEW_HEIGHT))

    def test_the_box_is_shown_as_the_deck_will_make_it(self):
        panel, _ = panel_with_signals()
        box, text = panel.snap_selection((3, 5, 641, 359), (1280, 720))
        self.assertEqual(text, '640 x 360')
        self.assertEqual(box[2:], (640.0, 360.0))


class TabTest(unittest.TestCase):
    def setUp(self):
        self.tab = tab_module.WifiCameraTab(mock.MagicMock())
        self.tab._deck_controller.request = mock.Mock()
        self.tab._isConnected = True
        self.tab._camera_deck_availability_changed(True)        # a deck answers, so the settings are not locked
        self.tab.resize(1100, 760)
        self.tab.show()
        picture = QImage(1280, 720, QImage.Format.Format_RGB32)
        picture.fill(0x808080)
        self.tab._video.set_image(picture)
        self.tab._video.resize(640, 360)

    def tearDown(self):
        self.tab._shutdown()

    def button(self):
        return self.tab._camera_panel._select_button

    def test_the_button_follows_the_video(self):
        self.assertFalse(self.button().isEnabled())
        self.tab.set_streaming(True)
        self.assertTrue(self.button().isEnabled())
        self.tab.set_streaming(False)
        self.assertFalse(self.button().isEnabled())

    def test_without_a_deck_that_answers_nothing_can_be_chosen(self):
        t = self.tab
        t._camera_deck_availability_changed(False)
        t.set_streaming(True)                 # the video comes from an address that was typed in, say
        self.assertFalse(self.button().isEnabled())

    def draw(self, start, end):
        video = self.tab._video
        QTest.mousePress(video, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*start))
        QTest.mouseMove(video, QPoint(*end))
        QTest.mouseRelease(video, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*end))

    def test_a_box_drawn_on_the_video_is_asked_of_the_deck(self):
        t = self.tab
        t._video.set_rotated(False)
        t.set_streaming(True)
        self.button().click()
        self.assertTrue(t._video.is_selecting())
        width, height = t._video.width(), t._video.height()
        self.draw((2, 2), (2 + width // 2, 2 + height // 2))             # the top left quarter, a little in
        self.assertFalse(t._video.is_selecting())
        self.assertFalse(self.button().isChecked())
        name, value = t._deck_controller.request.call_args.args
        self.assertEqual(name, 'framing')
        crop, scale = value
        self.assertLessEqual(crop[0], 8)
        self.assertLessEqual(crop[1], 8)
        self.assertAlmostEqual(crop[2], 640, delta=16)
        self.assertAlmostEqual(crop[3], 360, delta=8)

    def test_the_picture_is_shown_turned_so_the_top_left_of_it_is_the_bottom_right_of_the_view(self):
        t = self.tab
        self.assertTrue(t._video._rotated)               # as the tab shows the video of a deck that is upside down
        t.set_streaming(True)
        self.button().click()
        width, height = t._video.width(), t._video.height()
        self.draw((2, 2), (2 + width // 2, 2 + height // 2))
        crop = t._deck_controller.request.call_args.args[1][0]
        self.assertAlmostEqual(crop[0] + crop[2], VIEW_WIDTH, delta=16)
        self.assertAlmostEqual(crop[1] + crop[3], VIEW_HEIGHT, delta=16)

    def test_stopping_the_video_ends_the_choice(self):
        t = self.tab
        t.set_streaming(True)
        self.button().click()
        t.set_streaming(False)
        self.assertFalse(t._video.is_selecting())
        self.assertFalse(self.button().isChecked())

    def test_clicking_the_button_again_cancels(self):
        t = self.tab
        t.set_streaming(True)
        self.button().click()
        self.button().click()
        self.assertFalse(t._video.is_selecting())

    def test_escape_on_the_video_unpresses_the_button(self):
        t = self.tab
        t.set_streaming(True)
        self.button().click()
        QTest.keyClick(t._video, Qt.Key.Key_Escape)
        self.assertFalse(self.button().isChecked())

    def test_nothing_is_chosen_without_a_video(self):
        t = self.tab
        t._camera_panel._select_button.setChecked(True)          # as if it was pressed
        self.assertFalse(t._video.is_selecting())
        self.assertFalse(self.button().isChecked())


if __name__ == '__main__':
    unittest.main()
