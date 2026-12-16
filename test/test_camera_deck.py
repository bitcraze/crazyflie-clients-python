"""
Tests of the camera deck settings (cfclient.utils.camera_deck) against a fake deck that follows the rules of the
firmware. Run with: uv run python -m unittest discover test
"""

import unittest

from cflib.crazyflie.apiservice import ValueType
from cflib.crazyflie.camera import Factor, Rect

from cfclient.utils import camera_deck
from cfclient.utils.camera_deck import (DEFAULT_FRAMING, CameraDeck, CameraDeckError, CameraFraming, LensShadingGains,
                                        check_framing, crop_steps, output_size, valid_scales)
from cfclient.utils.camera_deck_fake import ROW_US, FakeCameraEndpoint, FakeCrazyflie, _pack_framing, fake_deck


class FramingTest(unittest.TestCase):
    def test_cflib_sends_the_layout_the_firmware_reads(self):
        endpoint = FakeCameraEndpoint()
        deck = fake_deck(endpoint)
        deck.set('framing', CameraFraming((2, 4, 1248, 704), (1, 2), (1, 1), (2, 2)))
        # u16 x, y, width, height little endian, then skip x, y, binning x, y, scale x, y
        expected = bytes.fromhex('0200 0400 e004 c002 01 02 01 01 02 02'.replace(' ', ''))
        self.assertEqual(endpoint._state['camera.framing'], expected)
        self.assertEqual(deck.get('framing'), CameraFraming((2, 4, 1248, 704), (1, 2), (1, 1), (2, 2)))

    def test_default_is_accepted(self):
        self.assertIsNone(check_framing(DEFAULT_FRAMING))

    def test_rejected(self):
        default = DEFAULT_FRAMING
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

    def test_the_steps_of_the_crop_window_grow_with_skip_and_binning(self):
        self.assertEqual(crop_steps(), (16, 8))
        self.assertEqual(crop_steps((3, 2), (1, 1)), (48, 16))
        self.assertEqual(crop_steps((1, 2), (2, 1)), (32, 16))

    def test_a_window_that_fits_the_steps_is_accepted_and_one_that_does_not_is_not(self):
        for skip, binning, width, height, ok in (
                ((2, 2), (1, 1), 1280, 720, True),
                ((3, 1), (1, 1), 1248, 720, True),
                ((3, 1), (1, 1), 1280, 720, False),         # 1280 is not a multiple of 48
                ((1, 3), (1, 1), 1280, 720, True),          # 720 is a multiple of 24
                ((1, 4), (1, 1), 1280, 720, False),         # but not of 32
                ((1, 2), (2, 1), 1280, 720, True),
                ((1, 1), (2, 1), 1264, 720, False)):        # 1264 is not a multiple of 32
            framing = CameraFraming((0, 0, width, height), skip, binning, (1, 1))
            self.assertEqual(check_framing(framing) is None, ok, msg=framing)

    def test_the_scales_on_offer_follow_skip_binning_and_where_the_window_starts(self):
        self.assertEqual(valid_scales(1280, 720, skip=(2, 2)), [1])                  # 640 x 360, then nothing divides
        self.assertEqual(valid_scales(1280, 704, binning=(2, 1)), [1, 2, 4])
        self.assertEqual(valid_scales(1280, 704, binning=(2, 1), x=0), [1, 2, 4])
        self.assertEqual(valid_scales(1152, 704, binning=(2, 1), x=8), [1, 2])       # a quarter needs x % 16 == 0
        self.assertEqual(valid_scales(1152, 704, binning=(2, 1), x=16), [1, 2, 4])

    def test_output_size_with_skip_and_binning(self):
        self.assertEqual(output_size(CameraFraming((0, 0, 1280, 720), (1, 2), (2, 1), (1, 1))), (640, 360))

    def test_output_size(self):
        self.assertEqual(output_size(DEFAULT_FRAMING._replace(scale=(2, 2))), (640, 360))


