"""
Tests of how a box drawn on the video becomes the crop window of the camera deck.
Run with: uv run python -m unittest discover test
"""

import unittest

from cfclient.utils.camera_deck import CROP_HEIGHT_STEP, CROP_POSITION_STEP, CROP_WIDTH_STEP, VIEW_HEIGHT, VIEW_WIDTH
from cfclient.utils.crop_selection import (MIN_CROP_HEIGHT, MIN_CROP_WIDTH, crop_to_selection, min_crop,
                                           selection_to_crop, snap_crop)

FULL = (0, 0, VIEW_WIDTH, VIEW_HEIGHT)


def accepted(crop):
    x, y, w, h = crop
    return (x % CROP_POSITION_STEP == 0 and y % CROP_POSITION_STEP == 0 and w % CROP_WIDTH_STEP == 0
            and h % CROP_HEIGHT_STEP == 0 and w >= MIN_CROP_WIDTH and h >= MIN_CROP_HEIGHT
            and x + w <= VIEW_WIDTH and y + h <= VIEW_HEIGHT and x >= 0 and y >= 0)


class SnapTest(unittest.TestCase):
    def test_a_window_that_is_accepted_stays_as_it_is(self):
        self.assertEqual(snap_crop(100, 50, 640, 360), (100, 50, 640, 360))

    def test_the_numbers_go_to_the_nearest_step(self):
        self.assertEqual(snap_crop(100.6, 50.6, 645, 363), (100, 50, 640, 360))
        self.assertEqual(snap_crop(103.4, 53.4, 655, 365), (104, 54, 656, 368))

    def test_halves_go_up(self):
        self.assertEqual(snap_crop(101, 51, 648, 364), (102, 52, 656, 368))

    def test_a_window_is_kept_inside_the_view(self):
        x, y, w, h = snap_crop(1200, 700, 640, 360)
        self.assertEqual((x + w, y + h), (VIEW_WIDTH, VIEW_HEIGHT))
        self.assertTrue(accepted((x, y, w, h)))

    def test_a_window_is_not_smaller_than_the_least_size(self):
        x, y, w, h = snap_crop(10, 10, 2, 2)
        self.assertEqual((w, h), (MIN_CROP_WIDTH, MIN_CROP_HEIGHT))

    def test_a_window_is_not_larger_than_the_view(self):
        self.assertEqual(snap_crop(0, 0, 5000, 5000), FULL)

    def test_whatever_is_given_gives_a_window_that_the_deck_accepts(self):
        for x in range(-30, 1400, 137):
            for w in range(-10, 1600, 173):
                for y, h in ((-5, 7), (333, 301), (719, 900)):
                    self.assertTrue(accepted(snap_crop(x, y, w, h)), (x, y, w, h))


class StepsTest(unittest.TestCase):
    def test_the_size_goes_to_the_steps_of_skip_and_binning(self):
        self.assertEqual(snap_crop(0, 0, 640, 360, steps=(48, 24)), (0, 0, 624, 360))
        self.assertEqual(snap_crop(0, 0, 1280, 720, steps=(48, 24)), (0, 0, 1248, 720))

    def test_the_least_size_grows_with_the_steps(self):
        self.assertEqual(min_crop(), (MIN_CROP_WIDTH, MIN_CROP_HEIGHT))
        self.assertEqual(min_crop((32, 16)), (2 * MIN_CROP_WIDTH, 2 * MIN_CROP_HEIGHT))
        x, y, width, height = snap_crop(0, 0, 10, 10, steps=(32, 16))
        self.assertEqual((width, height), min_crop((32, 16)))

    def test_a_box_is_snapped_to_the_steps_too(self):
        x, y, width, height = selection_to_crop((0, 0, 100, 50), (640, 360), (0, 0, 1280, 720), steps=(32, 16))
        self.assertEqual((width % 32, height % 16), (0, 0))


class SelectionTest(unittest.TestCase):
    def test_the_whole_picture_is_the_whole_window(self):
        self.assertEqual(selection_to_crop((0, 0, 1280, 720), (1280, 720), FULL), FULL)

    def test_the_top_left_quarter_of_the_full_view(self):
        self.assertEqual(selection_to_crop((0, 0, 640, 360), (1280, 720), FULL), (0, 0, 640, 360))

    def test_a_box_on_a_picture_that_is_scaled_down_is_scaled_up_again(self):
        # The deck sends half the size: a box of 160 x 90 pixels is 320 x 180 of the window
        self.assertEqual(selection_to_crop((80, 45, 160, 90), (640, 360), FULL), (160, 90, 320, 184))

    def test_a_box_inside_a_window_that_is_already_cropped_is_inside_it(self):
        current = (320, 180, 640, 360)
        self.assertEqual(selection_to_crop((320, 180, 320, 180), (640, 360), current), (640, 360, 320, 184))

    def test_a_box_that_goes_out_of_the_picture_is_cut_at_its_edge(self):
        self.assertEqual(selection_to_crop((-50, -50, 400, 300), (1280, 720), FULL),
                         snap_crop(0, 0, 350, 250))
        self.assertEqual(selection_to_crop((1000, 600, 900, 900), (1280, 720), FULL),
                         snap_crop(1000, 600, 280, 120))

    def test_the_result_is_always_a_window_that_the_deck_accepts(self):
        for box in ((3, 5, 77, 41), (500, 500, 31, 23), (0, 0, 1280, 720), (1279, 719, 40, 40)):
            for current in (FULL, (320, 180, 640, 360), (100, 100, 800, 480)):
                self.assertTrue(accepted(selection_to_crop(box, (1280, 720), current)), (box, current))

    def test_the_box_as_the_deck_will_make_it_goes_back_to_the_picture(self):
        window = selection_to_crop((100, 100, 300, 200), (1280, 720), FULL)
        x, y, w, h = crop_to_selection(window, (1280, 720), FULL)
        self.assertEqual((x, y, w, h), tuple(float(v) for v in window))
        half = (320, 180, 640, 360)
        window = selection_to_crop((10, 10, 100, 100), (640, 360), half)
        self.assertEqual(crop_to_selection(window, (640, 360), half), (
            (window[0] - 320) * 1.0, (window[1] - 180) * 1.0, window[2] * 1.0, window[3] * 1.0))


if __name__ == '__main__':
    unittest.main()
