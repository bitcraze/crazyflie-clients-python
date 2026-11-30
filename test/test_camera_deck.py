"""
Tests of the camera deck settings (cfclient.utils.camera_deck) against a fake deck that follows the rules of the
firmware. Run with: uv run python -m unittest discover test
"""

import unittest

from cfclient.utils import camera_deck
from cfclient.utils.camera_deck import CameraDeck, CameraDeckError, Framing, check_framing, valid_scales

if not camera_deck.API_SERVICE_AVAILABLE:
    raise unittest.SkipTest('cflib without the API service')

from cfclient.utils.camera_deck_fake import ROW_US, FakeCameraEndpoint  # noqa: E402


class FramingTest(unittest.TestCase):
    def test_pack_matches_the_firmware_layout(self):
        framing = Framing((2, 4, 1280, 720), (1, 2), (1, 1), (2, 3))
        # u16 x, y, width, height little endian, then skip x, y, binning x, y, scale x, y
        self.assertEqual(framing.pack(), bytes.fromhex('0200 0400 0005 d002 01 02 01 01 02 03'.replace(' ', '')))
        self.assertEqual(Framing.unpack(framing.pack()), framing)

    def test_default_is_accepted(self):
        self.assertIsNone(check_framing(Framing.default()))

    def test_rejected(self):
        default = Framing.default()
        for framing, text in (
            (default._replace(crop=(1, 0, 1280, 720)), 'even'),
            (default._replace(crop=(0, 0, 1270, 720)), 'multiples of 16x8'),
            (default._replace(crop=(0, 0, 1280, 716)), 'multiples of 16x8'),
            (default._replace(crop=(16, 0, 1280, 720)), 'within'),
            (default._replace(crop=(0, 0, 0, 720)), 'within'),
            (default._replace(scale=(4, 4)), 'multiples of 64x32'),  # 720 is not a multiple of 32
            (default._replace(scale=(5, 5)), 'scale'),
            (default._replace(binning=(2, 2)), 'binning'),
            (default._replace(skip=(2, 1), binning=(2, 1)), 'binning x 2 needs skip x 1'),
        ):
            self.assertIn(text, check_framing(framing) or '', msg=framing)

    def test_valid_scales(self):
        self.assertEqual(valid_scales(1280, 720), [1, 2])    # a quarter would be 320x180
        self.assertEqual(valid_scales(1280, 704), [1, 2, 4])
        self.assertEqual(valid_scales(640, 360), [1])
        self.assertEqual(valid_scales(128, 64), [1])         # too small after scaling

    def test_output_size(self):
        self.assertEqual(Framing.default()._replace(scale=(2, 2)).output_size(), (640, 360))


class SettingsTest(unittest.TestCase):
    """The firmware of today takes the exposure in sensor rows, the length of a row depends on the framing"""

    def test_exposure_is_in_microseconds(self):
        deck = CameraDeck(FakeCameraEndpoint())
        deck.set('auto_exposure', False)
        self.assertEqual(deck.apply('exposure_time', 10000), 10005)    # the deck rounds to whole rows

    def test_a_firmware_with_the_exposure_in_rows_is_refused(self):
        deck = CameraDeck(FakeCameraEndpoint(exposure_rows=True))
        for action in (lambda: deck.get('exposure_time'), lambda: deck.set('exposure_time', 10000)):
            with self.assertRaises(CameraDeckError) as raised:
                action()
            self.assertEqual(raised.exception.kind, 'unavailable')

    def test_anti_flicker_is_one_setting_made_of_two(self):
        endpoint = FakeCameraEndpoint()
        deck = CameraDeck(endpoint)
        self.assertEqual(deck.get('anti_flicker'), '50hz')
        deck.set('anti_flicker', '60hz')
        self.assertEqual(deck.get('anti_flicker'), '60hz')
        deck.set('anti_flicker', 'off')
        self.assertEqual(deck.get('anti_flicker'), 'off')
        # The frequency is kept and set before anti-flicker is switched on
        deck.set('anti_flicker', '50hz')
        self.assertEqual(deck.get('anti_flicker'), '50hz')
        with self.assertRaises(CameraDeckError):
            deck.set('anti_flicker', '55hz')

    def test_anti_flicker_missing_on_an_older_firmware(self):
        deck = CameraDeck(FakeCameraEndpoint(without=('camera.anti_flicker', 'camera.mains_frequency')))
        with self.assertRaises(CameraDeckError) as raised:
            deck.get('anti_flicker')
        self.assertEqual(raised.exception.kind, 'unavailable')
        values, unavailable, errors = deck.read_all()
        self.assertIn('anti_flicker', unavailable)
        self.assertNotIn('anti_flicker', values)

    def test_frame_rate_ceiling(self):
        deck = CameraDeck(FakeCameraEndpoint())
        self.assertIsNone(deck.get('max_frame_rate'))                   # no ceiling to start with
        self.assertEqual(deck.get('frame_rate'), 30)
        self.assertEqual(deck.apply('max_frame_rate', 10), 10)
        self.assertEqual(deck.get('frame_rate'), 10)
        deck.set('max_frame_rate', None)
        self.assertIsNone(deck.get('max_frame_rate'))
        with self.assertRaises(CameraDeckError) as raised:
            deck.set('max_frame_rate', 1)
        self.assertEqual(raised.exception.kind, 'rejected')

    def test_frame_rate_is_only_read(self):
        with self.assertRaises(CameraDeckError) as raised:
            CameraDeck(FakeCameraEndpoint()).set('frame_rate', 15)
        self.assertEqual(raised.exception.kind, 'rejected')

    def test_a_long_exposure_lowers_the_frame_rate(self):
        deck = CameraDeck(FakeCameraEndpoint())
        deck.set('auto_exposure', False)
        deck.set('exposure_time', 200000)
        self.assertEqual(deck.get('frame_rate'), 5)

    def test_every_setting_is_read(self):
        values, unavailable, errors = CameraDeck(FakeCameraEndpoint()).read_all()
        self.assertEqual((unavailable, errors), (set(), {}))
        for name in ('anti_flicker', 'anti_flicker_force_min', 'max_frame_rate', 'frame_rate', 'exposure_time'):
            self.assertIn(name, values)


