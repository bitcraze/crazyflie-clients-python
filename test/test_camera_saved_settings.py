"""
Tests of the saved settings of the camera tab: import, export, store in the Crazyflie and reset, from the controller
that does them to the buttons of the panel and the questions of the tab.
Run with: uv run python -m unittest discover test
"""

import importlib
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from cfclient.ui.camera_deck_controller import CameraDeckController  # noqa: E402
from cfclient.ui.widgets.camera_settings import CameraSettingsPanel  # noqa: E402
from cfclient.utils.camera_deck_fake import CAMERA_TARGET, fake_deck  # noqa: E402
from cfclient.utils.camera_settings_store import apply_values, save_to_store  # noqa: E402

HEADER = 'type: camera_settings\ncontract: bcCam.camera@1.0\nsettings:\n'
tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
APP = QApplication.instance() or QApplication([])


def wait_for(signal, start, seconds=3):
    """Run what starts, and wait for the signal. Returns what the signal said."""
    loop = QEventLoop()
    said = []
    signal.connect(lambda *args: (said.append(args), loop.quit()))
    QTimer.singleShot(0, start)
    QTimer.singleShot(seconds * 1000, loop.quit)
    loop.exec()
    return said[0] if said else None


class ControllerStoreTest(unittest.TestCase):
    def setUp(self):
        self.deck = fake_deck()
        self.controller = CameraDeckController()
        self.controller.attach(self.deck)
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, 'camera.yaml')

    def tearDown(self):
        self.controller.stop()
        self.folder.cleanup()

    def finished(self, start):
        result = wait_for(self.controller.storeActionFinished, start)
        # The status that follows is told a moment after
        loop = QEventLoop()
        QTimer.singleShot(200, loop.quit)
        loop.exec()
        return result

    def test_the_settings_are_exported_to_a_file(self):
        apply_values(self.deck, {'ae_target': 90})
        action, ok, message = self.finished(lambda: self.controller.export_settings(self.path))
        self.assertEqual((action, ok), ('export', True))
        self.assertIn('camera.yaml', message)
        with open(self.path) as file:
            self.assertIn('auto_exposure_target: 90', file.read())

    def test_a_file_is_imported_and_the_panel_is_told_what_the_deck_has(self):
        with open(self.path, 'w') as file:
            file.write(HEADER + '  auto_exposure_target: 90\n  color: false\n')
        read = []
        self.controller.settingsRead.connect(lambda values, unavailable: read.append(values))
        action, ok, message = self.finished(lambda: self.controller.import_settings(self.path))
        self.assertEqual((action, ok), ('import', True))
        self.assertEqual(self.deck.get('ae_target'), 90)
        self.assertEqual(read[-1]['color_mode'], 'grayscale')
        self.assertEqual(self.deck.storage.script_ids(), [])

    def test_a_file_can_be_stored_in_the_crazyflie_as_it_is_imported(self):
        with open(self.path, 'w') as file:
            file.write(HEADER + '  auto_exposure_target: 90\n')
        action, ok, message = self.finished(lambda: self.controller.import_settings(self.path, keep=True))
        self.assertTrue(ok, message)
        self.assertIn('Stored in the Crazyflie', message)
        self.assertEqual(self.deck.storage.script_ids(), [(CAMERA_TARGET, '')])
        steps = {step.path: step.value for step in self.deck.storage.read(CAMERA_TARGET)}
        self.assertEqual(steps['auto_exposure_target'], 90)

    def test_a_file_that_is_wrong_changes_nothing_and_says_why(self):
        with open(self.path, 'w') as file:
            file.write(HEADER + '  auto_exposure_target: 900\n  auto_exposure_speed: 3\n')
        action, ok, message = self.finished(lambda: self.controller.import_settings(self.path))
        self.assertFalse(ok)
        self.assertIn('auto_exposure_target', message)
        self.assertEqual(self.deck.get('ae_speed'), 8)

    def test_a_file_that_is_not_there_says_so(self):
        action, ok, message = self.finished(lambda: self.controller.import_settings(self.path + '.none'))
        self.assertFalse(ok)

    def test_saving_stores_what_the_deck_has_and_tells_what_is_stored(self):
        apply_values(self.deck, {'ae_target': 90})
        statuses = []
        self.controller.storeStatusChanged.connect(lambda status, problem: statuses.append(status))
        action, ok, message = self.finished(self.controller.save_settings)
        self.assertEqual((action, ok), ('save', True))
        self.assertEqual(self.deck.storage.script_ids(), [(CAMERA_TARGET, '')])
        self.assertTrue(statuses and len(statuses[-1].stored) == 1)

    def test_saving_tells_the_scripts_of_others_that_win(self):
        self.deck.storage.put('fixed_exposure')
        action, ok, message = self.finished(self.controller.save_settings)
        self.assertTrue(ok, message)
        self.assertIn('fixed_exposure', message)

    def test_a_deck_that_is_not_up_says_why_it_was_not_stored(self):
        apply_values(self.deck, {'ae_target': 90})
        self.deck.storage.online = False
        action, ok, message = self.finished(self.controller.save_settings)
        self.assertFalse(ok)
        self.assertIn('powered', message)

    def test_reset_deletes_what_is_stored_and_sets_the_defaults(self):
        apply_values(self.deck, {'ae_target': 90})
        save_to_store(self.deck)
        action, ok, message = self.finished(self.controller.reset_settings)
        self.assertEqual((action, ok), ('reset', True))
        self.assertEqual(self.deck.storage.script_ids(), [])
        self.assertEqual(self.deck.get('ae_target'), 64)
        self.assertNotIn('mirror', message)     # what the firmware lacks is not a problem of the reset

    def test_the_status_is_told_when_the_deck_is_found(self):
        self.deck.storage.put('fixed_exposure')
        controller = CameraDeckController()
        status, problem = wait_for(controller.storeStatusChanged, lambda: controller.attach(self.deck))
        controller.stop()
        self.assertEqual([i.name for i in status.foreign], ['fixed_exposure'])
        self.assertEqual(problem, '')


