"""
Tests of keeping the settings of the camera deck: the file, applying, the scripts in the Crazyflie and the defaults.
Run with: uv run python -m unittest discover test
"""

import os
import tempfile
import unittest

from cflib.crazyflie.apiservice import EndpointNotReadyError, ValueType
from cflib.crazyflie.camera import CameraFraming, Factor, Rect

from cfclient.utils.camera_deck import WIFI_SCRIPT, CameraDeckError
from cfclient.utils.camera_deck_fake import CAMERA_TARGET, ENDPOINT_PATH, FakeCameraEndpoint, fake_deck
from cfclient.utils.camera_settings_store import (DEFAULTS, SETTING_NAMES, apply_values, in_order, reset_to_defaults,
                                                  save_to_store, script_label, store_status)

MEASURED = ('frame_rate', 'ae_brightness', 'awb_scene_color')


def settable(deck):
    """What the deck has now, without what it measures"""
    values, _, _ = deck.read_all()
    for name in MEASURED:
        values.pop(name, None)
    return values


def names_of(items):
    return [name for name, _ in items]


HEADER = 'type: camera_settings\ncontract: bcCam.camera@1.0\nsettings:\n'


class InOrderTest(unittest.TestCase):
    def test_a_manual_setting_is_left_out_while_the_mode_is_automatic(self):
        items = in_order({'auto_exposure': True, 'exposure_time': 5000, 'gain': 2.0, 'auto_white_balance': True,
                          'wb_gain_red': 1.5})
        self.assertEqual(names_of(items), ['auto_exposure', 'auto_white_balance'])

    def test_the_manual_settings_follow_their_mode(self):
        items = in_order({'gain': 2.0, 'exposure_time': 5000, 'auto_exposure': False})
        self.assertEqual(names_of(items), ['auto_exposure', 'exposure_time', 'gain'])

    def test_the_mode_that_is_not_in_the_values_is_taken_from_current(self):
        self.assertEqual(names_of(in_order({'gain': 2.0}, current={'auto_exposure': True})), [])
        self.assertEqual(names_of(in_order({'gain': 2.0}, current={'auto_exposure': False})), ['gain'])

    def test_the_framing_goes_first_and_every_setting_has_a_place(self):
        names = names_of(in_order(dict(DEFAULTS, auto_exposure=False, exposure_time=5000)))
        self.assertEqual(names[0], 'framing')
        self.assertLess(names.index('auto_exposure'), names.index('exposure_time'))
        self.assertEqual(set(DEFAULTS) - set(SETTING_NAMES), set())