class CameraDeckTest(unittest.TestCase):
    def setUp(self):
        self.endpoint = FakeCameraEndpoint()
        self.deck = CameraDeck(self.endpoint)

    def test_read_all(self):
        values, unavailable, errors = self.deck.read_all()
        self.assertEqual(unavailable, set())
        self.assertEqual(errors, {})
        self.assertEqual(values['color_mode'], 'color')
        self.assertEqual(values['framing'], Framing.default())
        self.assertTrue(values['auto_exposure'])
        self.assertAlmostEqual(values['wb_gain_red'], 0x188 / 256)
        self.assertAlmostEqual(values['exposure_time'], 10000, delta=ROW_US)

    def test_missing_paths_are_unavailable(self):
        deck = CameraDeck(FakeCameraEndpoint(without=('camera.red_gain', 'camera.color')))
        values, unavailable, errors = deck.read_all()
        self.assertEqual(unavailable, {'wb_gain_red', 'color_mode'})
        self.assertNotIn('wb_gain_red', values)
        self.assertEqual(errors, {})

    def test_color(self):
        self.assertEqual(self.deck.apply('color_mode', 'grayscale'), 'grayscale')
        self.assertEqual(self.deck.get('color_mode'), 'grayscale')

    def test_exposure_needs_manual_and_is_rounded_to_rows(self):
        with self.assertRaises(CameraDeckError) as raised:
            self.deck.set('exposure_time', 5000)
        self.assertEqual(raised.exception.kind, 'busy')
        self.assertIn('turn it off first', raised.exception.message)

        self.deck.set('auto_exposure', False)
        actual = self.deck.apply('exposure_time', 10000)
        self.assertNotEqual(actual, 10000)               # whole rows
        self.assertAlmostEqual(actual, 10000, delta=ROW_US)

    def test_exposure_limits(self):
        self.deck.set('auto_exposure', False)
        for value in (0, camera_deck.EXPOSURE_MAX_US + 1):
            with self.assertRaises(CameraDeckError) as raised:
                self.deck.set('exposure_time', value)
            self.assertEqual(raised.exception.kind, 'rejected')
        self.assertEqual([c for c in self.endpoint.calls if c[0] == 'set' and c[1] == 'camera.exposure'], [])

    def test_gains(self):
        with self.assertRaises(CameraDeckError) as raised:
            self.deck.set('wb_gain_red', 1.5)
        self.assertEqual(raised.exception.kind, 'busy')

        self.deck.set('auto_white_balance', False)
        self.assertAlmostEqual(self.deck.apply('wb_gain_red', 1.5), 1.5)
        # Above the limit is cut to it instead of being rejected
        self.assertAlmostEqual(self.deck.apply('wb_gain_blue', 10), camera_deck.GAIN_MAX_RAW / 256)

    def test_set_framing_keeps_the_rest(self):
        self.deck.set('framing', Framing((0, 0, 1280, 720), (1, 1), (1, 1), (1, 1)))
        self.endpoint.set('camera.framing', Framing((0, 0, 1280, 720), (2, 1), (1, 1), (1, 1)).pack(),
                          camera_deck.ValueType.BYTES)
        framing = self.deck.set_framing(crop=(16, 8, 640, 352))
        self.assertEqual(framing.crop, (16, 8, 640, 352))
        self.assertEqual(framing.skip, (2, 1))    # not touched

    def test_framing_is_checked_before_it_is_sent(self):
        with self.assertRaises(CameraDeckError) as raised:
            self.deck.set_framing(scale=4)
        self.assertEqual(raised.exception.kind, 'rejected')
        self.assertEqual([c for c in self.endpoint.calls if c[0] == 'set'], [])

    def test_unknown_setting(self):
        with self.assertRaises(CameraDeckError) as raised:
            self.deck.get('sharpness')
        self.assertEqual(raised.exception.kind, 'unavailable')


if __name__ == '__main__':
    unittest.main()
