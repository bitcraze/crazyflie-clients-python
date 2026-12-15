"""
Tests of keeping the settings of the camera deck: the file, applying, the scripts in the Crazyflie and the defaults.
Run with: uv run python -m unittest discover test
"""

import os
import tempfile
import unittest

from cflib.crazyflie.camera import CameraFraming, Factor, Rect

from cfclient.utils.camera_deck import CameraDeckError
from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, fake_deck
from cfclient.utils.camera_settings_file import (SettingsFileError, dump_settings, parse_settings, read_file,
                                                 write_file)
from cfclient.utils.camera_settings_store import (DEFAULTS, SCRIPT_PREFIX, apply_values, groups_of,
                                                  reset_to_defaults, save_to_store, store_status)

MEASURED = ('frame_rate', 'ae_brightness', 'awb_scene_color')


def settable(deck):
    """What the deck has now, without what it measures"""
    values, _, _ = deck.read_all()
    for name in MEASURED:
        values.pop(name, None)
    return values


def names_of(groups):
    return [name for _, items in groups for name, _ in items]


class GroupsTest(unittest.TestCase):
    def test_a_manual_setting_is_left_out_while_the_mode_is_automatic(self):
        groups = groups_of({'auto_exposure': True, 'exposure_time': 5000, 'gain': 2.0, 'auto_white_balance': True,
                            'wb_gain_red': 1.5})
        self.assertEqual(names_of(groups), ['auto_exposure', 'auto_white_balance'])

    def test_the_manual_settings_follow_their_mode(self):
        groups = groups_of({'gain': 2.0, 'exposure_time': 5000, 'auto_exposure': False})
        self.assertEqual(names_of(groups), ['auto_exposure', 'exposure_time', 'gain'])

    def test_the_mode_that_is_not_in_the_values_is_taken_from_current(self):
        self.assertEqual(names_of(groups_of({'gain': 2.0}, current={'auto_exposure': True})), [])
        self.assertEqual(names_of(groups_of({'gain': 2.0}, current={'auto_exposure': False})), ['gain'])

    def test_only_changes_leaves_out_the_defaults(self):
        values = dict(DEFAULTS, ae_target=100, color_mode='grayscale')
        self.assertEqual(names_of(groups_of(values, only_changes=True)), ['color_mode', 'ae_target'])

    def test_the_groups_run_in_the_order_of_their_names(self):
        values = dict(DEFAULTS, ae_target=100, auto_exposure=False, exposure_time=5000, color_mode='grayscale',
                      auto_white_balance=False, wb_gain_red=1.0, wb_gain_blue=2.0)
        names = [name for name, _ in groups_of(values, only_changes=True)]
        self.assertEqual(names, sorted(names))
        self.assertTrue(all(name.startswith(SCRIPT_PREFIX) for name in names))


class FileTest(unittest.TestCase):
    def test_what_is_written_is_read_back(self):
        values = settable(fake_deck())
        values['framing'] = CameraFraming(Rect(0, 0, 640, 352), Factor(1, 1), Factor(1, 1), Factor(1, 1))
        values['ae_zones'] = (3, 3, 1, 1, 1, 1, 1, 1, 0, 0, 1, 1, 2, 2, 2, 2)
        parsed, warnings = parse_settings(dump_settings(values))
        self.assertEqual(warnings, [])
        self.assertEqual(parsed.keys() - values.keys(), set())
        for name, value in values.items():
            if isinstance(value, float):
                # The deck has gains in steps of 1/256, far from the 4 decimals of the file
                self.assertAlmostEqual(parsed[name], value, delta=0.001, msg=name)
            else:
                self.assertEqual(parsed[name], value, name)

    def test_what_the_deck_only_measures_is_not_written(self):
        text = dump_settings({'frame_rate': 30, 'ae_brightness': 70, 'ae_target': 64})
        self.assertNotIn('frame_rate', text)
        self.assertNotIn('ae_brightness', text)

    def test_a_file_on_disk(self):
        values = settable(fake_deck())
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'camera.yaml')
            write_file(path, values)
            self.assertEqual(read_file(path)[0]['ae_target'], values['ae_target'])

    def test_a_table_of_the_wrong_shape_is_refused(self):
        text = ('type: camera_settings\nversion: 1\nsettings:\n  color_matrix: [[1, 2], [3, 4]]\n  gamma: [1, 2, 3]\n'
                '  lens_shading_gains: {red: [1, 2, 3, 4]}\n  saturation: 3\n  awb_tolerance: 16\n')
        with self.assertRaises(SettingsFileError) as caught:
            parse_settings(text)
        for name in ('color_matrix', 'gamma', 'lens_shading_gains', 'saturation', 'awb_tolerance'):
            self.assertIn(name, str(caught.exception))

    def test_a_file_can_have_some_of_the_settings(self):
        values, _ = parse_settings('type: camera_settings\nversion: 1\nsettings:\n  ae_target: 90\n')
        self.assertEqual(values, {'ae_target': 90})

    def test_an_unknown_setting_is_ignored_with_a_warning(self):
        values, warnings = parse_settings('type: camera_settings\nversion: 1\nsettings:\n  ae_target: 90\n  sharp: 2\n')
        self.assertEqual(values, {'ae_target': 90})
        self.assertIn('sharp', warnings[0])

    def test_everything_that_is_wrong_is_told_and_nothing_is_taken(self):
        text = ('type: camera_settings\nversion: 1\nsettings:\n  ae_target: 300\n  gain_digital: 3\n'
                '  framing: {crop: [0, 0, 1000, 700]}\n  ae_zones: [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], '
                '[0, 0, 0, 0]]\n  mirror: 1\n')
        with self.assertRaises(SettingsFileError) as caught:
            parse_settings(text)
        message = str(caught.exception)
        for name in ('ae_target', 'gain_digital', 'framing', 'ae_zones', 'mirror'):
            self.assertIn(name, message)

    def test_a_file_that_is_not_ours_is_refused(self):
        for text in ('', 'just text', '[1, 2]', 'type: other\nversion: 1\nsettings: {a: 1}\n',
                     'type: camera_settings\nversion: 1\n', 'type: camera_settings\nversion: 1\nsettings: {x: 1}\n',
                     'type: camera_settings\nversion: 2\nsettings: {ae_target: 1}\n', 'a: [unclosed'):
            with self.assertRaises(SettingsFileError, msg=text):
                parse_settings(text)

    def test_a_file_that_is_not_text_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'camera.yaml')
            with open(path, 'wb') as file:
                file.write(b'\xff\xfe\x00\x80')
            with self.assertRaises(SettingsFileError):
                read_file(path)