class FileTest(unittest.TestCase):
    """The settings file is the one of cf.camera in cflib, read and written through CameraDeck"""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, 'camera.yaml')

    def tearDown(self):
        self.folder.cleanup()

    def write(self, text):
        with open(self.path, 'w') as file:
            file.write(text)

    def test_what_is_exported_is_imported_back(self):
        deck = fake_deck()
        apply_values(deck, {'ae_target': 90, 'color_mode': 'grayscale', 'auto_exposure': False, 'exposure_time': 5000,
                            'gain': 2.0, 'anti_flicker': '60hz', 'mirror': True, 'ae_zones': (3, 3, 1, 1) * 4,
                            'framing': CameraFraming(Rect(0, 0, 640, 352), Factor(1, 1), Factor(1, 1), Factor(1, 1))})
        wanted = settable(deck)
        deck.export_settings(self.path)
        other = fake_deck()
        self.assertEqual(other.import_settings(self.path), {})
        values = settable(other)
        for name, value in wanted.items():
            if name == 'exposure_time':
                self.assertAlmostEqual(values[name], value, delta=100)
            else:
                self.assertEqual(values[name], value, name)

    def test_the_file_is_the_one_of_cflib(self):
        fake_deck().export_settings(self.path)
        with open(self.path) as file:
            text = file.read()
        self.assertTrue(text.startswith(HEADER), text[:80])
        self.assertIn('auto_exposure_target: 64', text)
        self.assertNotIn('\n  frame_rate:', text)       # only measured, not set

    def test_a_file_can_have_some_of_the_settings(self):
        deck = fake_deck()
        self.write(HEADER + '  auto_exposure_target: 90\n')
        self.assertEqual(deck.import_settings(self.path), {})
        self.assertEqual(deck.get('ae_target'), 90)

    def test_a_file_that_is_wrong_changes_nothing_and_says_why(self):
        endpoint = FakeCameraEndpoint()
        deck = fake_deck(endpoint)
        self.write(HEADER + '  auto_exposure_speed: 3\n  auto_exposure_target: 300\n')
        with self.assertRaises(CameraDeckError) as caught:
            deck.import_settings(self.path)
        self.assertEqual(caught.exception.kind, 'rejected')
        self.assertIn('auto_exposure_target', caught.exception.message)
        self.assertEqual([call for call in endpoint.calls if call[0] == 'set'], [])

    def test_a_file_that_is_not_ours_is_refused(self):
        for text in ('', 'just text', '[1, 2]', 'type: other\ncontract: bcCam.camera@1.0\nsettings: {color: true}\n',
                     'type: camera_settings\ncontract: bcCam.camera@1.0\n', HEADER + '  sharp: 2\n',
                     'type: camera_settings\ncontract: bcCam.camera@2.0\nsettings: {color: true}\n', 'a: [unclosed'):
            self.write(text)
            with self.assertRaises(CameraDeckError, msg=text) as caught:
                fake_deck().import_settings(self.path)
            self.assertEqual(caught.exception.kind, 'rejected')

    def test_a_file_that_is_not_text_is_refused(self):
        with open(self.path, 'wb') as file:
            file.write(b'\xff\xfe\x00\x80')
        with self.assertRaises(CameraDeckError):
            fake_deck().import_settings(self.path)

    def test_a_setting_the_deck_refuses_does_not_stop_the_others(self):
        deck = fake_deck()
        self.write(HEADER + '  jpeg_quality: 0\n  auto_exposure_target: 90\n')
        failed = deck.import_settings(self.path)
        self.assertEqual(list(failed), ['jpeg_quality'])
        self.assertEqual(failed['jpeg_quality'].kind, 'rejected')
        self.assertEqual(deck.get('ae_target'), 90)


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
    """The settings are stored with cf.camera of cflib, as the default script of the camera contract"""

    def setUp(self):
        self.endpoint = FakeCameraEndpoint()
        self.deck = fake_deck(self.endpoint)
        self.storage = self.deck.storage

    def test_every_setting_is_stored_in_one_script_of_the_camera_contract(self):
        status = save_to_store(self.deck)
        self.assertEqual(self.storage.script_ids(), [(CAMERA_TARGET, '')])
        self.assertEqual(len(status.stored), 1)
        self.assertTrue(status.size > 0)
        self.assertEqual(status.foreign, [])
        paths = [step.path for step in self.storage.read(CAMERA_TARGET)]
        self.assertIn('auto_exposure_target', paths)
        # The manual values are left out while their mode is automatic, the deck would refuse them
        self.assertNotIn('exposure', paths)

    def test_a_power_up_gives_the_settings_again(self):
        apply_values(self.deck, {'ae_target': 90, 'ae_zones': (3,) * 16, 'auto_exposure': False,
                                 'exposure_time': 5000, 'gain': 2.0, 'anti_flicker': '60hz',
                                 'auto_white_balance': False, 'wb_gain_red': 1.0, 'wb_gain_blue': 2.0,
                                 'mirror': True, 'saturation': 1.5, 'sharpness': 200, 'noise_reduction': False,
                                 'awb_tolerance': 9, 'gamma': tuple(range(0, 150, 10)),
                                 'framing': CameraFraming(Rect(0, 0, 640, 352), Factor(1, 1), Factor(1, 1),
                                                          Factor(1, 1))})
        wanted = settable(self.deck)
        save_to_store(self.deck)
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

    def test_storing_again_replaces_what_was_stored(self):
        apply_values(self.deck, {'color_mode': 'grayscale'})
        save_to_store(self.deck)
        apply_values(self.deck, {'color_mode': 'color'})
        save_to_store(self.deck)
        self.assertEqual(self.storage.script_ids(), [(CAMERA_TARGET, '')])
        steps = {step.path: step.value for step in self.storage.read(CAMERA_TARGET)}
        self.assertTrue(steps['color'])

    def test_the_scripts_of_others_that_win_are_kept_and_told(self):
        self.storage.put('fixed_exposure')
        status = save_to_store(self.deck)
        self.assertEqual([info.name for info in status.foreign], ['fixed_exposure'])
        self.assertEqual(status.settings_of(status.foreign[0]), ['mirror'])
        self.assertIn((ENDPOINT_PATH, 'fixed_exposure'), self.storage.script_ids())

    def test_the_remembered_network_is_left_alone(self):
        self.storage.put(WIFI_SCRIPT, 'wifi.ssid', b'QuatroGansos', ValueType.BYTES)
        status = save_to_store(self.deck)
        self.assertEqual(status.foreign, [])
        self.assertEqual(self.storage.names(), ['', WIFI_SCRIPT])

    def test_a_full_store_gives_a_message_and_stores_nothing(self):
        self.storage.budget = 40
        with self.assertRaises(CameraDeckError) as caught:
            save_to_store(self.deck)
        self.assertEqual(caught.exception.kind, 'rejected')
        self.assertIn('room', caught.exception.message)
        self.assertEqual(self.storage.script_ids(), [])

    def test_a_deck_that_is_not_up_gives_a_message(self):
        self.storage.online = False
        with self.assertRaises(CameraDeckError) as caught:
            save_to_store(self.deck)
        self.assertEqual(caught.exception.kind, 'busy')
        self.assertIn('powered', caught.exception.message)

    def test_the_status_works_when_the_deck_is_not_up(self):
        self.storage.online = False
        self.assertEqual(store_status(self.deck).stored, [])

    def test_the_status_without_an_answer_from_the_deck_does_not_know_what_wins(self):
        save_to_store(self.deck)
        self.storage.put('fixed_exposure')
        self.assertEqual(self.deck.endpoint_path, ENDPOINT_PATH)     # known from when the deck was found
        self.endpoint.unreadable = EndpointNotReadyError('deck:bcCam is not ready')
        status = store_status(self.deck)
        self.assertEqual(len(status.stored), 1)
        self.assertIsNone(status.overridden)
        self.assertEqual(status.foreign, [])

    def test_a_script_is_told_by_its_name_or_what_it_is_for(self):
        save_to_store(self.deck)
        self.storage.put('fixed_exposure')
        labels = [script_label(info) for info in self.storage.scripts()]
        self.assertEqual(labels, ['the default script of bcCam.camera@1.0', 'fixed_exposure'])