class SettingsTest(unittest.TestCase):
    """The firmware of today takes the exposure in sensor rows, the length of a row depends on the framing"""

    def test_exposure_is_in_microseconds(self):
        deck = fake_deck(FakeCameraEndpoint())
        deck.set('auto_exposure', False)
        self.assertEqual(deck.apply('exposure_time', 10000), 10005)    # the deck rounds to whole rows

    def test_a_firmware_with_the_exposure_in_rows_is_not_available(self):
        """cflib checks the type of what it reads, so the exposure of the first firmware, in rows, is not taken for
        microseconds: it is not available, and the panel greys it out. Setting it is refused by the deck."""
        deck = fake_deck(FakeCameraEndpoint(exposure_rows=True))
        with self.assertRaises(CameraDeckError) as raised:
            deck.get('exposure_time')
        self.assertEqual(raised.exception.kind, 'unavailable')
        self.assertIn('exposure_time', deck.read_all()[1])
        deck.set('auto_exposure', False)
        with self.assertRaises(CameraDeckError) as raised:
            deck.set('exposure_time', 10000)
        self.assertEqual(raised.exception.kind, 'rejected')

    def test_anti_flicker_is_one_setting_made_of_two(self):
        endpoint = FakeCameraEndpoint()
        deck = fake_deck(endpoint)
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
        deck = fake_deck(FakeCameraEndpoint(without=('camera.anti_flicker', 'camera.mains_frequency')))
        with self.assertRaises(CameraDeckError) as raised:
            deck.get('anti_flicker')
        self.assertEqual(raised.exception.kind, 'unavailable')
        values, unavailable, errors = deck.read_all()
        self.assertIn('anti_flicker', unavailable)
        self.assertNotIn('anti_flicker', values)

    def test_frame_rate_ceiling(self):
        deck = fake_deck(FakeCameraEndpoint())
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
            fake_deck(FakeCameraEndpoint()).set('frame_rate', 15)
        self.assertEqual(raised.exception.kind, 'rejected')

    def test_a_long_exposure_lowers_the_frame_rate(self):
        deck = fake_deck(FakeCameraEndpoint())
        deck.set('auto_exposure', False)
        deck.set('exposure_time', 200000)
        self.assertEqual(deck.get('frame_rate'), 5)

    def test_every_setting_is_read(self):
        values, unavailable, errors = fake_deck(FakeCameraEndpoint()).read_all()
        self.assertEqual((unavailable, errors), (set(), {}))
        for name in ('anti_flicker', 'anti_flicker_force_min', 'max_frame_rate', 'frame_rate', 'exposure_time', 'gain',
                     'gain_digital', 'ae_target', 'ae_detect_range', 'ae_converge_range', 'ae_speed', 'ae_max_periods',
                     'ae_zones', 'ae_brightness'):
            self.assertIn(name, values)


class SetFramingTest(unittest.TestCase):
    def test_skip_and_binning_are_set_and_the_rest_stays(self):
        deck = fake_deck(FakeCameraEndpoint())
        deck.set_framing(crop=(0, 0, 1280, 704), scale=1, skip=(1, 2), binning=(2, 1))
        got = deck.get('framing')
        self.assertEqual((got.skip, got.binning, got.scale), ((1, 2), (2, 1), (1, 1)))
        deck.set_framing(scale=2)
        got = deck.get('framing')
        self.assertEqual((got.skip, got.binning, got.scale), ((1, 2), (2, 1), (2, 2)))

    def test_what_does_not_fit_is_refused(self):
        deck = fake_deck(FakeCameraEndpoint())
        with self.assertRaises(CameraDeckError):
            deck.set_framing(skip=(2, 1), binning=(2, 1))


class OrientationTest(unittest.TestCase):
    """Mirror and flip are settings of the deck that cflib may not have yet: then they are not available, which the
    panel shows by greying them out, and they work as soon as cflib has them"""

    def setUp(self):
        self.deck = fake_deck(FakeCameraEndpoint())

    def test_the_picture_is_upright_until_it_is_mirrored_or_flipped(self):
        self.assertEqual((self.deck.get('mirror'), self.deck.get('flip')), (False, False))

    def test_mirror_and_flip_are_set_apart(self):
        self.assertEqual(self.deck.apply('mirror', True), True)
        self.assertEqual((self.deck.get('mirror'), self.deck.get('flip')), (True, False))
        self.assertEqual(self.deck.apply('flip', True), True)
        self.assertEqual(self.deck.apply('mirror', False), False)
        self.assertEqual((self.deck.get('mirror'), self.deck.get('flip')), (False, True))