class PanelStoreTest(unittest.TestCase):
    def setUp(self):
        self.panel = CameraSettingsPanel()

    def buttons(self):
        return {button.text(): button for button in self.panel._store_buttons}

    def test_each_button_asks_for_its_action(self):
        asked = []
        for signal in ('saveRequested', 'resetRequested', 'importRequested', 'exportRequested'):
            getattr(self.panel, signal).connect(lambda signal=signal: asked.append(signal))
        for button in self.panel._store_buttons:
            button.click()
        self.assertEqual(asked, ['saveRequested', 'importRequested', 'exportRequested', 'resetRequested'])

    def test_the_buttons_are_above_the_sections_and_not_in_one(self):
        self.panel.show()
        bar = self.panel._rows['saved_settings']
        self.assertEqual({b.text() for b in self.panel._store_buttons},
                         {'Store', 'Import', 'Export', 'Reset'})
        self.assertTrue(all(b.isVisible() for b in self.panel._store_buttons))
        self.assertEqual({b.y() for b in self.panel._store_buttons}, {self.panel._store_buttons[0].y()})
        self.assertLess(bar.mapTo(self.panel, bar.rect().bottomLeft()).y(),
                        self.panel._accordion.mapTo(self.panel, self.panel._accordion.rect().topLeft()).y() + 1)

    def test_the_buttons_wait_while_one_of_them_works(self):
        self.panel.set_store_busy(True)
        self.assertFalse(any(button.isEnabled() for button in self.panel._store_buttons))
        self.panel.set_store_busy(False)
        self.assertTrue(all(button.isEnabled() for button in self.panel._store_buttons))

    def test_the_buttons_are_locked_when_the_settings_are(self):
        self.panel.set_locked(True, 'No camera deck')
        self.assertFalse(any(button.isEnabled() for button in self.panel._store_buttons))
        self.panel.set_locked(False)
        self.assertTrue(all(button.isEnabled() for button in self.panel._store_buttons))

    def test_the_label_tells_what_is_stored(self):
        deck = fake_deck()
        self.panel.set_store_status(None, '')
        self.assertIn('Connect', self.panel._store_label.text())
        self.panel.set_store_status(None, 'update it')
        self.assertIn('update it', self.panel._store_label.toolTip())
        apply_values(deck, {'ae_target': 90})
        deck.storage.put('fixed_exposure')
        from cfclient.utils.camera_settings_store import store_status
        save_to_store(deck)
        status = store_status(deck)
        self.panel.set_store_status(status)
        text = self.panel._store_label.text()
        self.assertIn('Stored: %d bytes' % status.size, text)
        self.assertIn('1 other script', text)
        self.assertIn('fixed_exposure (mirror)', self.panel._store_label.toolTip())
        deck.storage.delete(CAMERA_TARGET)
        self.panel.set_store_status(store_status(deck))
        self.assertIn('Nothing stored', self.panel._store_label.text())


