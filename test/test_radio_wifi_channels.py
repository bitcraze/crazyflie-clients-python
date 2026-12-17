"""
Tests of the radio and Wifi channel helpers (cfclient.utils.radio_wifi_channels). Run with:
uv run python -m unittest discover test
"""

import unittest

from cfclient.utils.radio_wifi_channels import (compatible_radio_channels, conflicts, overlap_text, radio_of_uri,
                                                wifi_frequency)


class RadioOfUriTest(unittest.TestCase):
    def test_the_channel_and_speed_of_a_radio_address(self):
        self.assertEqual(radio_of_uri('radio://0/80/2M/E7E7E7E7E7'), (80, 2))
        self.assertEqual(radio_of_uri('radio://0/5/250K'), (5, 0))
        self.assertEqual(radio_of_uri('radio://1/70/1M'), (70, 1))

    def test_other_addresses_say_nothing(self):
        for uri in ('usb://0', None, '', 'radio://0', 'radio://0/x/2M', 'radio://0/80/9M'):
            self.assertIsNone(radio_of_uri(uri))


class OverlapTextTest(unittest.TestCase):
    def test_a_channel_that_may_disturb_the_radio_says_which_radio_channels_work(self):
        headline, advice = overlap_text(13, 80, 2)
        self.assertEqual(headline, 'Wifi channel 13 may disturb the radio link on radio channel 80.')
        self.assertEqual(advice, 'Use radio channel 0\u201355 instead (change it in Configure 2.x).')

    def test_the_slowest_speed_gets_a_tip(self):
        self.assertIn('faster radio speed', overlap_text(11, 65, 0)[1])

    def test_channels_apart_say_nothing(self):
        self.assertIsNone(overlap_text(1, 80, 2))
        self.assertIsNone(overlap_text(11, 80, 2))

    def test_channel_14_is_where_it_is(self):
        self.assertEqual(wifi_frequency(14), 2484)
        self.assertIsNotNone(overlap_text(14, 80, 2))


class WideChannelTest(unittest.TestCase):
    def test_a_wide_channel_reaches_further_on_the_side_of_its_center(self):
        # Wifi channel 6, 2437 MHz, with the second half above it: 2427 to 2467 MHz
        self.assertFalse(conflicts(65, 2, 6))
        self.assertTrue(conflicts(65, 2, 6, 40, 2447))
        # and with the second half below it: 2407 to 2447 MHz
        self.assertFalse(conflicts(65, 2, 6, 40, 2427))
        self.assertTrue(conflicts(8, 2, 6, 40, 2427))
        self.assertFalse(conflicts(8, 2, 6, 40, 2447))

    def test_the_advice_leaves_out_the_whole_channel(self):
        headline, advice = overlap_text(6, 65, 2, 40, 2447)
        self.assertEqual(headline, 'Wifi channel 6 (40 MHz wide) may disturb the radio link on radio channel 65.')
        self.assertEqual(advice, 'Use radio channel 0\u201320 or 74\u201380 instead (change it in Configure 2.x).')

    def test_20_mhz_is_the_same_whether_it_is_known_or_not(self):
        for channel in range(1, 15):
            known = compatible_radio_channels(channel, 2, 20, wifi_frequency(channel))
            for unknown in ((None, None), (0, 0), (40, None)):
                self.assertEqual(compatible_radio_channels(channel, 2, *unknown), known)


if __name__ == '__main__':
    unittest.main()
