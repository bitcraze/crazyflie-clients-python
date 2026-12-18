"""
Tests of the radio and Wifi channel helpers (cfclient.utils.radio_wifi_channels). Run with:
uv run python -m unittest discover test
"""

import pickle
import unittest

from cfclient.utils.radio_wifi_channels import WifiChannel, conflicts, overlap_text, radio_of_uri, wifi_frequency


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


class ChannelWidthTest(unittest.TestCase):
    def test_a_channel_without_a_width_is_20_mhz_around_its_own_frequency(self):
        self.assertEqual(conflicts(30, 2, 6), conflicts(30, 2, WifiChannel(6, 20, 2437)))
        self.assertEqual(conflicts(30, 2, WifiChannel(6)), conflicts(30, 2, 6))

    def test_a_40_mhz_channel_reaches_further_on_the_side_of_its_second_half(self):
        # Channel 6 at 2437 MHz, 40 MHz wide with the second half above: 2447 MHz +/- 20
        wide = WifiChannel(6, 40, 2447)
        self.assertFalse(conflicts(60, 2, 6))
        self.assertTrue(conflicts(60, 2, wide))
        # The lower edge is the one of channel 6 at 20 MHz
        self.assertEqual([conflicts(radio, 2, wide) for radio in (20, 21)], [False, True])
        self.assertEqual([conflicts(radio, 2, 6) for radio in (20, 21)], [False, True])

    def test_the_text_says_a_wide_channel_is_wide(self):
        self.assertIn('Wifi channel 6 (40 MHz wide) may disturb', overlap_text(WifiChannel(6, 40, 2447), 60, 2)[0])
        self.assertIn('Wifi channel 13 may disturb', overlap_text(WifiChannel(13, 20, 2472), 80, 2)[0])

    def test_it_is_still_the_channel_number(self):
        channel = WifiChannel(11, 40, 2452)
        self.assertEqual((channel, '%d' % channel, channel in [11]), (11, '11', True))
        self.assertEqual(pickle.loads(pickle.dumps(channel)).width, 40)


if __name__ == '__main__':
    unittest.main()