class GainTest(unittest.TestCase):
    def setUp(self):
        self.deck = fake_deck(FakeCameraEndpoint())

    def refused(self, action, kind):
        with self.assertRaises(CameraDeckError) as raised:
            action()
        self.assertEqual(raised.exception.kind, kind)

    def test_the_analog_gain_is_in_times_and_set_in_sixteenths(self):
        self.assertEqual(self.deck.get('gain'), 1.5)                          # 24 sixteenths
        self.deck.set('auto_exposure', False)
        self.assertEqual(self.deck.apply('gain', 2.0), 2.0)
        self.assertEqual(self.deck.apply('gain', 16.0), 16.0)

    def test_a_gain_outside_what_the_sensor_has_is_cut_to_it(self):
        self.deck.set('auto_exposure', False)
        self.assertEqual(self.deck.apply('gain', 99), 16.0)
        self.assertEqual(self.deck.apply('gain', 0.5), 17 / 16)

    def test_the_digital_gain_is_1_2_or_4(self):
        self.deck.set('auto_exposure', False)
        for value in (2, 4, 1):
            self.assertEqual(self.deck.apply('gain_digital', value), value)
        self.refused(lambda: self.deck.set('gain_digital', 3), 'rejected')

    def test_both_gains_are_refused_while_auto_exposure_is_on(self):
        self.refused(lambda: self.deck.set('gain', 2.0), 'busy')
        self.refused(lambda: self.deck.set('gain_digital', 2), 'busy')


class AutoExposureTest(unittest.TestCase):
    def setUp(self):
        self.deck = fake_deck(FakeCameraEndpoint())

    def refused(self, action, kind='rejected'):
        with self.assertRaises(CameraDeckError) as raised:
            action()
        self.assertEqual(raised.exception.kind, kind)

    def test_it_starts_with_the_values_the_firmware_has(self):
        values, _, _ = self.deck.read_all()
        for name, value in camera_deck.AE_DEFAULTS.items():
            self.assertEqual(values[name], value, name)

    def test_the_settings_are_changed_with_no_need_to_turn_auto_exposure_off(self):
        for name, value in (('ae_target', 100), ('ae_speed', 15), ('ae_detect_range', 127), ('ae_converge_range', 0),
                            ('ae_max_periods', 32)):
            self.assertEqual(self.deck.apply(name, value), value, name)

    def test_values_the_deck_does_not_take_are_refused_by_it(self):
        self.refused(lambda: self.deck.set('ae_speed', 16))
        self.refused(lambda: self.deck.set('ae_detect_range', 128))
        self.refused(lambda: self.deck.set('ae_max_periods', 0))
        self.refused(lambda: self.deck.set('ae_max_periods', 33))

    def test_the_zones_are_16_weights_of_0_to_3_and_one_has_to_count(self):
        zones = tuple(range(4)) * 4
        self.assertEqual(self.deck.apply('ae_zones', zones), zones)
        self.refused(lambda: self.deck.set('ae_zones', (1,) * 15))
        self.refused(lambda: self.deck.set('ae_zones', (4,) + (1,) * 15))
        self.refused(lambda: self.deck.set('ae_zones', (0,) * 16))

    def test_the_measured_brightness_is_only_read(self):
        self.assertEqual(self.deck.get('ae_brightness'), 68)
        self.refused(lambda: self.deck.set('ae_brightness', 10))

    def test_a_firmware_without_them_says_so_for_each(self):
        without = ['camera.gain_analog', 'camera.gain_digital', 'camera.auto_exposure_target',
                   'camera.auto_exposure_zone_weights', 'camera.auto_exposure_brightness']
        values, unavailable, errors = fake_deck(FakeCameraEndpoint(without=without)).read_all()
        self.assertEqual(unavailable, {'gain', 'gain_digital', 'ae_target', 'ae_zones', 'ae_brightness'})
        self.assertEqual(errors, {})
        self.assertIn('ae_speed', values)