class ApplyTest(unittest.TestCase):
    def test_the_values_are_set_on_the_deck(self):
        deck = fake_deck()
        result = apply_values(deck, {'ae_target': 90, 'auto_exposure': False, 'exposure_time': 5000, 'gain': 2.0})
        self.assertEqual(result.failed, {})
        self.assertEqual(deck.get('ae_target'), 90)
        self.assertFalse(deck.get('auto_exposure'))
        self.assertAlmostEqual(deck.get('exposure_time'), 5000, delta=100)
        self.assertEqual(deck.get('gain'), 2.0)

    def test_the_manual_values_are_not_sent_while_the_deck_is_automatic(self):
        deck = fake_deck()
        result = apply_values(deck, {'exposure_time': 5000, 'ae_target': 90})
        self.assertEqual(result.applied, ['ae_target'])
        self.assertEqual(result.failed, {})

    def test_a_setting_that_is_refused_does_not_stop_the_others(self):
        deck = fake_deck(FakeCameraEndpoint(without=('camera.mirror',)))
        result = apply_values(deck, {'ae_target': 90, 'mirror': True, 'ae_speed': 3})
        self.assertEqual(list(result.failed), ['mirror'])
        self.assertEqual(deck.get('ae_speed'), 3)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.endpoint = FakeCameraEndpoint()
        self.deck = fake_deck(self.endpoint)
        self.storage = self.deck.storage

    def test_nothing_is_stored_for_the_defaults(self):
        status = save_to_store(self.deck, settable(self.deck))
        self.assertEqual(status.ours, [])
        self.assertEqual(self.storage.names(), [])

    def test_the_changes_are_stored_in_scripts_of_ours(self):
        apply_values(self.deck, {'ae_target': 90, 'auto_exposure': False, 'exposure_time': 5000, 'gain': 2.0,
                                 'color_mode': 'grayscale'})
        status = save_to_store(self.deck, settable(self.deck))
        self.assertEqual([info.name for info in status.ours],
                         ['cfc.1_view', 'cfc.2_tuning', 'cfc.4_exposure'])
        self.assertTrue(status.size > 0)
        self.assertEqual(status.foreign, [])

    def test_a_power_up_gives_the_settings_again(self):
        apply_values(self.deck, {'ae_target': 90, 'ae_zones': (3,) * 16, 'auto_exposure': False,
                                 'exposure_time': 5000, 'gain': 2.0, 'anti_flicker': '60hz',
                                 'auto_white_balance': False, 'wb_gain_red': 1.0, 'wb_gain_blue': 2.0,
                                 'mirror': True, 'saturation': 1.5, 'sharpness': 200, 'noise_reduction': False,
                                 'awb_tolerance': 9, 'gamma': tuple(range(0, 150, 10)),
                                 'framing': CameraFraming(Rect(0, 0, 640, 352), Factor(1, 1), Factor(1, 1),
                                                          Factor(1, 1))})
        wanted = settable(self.deck)
        save_to_store(self.deck, wanted)
        # A deck that has just come up, with the scripts replayed
        fresh = FakeCameraEndpoint()
        self.storage._endpoint = fresh
        self.assertEqual(self.storage.replay(), [])
        values, _, _ = fake_deck(fresh).read_all()
        for name, value in wanted.items():
            if name in ('exposure_time',):
                self.assertAlmostEqual(values[name], value, delta=100)
            else:
                self.assertEqual(values[name], value, name)

    def test_a_store_with_small_scripts_gets_them_in_parts(self):
        self.storage.max_script_size = 180
        apply_values(self.deck, {'ae_target': 90, 'ae_detect_range': 20, 'ae_converge_range': 9, 'ae_speed': 3,
                                 'ae_max_periods': 4})
        wanted = settable(self.deck)
        status = save_to_store(self.deck, wanted)
        self.assertEqual([info.name for info in status.ours], ['cfc.2_tuning', 'cfc.2_tuning.2'])
        self.assertTrue(all(info.size <= 180 for info in status.ours))
        fresh = FakeCameraEndpoint()
        self.storage._endpoint = fresh
        self.assertEqual(self.storage.replay(), [])
        self.assertEqual(fake_deck(fresh).get('ae_max_periods'), 4)

    def test_storing_again_replaces_what_was_stored(self):
        apply_values(self.deck, {'ae_target': 90, 'color_mode': 'grayscale'})
        save_to_store(self.deck, settable(self.deck))
        apply_values(self.deck, {'color_mode': 'color'})
        status = save_to_store(self.deck, settable(self.deck))
        self.assertEqual([info.name for info in status.ours], ['cfc.2_tuning'])

    def test_the_scripts_of_others_are_kept_and_told(self):
        self.storage.put('fixed_exposure')
        apply_values(self.deck, {'ae_target': 90})
        status = save_to_store(self.deck, settable(self.deck))
        self.assertEqual([info.name for info in status.foreign], ['fixed_exposure'])
        self.assertEqual(len(status.ours), 1)

    def test_a_full_store_gives_a_message_and_leaves_nothing_half_written(self):
        apply_values(self.deck, {'ae_target': 90, 'color_mode': 'grayscale'})
        self.storage.budget = 40
        with self.assertRaises(CameraDeckError) as caught:
            save_to_store(self.deck, settable(self.deck))
        self.assertEqual(caught.exception.kind, 'rejected')
        self.assertIn('room', caught.exception.message)
        self.assertEqual(self.storage.names(), [])

    def test_a_deck_that_is_not_up_gives_a_message(self):
        apply_values(self.deck, {'ae_target': 90})
        self.storage.online = False
        with self.assertRaises(CameraDeckError) as caught:
            save_to_store(self.deck, settable(self.deck))
        self.assertEqual(caught.exception.kind, 'busy')
        self.assertIn('powered', caught.exception.message)

    def test_the_status_works_when_the_deck_is_not_up(self):
        self.storage.online = False
        self.assertEqual(store_status(self.deck).ours, [])


