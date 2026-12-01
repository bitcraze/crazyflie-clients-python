"""
Tests of drawing a box on the video widget. Run with: uv run python -m unittest discover test
"""

import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui.widgets.video_widget import VideoWidget  # noqa: E402


app = QApplication.instance() or QApplication([])


def widget(rotated=False, image=(320, 180), size=(640, 360)):
    video = VideoWidget()
    video.resize(*size)
    video.set_rotated(rotated)
    picture = QImage(*image, QImage.Format.Format_RGB32)
    picture.fill(0x808080)
    video.set_image(picture)
    video.show()
    return video


def drag(video, start, end):
    QTest.mousePress(video, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*start))
    QTest.mouseMove(video, QPoint(*end))
    QTest.mouseRelease(video, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*end))


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.made, self.cancelled = [], []

    def connect(self, video):
        video.selectionMade.connect(lambda rect, size: self.made.append((rect, size)))
        video.selectionCancelled.connect(lambda: self.cancelled.append(True))

    def test_a_box_is_told_in_pixels_of_the_picture(self):
        video = widget()
        self.connect(video)
        video.start_selection()
        drag(video, (100, 40), (300, 240))        # the widget is twice the size of the picture
        rect, size = self.made[0]
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()), (50, 20, 100, 100))
        self.assertEqual((size.width(), size.height()), (320, 180))
        self.assertFalse(video.is_selecting())

    def test_a_box_drawn_backwards_is_the_same_box(self):
        video = widget()
        self.connect(video)
        video.start_selection()
        drag(video, (300, 240), (100, 40))
        rect = self.made[0][0]
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()), (50, 20, 100, 100))

    def test_on_a_picture_that_is_shown_turned_the_box_is_on_the_picture_as_the_camera_made_it(self):
        video = widget(rotated=True)
        self.connect(video)
        video.start_selection()
        drag(video, (2, 2), (162, 92))       # the top left of what is shown is the bottom right of the picture
        rect = self.made[0][0]
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()), (239, 134, 80, 45))

    def test_a_box_that_goes_out_of_the_widget_is_cut_at_its_edge(self):
        video = widget()
        self.connect(video)
        video.start_selection()
        drag(video, (500, 300), (2000, 2000))
        rect = self.made[0][0]
        self.assertLessEqual(rect.x() + rect.width(), 320)
        self.assertLessEqual(rect.y() + rect.height(), 180)

    def test_a_click_chooses_nothing_and_choosing_goes_on(self):
        video = widget()
        self.connect(video)
        video.start_selection()
        drag(video, (100, 100), (103, 102))
        self.assertEqual(self.made, [])
        self.assertTrue(video.is_selecting())

    def test_escape_and_a_right_click_cancel(self):
        for cancel in (lambda v: QTest.keyClick(v, Qt.Key.Key_Escape),
                       lambda v: QTest.mouseClick(v, Qt.MouseButton.RightButton)):
            self.cancelled.clear()
            video = widget()
            self.connect(video)
            video.start_selection()
            cancel(video)
            self.assertEqual(self.cancelled, [True])
            self.assertFalse(video.is_selecting())
            self.assertEqual(self.made, [])

    def test_without_a_picture_there_is_nothing_to_choose_on(self):
        video = VideoWidget()
        video.start_selection()
        self.assertFalse(video.is_selecting())

    def test_the_box_is_shown_as_it_will_be(self):
        video = widget()
        video.start_selection(lambda rect, size: ((10, 20, 100, 50), '100 x 50'))
        video._drag_start, video._drag_end = QPoint(5, 5), QPoint(200, 200)
        box, text = video._box_to_show()
        self.assertEqual((box.x(), box.y(), box.width(), box.height()), (20, 40, 200, 100))
        self.assertEqual(text, '100 x 50')

    def test_painting_while_choosing_does_not_fail(self):
        for rotated in (False, True):
            video = widget(rotated=rotated)
            video.start_selection(lambda rect, size: (rect, 'text'))
            video._drag_start, video._drag_end = QPoint(5, 5), QPoint(200, 200)
            self.assertFalse(video.grab().isNull())


if __name__ == '__main__':
    unittest.main()