class ResetTest(unittest.TestCase):
    def test_the_stored_settings_go_and_the_defaults_are_set(self):
        deck = fake_deck()
        apply_values(deck, {'ae_target': 90, 'color_mode': 'grayscale', 'anti_flicker': '60hz',
                            'auto_white_balance': False})
        save_to_store(deck)
        result = reset_to_defaults(deck)
        self.assertEqual(deck.storage.script_ids(), [])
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

    def test_the_remembered_network_stays_also_when_the_others_go(self):
        deck = fake_deck()
        deck.storage.put(WIFI_SCRIPT, 'wifi.ssid', b'QuatroGansos', ValueType.BYTES)
        save_to_store(deck)
        reset_to_defaults(deck, remove_foreign=True)
        self.assertEqual(deck.storage.names(), [WIFI_SCRIPT])

    def test_a_deck_that_is_not_up_still_has_its_scripts_deleted(self):
        deck = fake_deck()
        save_to_store(deck)
        deck.storage.online = False
        reset_to_defaults(deck)
        self.assertEqual(deck.storage.script_ids(), [])


class JpegQualityTest(unittest.TestCase):
    def test_it_is_stored_and_set_again(self):
        deck = fake_deck(FakeCameraEndpoint())
        self.assertEqual(DEFAULTS['jpeg_quality'], 50)
        apply_values(deck, {'jpeg_quality': 70})
        save_to_store(deck)
        fresh = FakeCameraEndpoint()
        deck.storage._endpoint = fresh
        self.assertEqual(deck.storage.replay(), [])
        self.assertEqual(fake_deck(fresh).get('jpeg_quality'), 70)


if __name__ == '__main__':
    unittest.main()