class ResetTest(unittest.TestCase):
    def test_the_stored_settings_go_and_the_defaults_are_set(self):
        deck = fake_deck()
        apply_values(deck, {'ae_target': 90, 'color_mode': 'grayscale', 'anti_flicker': '60hz',
                            'auto_white_balance': False})
        save_to_store(deck, settable(deck))
        result = reset_to_defaults(deck)
        self.assertEqual(deck.storage.names(), [])
        self.assertEqual(deck.get('ae_target'), DEFAULTS['ae_target'])
        self.assertEqual(deck.get('color_mode'), 'color')
        self.assertEqual(deck.get('anti_flicker'), '50hz')
        self.assertTrue(deck.get('auto_white_balance'))
        self.assertEqual(result.failed, {})

    def test_the_scripts_of_others_stay_unless_asked(self):
        deck = fake_deck()
        deck.storage.put('fixed_exposure')
        reset_to_defaults(deck)
        self.assertEqual(deck.storage.names(), ['fixed_exposure'])
        reset_to_defaults(deck, remove_foreign=True)
        self.assertEqual(deck.storage.names(), [])

    def test_a_deck_that_is_not_up_still_has_its_scripts_deleted(self):
        deck = fake_deck()
        apply_values(deck, {'ae_target': 90})
        save_to_store(deck, settable(deck))
        deck.storage.online = False
        reset_to_defaults(deck)
        self.assertEqual(deck.storage.names(), [])


class JpegQualityTest(unittest.TestCase):
    def test_it_is_stored_only_when_it_is_not_the_default(self):
        deck = fake_deck(FakeCameraEndpoint())
        self.assertEqual(DEFAULTS['jpeg_quality'], 40)
        save_to_store(deck, settable(deck))
        self.assertEqual(deck.storage.names(), [])
        apply_values(deck, {'jpeg_quality': 70})
        status = save_to_store(deck, settable(deck))
        self.assertEqual([info.name for info in status.ours], ['cfc.8_picture'])
        fresh = FakeCameraEndpoint()
        deck.storage._endpoint = fresh
        self.assertEqual(deck.storage.replay(), [])
        self.assertEqual(fake_deck(fresh).get('jpeg_quality'), 70)

    def test_the_file_takes_1_to_100(self):
        header = 'type: camera_settings\nversion: 1\nsettings:\n'
        self.assertEqual(parse_settings(header + '  jpeg_quality: 85\n')[0]['jpeg_quality'], 85)
        for wrong in (0, 101):
            with self.assertRaises(SettingsFileError):
                parse_settings(header + '  jpeg_quality: %d\n' % wrong)


if __name__ == '__main__':
    unittest.main()