class PictureTest(unittest.TestCase):
    def setUp(self):
        self.endpoint = FakeCameraEndpoint()
        self.deck = fake_deck(self.endpoint)

    def test_the_saturation_is_a_multiplier_of_128_steps(self):
        self.assertEqual(self.deck.apply('saturation', 1.5), 1.5)
        self.assertEqual(self.endpoint._state['camera.saturation'], 192)
        self.deck.set('saturation', 9.0)
        self.assertEqual(self.endpoint._state['camera.saturation'], 255)

    def test_the_tables_go_to_the_deck_and_back(self):
        matrix = ((77, 150, 29), (-43, -85, 128), (128, -107, -21))
        curve = tuple(range(0, 150, 10))
        gains = LensShadingGains((1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 127))
        for name, value in (('color_matrix', matrix), ('gamma', curve), ('lens_shading_gains', gains)):
            self.assertEqual(self.deck.apply(name, value), value, name)

    def test_the_scene_color_is_only_read(self):
        self.assertEqual(tuple(self.deck.get('awb_scene_color')), (96, 128, 80))
        with self.assertRaises(CameraDeckError):
            self.deck.set('awb_scene_color', (1, 2, 3))


class CameraDeckTest(unittest.TestCase):
    def setUp(self):
        self.endpoint = FakeCameraEndpoint()
        self.deck = fake_deck(self.endpoint)

    def test_read_all(self):
        values, unavailable, errors = self.deck.read_all()
        self.assertEqual(unavailable, set())
        self.assertEqual(errors, {})
        self.assertEqual(values['color_mode'], 'color')
        self.assertEqual(values['framing'], DEFAULT_FRAMING)
        self.assertTrue(values['auto_exposure'])
        self.assertAlmostEqual(values['wb_gain_red'], 0x188 / 256)
        self.assertAlmostEqual(values['exposure_time'], 10000, delta=ROW_US)

    def test_missing_paths_are_unavailable(self):
        deck = fake_deck(FakeCameraEndpoint(without=('camera.white_balance_red_gain', 'camera.color')))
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

    def test_the_shortest_exposure_is_one_row(self):
        self.deck.set('auto_exposure', False)
        self.assertAlmostEqual(self.deck.apply('exposure_time', 0), ROW_US, delta=1)

    def test_exposure_limits(self):
        self.deck.set('auto_exposure', False)
        for value in (-1, camera_deck.EXPOSURE_MAX_US + 1):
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
        self.deck.set('framing', CameraFraming((0, 0, 1280, 720), (1, 1), (1, 1), (1, 1)))
        self.endpoint.set('camera.framing', _pack_framing(CameraFraming((0, 0, 1280, 720), (2, 1), (1, 1), (1, 1))),
                          ValueType.BYTES)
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
            self.deck.get('brightness')
        self.assertEqual(raised.exception.kind, 'unavailable')


class FindTest(unittest.TestCase):
    """The deck is found by its contract, which it has to answer for"""

    def test_a_deck_that_answers_is_found_with_its_path(self):
        cf = FakeCrazyflie(FakeCameraEndpoint())
        deck = CameraDeck.from_crazyflie(cf)
        self.assertIsNotNone(deck)
        self.assertEqual(deck.endpoint_path, 'deck:bcCam')

    def test_no_deck_is_none(self):
        endpoint = FakeCameraEndpoint()
        cf = FakeCrazyflie(endpoint)
        cf.apiservice.contract = lambda contract, timeout=None: endpoint.contract('other@0.1', timeout)
        self.assertIsNone(CameraDeck.from_crazyflie(cf))

    def test_a_deck_that_starts_up_is_not_ready(self):
        from cflib.crazyflie.apiservice import EndpointNotReadyError
        endpoint = FakeCameraEndpoint()
        endpoint.unreadable = EndpointNotReadyError('deck:bcCam is not ready')
        with self.assertRaises(CameraDeckError) as raised:
            CameraDeck.from_crazyflie(FakeCrazyflie(endpoint))
        self.assertEqual(raised.exception.kind, 'busy')

    def test_a_deck_that_does_not_answer_says_to_restart_it(self):
        from cflib.crazyflie.apiservice import CrazyflieApiserviceError, FirmwareErrno
        endpoint = FakeCameraEndpoint()
        endpoint.unreadable = CrazyflieApiserviceError(FirmwareErrno.ETIMEDOUT, False)
        with self.assertRaises(CameraDeckError) as raised:
            CameraDeck.from_crazyflie(FakeCrazyflie(endpoint))
        self.assertEqual(raised.exception.kind, 'no_answer')

    def test_a_recorded_setting_has_the_full_path_of_the_deck(self):
        deck = fake_deck()
        script = deck.stored('cfc.test')
        deck.record(script, 'color_mode', 'grayscale')
        self.assertEqual([step[1] for step in script.steps], ['camera.color'])