class TabStoreTest(unittest.TestCase):
    def setUp(self):
        self.tab = tab_module.WifiCameraTab(mock.MagicMock())
        self.tab._helper.current_folder = ''
        self.calls = []
        controller = self.tab._deck_controller
        for name in ('export_settings', 'import_settings', 'save_settings', 'reset_settings'):
            setattr(controller, name, lambda *args, name=name: self.calls.append((name,) + args))

    def tearDown(self):
        self.tab._shutdown()

    def answer(self, button_text, ticked=False):
        """Make the question box answer with a button, ticking its option"""
        def exec_(box):
            if box.checkBox() is not None:
                box.checkBox().setChecked(ticked)
            for button in box.buttons():
                if button.text().replace('&', '') == button_text:
                    box._clicked = button
            box.clickedButton = lambda: box._clicked
        return mock.patch.object(QMessageBox, 'exec', new=exec_)

    def test_export_asks_for_a_file_and_adds_the_extension(self):
        with mock.patch.object(tab_module.QFileDialog, 'getSaveFileName', return_value=('/tmp/mine', '')):
            self.tab._export_camera_settings()
        self.assertEqual(self.calls, [('export_settings', '/tmp/mine.yaml')])

    def test_export_cancelled_does_nothing(self):
        with mock.patch.object(tab_module.QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.tab._export_camera_settings()
        self.assertEqual(self.calls, [])

    def test_import_asks_to_confirm_and_can_keep_the_settings(self):
        with mock.patch.object(tab_module.QFileDialog, 'getOpenFileName', return_value=('/tmp/mine.yaml', '')), \
                self.answer('Import', ticked=True):
            self.tab._import_camera_settings()
        self.assertEqual(self.calls, [('import_settings', '/tmp/mine.yaml', True)])

    def test_import_declined_does_nothing(self):
        with mock.patch.object(tab_module.QFileDialog, 'getOpenFileName', return_value=('/tmp/mine.yaml', '')), \
                self.answer('Cancel'):
            self.tab._import_camera_settings()
        self.assertEqual(self.calls, [])

    def test_save_and_reset_ask_first(self):
        with self.answer('Cancel'):
            self.tab._save_settings_to_crazyflie()
            self.tab._reset_camera_settings()
        self.assertEqual(self.calls, [])
        with self.answer('Store'):
            self.tab._save_settings_to_crazyflie()
        with self.answer('Reset'):
            self.tab._reset_camera_settings()
        self.assertEqual(self.calls, [('save_settings',), ('reset_settings', False)])

    def test_reset_can_delete_the_scripts_of_others_too(self):
        deck = fake_deck()
        deck.storage.put('fixed_exposure')
        from cfclient.utils.camera_settings_store import store_status
        self.tab._store_status_changed(store_status(deck), '')
        with self.answer('Reset', ticked=True):
            self.tab._reset_camera_settings()
        self.assertEqual(self.calls, [('reset_settings', True)])

    def test_the_buttons_wait_until_the_action_is_done(self):
        self.tab._store_action_started()
        self.assertFalse(self.tab._camera_panel._store_buttons[0].isEnabled())
        self.tab._store_action_finished('save', True, 'Stored')
        self.assertFalse(self.tab._camera_panel._store_busy)


if __name__ == '__main__':
    unittest.main()