class ContractVersionTest(unittest.TestCase):
    """Firmware faf07c5 and later has camera contract 0.2, which cflib ad51426 does not look for: the client finds
    it itself, and follows its framing rule (binning refuses skipping of rows too)"""

    binned_and_rows_skipped = CameraFraming(Rect(0, 0, 1280, 704), Factor(1, 2), Factor(2, 1), Factor(1, 1))

    def test_a_deck_with_0_1_is_found_as_before(self):
        deck = CameraDeck.from_crazyflie(FakeCrazyflie(FakeCameraEndpoint()))
        self.assertEqual(deck.contract_version, (0, 1))
        deck.set('framing', self.binned_and_rows_skipped)

    def test_a_deck_with_0_2_is_found_and_its_settings_work(self):
        cf = FakeCrazyflie(FakeCameraEndpoint(contract_version=(0, 2)))
        deck = CameraDeck.from_crazyflie(cf)
        self.assertEqual((deck.contract_version, deck.endpoint_path), ((0, 2), 'deck:bcCam'))
        self.assertEqual(deck.get('jpeg_quality'), 40)
        deck.set('jpeg_quality', 60)
        self.assertEqual(deck.get('jpeg_quality'), 60)
        script = deck.stored('cfc.test')
        deck.record(script, 'color_mode', 'grayscale')
        self.assertEqual([step[1] for step in script.steps], ['camera.color'])

    def test_binning_with_skipped_rows_is_refused_on_0_2_without_sending(self):
        endpoint = FakeCameraEndpoint(contract_version=(0, 2))
        deck = CameraDeck.from_crazyflie(FakeCrazyflie(endpoint))
        with self.assertRaises(CameraDeckError) as raised:
            deck.set('framing', self.binned_and_rows_skipped)
        self.assertIn('binning x 2 needs skip x and y 1', raised.exception.message)
        self.assertEqual([c for c in endpoint.calls if c[0] == 'set' and c[1] == 'camera.framing'], [])

    def test_the_lookup_of_0_2_is_not_kept_for_a_deck_with_0_1(self):
        cf = FakeCrazyflie(FakeCameraEndpoint(contract_version=(0, 2)))
        CameraDeck.from_crazyflie(cf)
        older = FakeCameraEndpoint()
        cf.apiservice.contract = lambda contract, timeout=None: older.contract(contract, timeout)
        self.assertEqual(CameraDeck.from_crazyflie(cf).contract_version, (0, 1))

    def test_no_deck_at_either_version_is_none(self):
        endpoint = FakeCameraEndpoint(contract_version=(0, 3))
        self.assertIsNone(CameraDeck.from_crazyflie(FakeCrazyflie(endpoint)))

    def test_the_rule_follows_the_version(self):
        framing = self.binned_and_rows_skipped
        self.assertIsNone(camera_deck.check_framing(framing))
        self.assertEqual(camera_deck.check_framing(framing, (0, 2)), 'binning x 2 needs skip x and y 1')
        self.assertEqual(camera_deck.check_framing(framing._replace(skip=Factor(2, 1)), (0, 2)),
                         'binning x 2 needs skip x and y 1')


class JpegQualityDeckTest(unittest.TestCase):
    def test_it_is_read_and_set(self):
        deck = fake_deck()
        self.assertEqual(deck.get('jpeg_quality'), 40)
        deck.apply('jpeg_quality', 75)
        self.assertEqual(deck.get('jpeg_quality'), 75)

    def test_a_value_out_of_range_is_refused(self):
        deck = fake_deck()
        with self.assertRaises(CameraDeckError) as raised:
            deck.apply('jpeg_quality', 0)
        self.assertEqual(raised.exception.kind, 'rejected')

    def test_a_firmware_without_it_says_it_is_unavailable(self):
        _, unavailable, _ = fake_deck(FakeCameraEndpoint(without=('camera.jpeg_quality',))).read_all()
        self.assertIn('jpeg_quality', unavailable)


if __name__ == '__main__':
    unittest.main()
