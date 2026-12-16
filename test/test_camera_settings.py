"""
Tests of the gain and auto exposure settings in the settings panel, and of how they are read from the deck.
Run with: uv run python -m unittest discover test
"""

import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QAbstractSlider, QApplication, QComboBox, QPushButton  # noqa: E402

from cfclient.ui import camera_deck_controller as controller_module  # noqa: E402
from cfclient.ui.widgets.accordion import AccordionSection  # noqa: E402
from cfclient.ui.widgets.camera_settings import CameraSettingsPanel, ZoneGrid  # noqa: E402
from cfclient.ui.widgets.segmented_control import SegmentedControl  # noqa: E402
from cfclient.utils.camera_deck import AE_DEFAULTS, CameraFraming  # noqa: E402
from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, fake_deck  # noqa: E402

app = QApplication.instance() or QApplication([])


def panel_with_signals():
    panel = CameraSettingsPanel()
    sent = []
    panel.settingChanged.connect(lambda name, value: sent.append((name, value)))
    return panel, sent


def enabled(panel, name):
    """Whether the controls of a row are enabled"""
    row = panel._rows[name]
    controls = row.findChildren(QAbstractSlider) + row.findChildren(SegmentedControl) + row.findChildren(QPushButton)
    return any(control.isEnabled() for control in controls)


class GainRowsTest(unittest.TestCase):
    def test_the_analog_gain_is_sent_in_times(self):
        panel, sent = panel_with_signals()
        panel._controls['gain'].setValue(32)                                  # 32 sixteenths
        self.assertEqual(sent[-1], ('gain', 2.0))

    def test_the_digital_gain_is_sent_as_1_2_or_4(self):
        panel, sent = panel_with_signals()
        panel._controls['gain_digital'].set_current_index(2)
        self.assertEqual(sent[-1], ('gain_digital', 4))

    def test_the_gains_are_shown_as_the_deck_has_them_without_sending_anything(self):
        panel, sent = panel_with_signals()
        panel.set_values({'gain': 2.5, 'gain_digital': 2})
        self.assertEqual(panel._controls['gain'].value(), 40)
        self.assertEqual(panel._controls['gain_digital'].current_index(), 1)
        self.assertEqual(sent, [])

    def test_the_gains_can_only_be_set_with_manual_exposure(self):
        panel, _ = panel_with_signals()
        for name in ('gain', 'gain_digital'):
            self.assertFalse(enabled(panel, name), name)                       # auto exposure is on to start with
        panel._controls['auto_exposure'].set_current_index(1)
        for name in ('gain', 'gain_digital'):
            self.assertTrue(enabled(panel, name), name)


class OrientationRowsTest(unittest.TestCase):
    def test_mirror_and_flip_are_sent_as_on_or_off(self):
        panel, sent = panel_with_signals()
        panel._controls['mirror'].set_current_index(1)
        self.assertEqual(sent[-1], ('mirror', True))
        panel._controls['flip'].set_current_index(1)
        self.assertEqual(sent[-1], ('flip', True))
        panel._controls['flip'].set_current_index(0)
        self.assertEqual(sent[-1], ('flip', False))

    def test_they_are_shown_as_the_deck_has_them_without_sending_anything(self):
        panel, sent = panel_with_signals()
        panel.set_values({'mirror': True, 'flip': False})
        self.assertEqual(panel._controls['mirror'].current_index(), 1)
        self.assertEqual(panel._controls['flip'].current_index(), 0)
        self.assertEqual(sent, [])

    def test_they_can_be_changed_whatever_the_exposure_mode(self):
        panel, _ = panel_with_signals()
        for name in ('mirror', 'flip'):
            self.assertTrue(enabled(panel, name), name)


class SkipAndBinningRowsTest(unittest.TestCase):
    def framing(self, sent):
        return [value for name, value in sent if name == 'framing'][-1]

    def test_on_a_deck_with_contract_0_2_binning_and_skipping_of_rows_exclude_each_other(self):
        panel, _ = panel_with_signals()
        panel.set_binning_excludes_rows(True)
        panel._controls['binning_x'].set_current_index(1)
        self.assertFalse(enabled(panel, 'skip_x'))
        self.assertFalse(enabled(panel, 'skip_y'))
        panel._controls['binning_x'].set_current_index(0)
        panel._controls['skip_y'].set_current_index(1)
        self.assertFalse(enabled(panel, 'binning_x'))
        panel.set_binning_excludes_rows(False)
        self.assertTrue(enabled(panel, 'binning_x'))

    def test_the_factors_are_sent_with_the_crop_window_and_the_scale(self):
        panel, sent = panel_with_signals()
        panel._controls['skip_y'].set_current_index(1)
        self.assertEqual(self.framing(sent), ((0, 0, 1280, 720), 1, (1, 2), (1, 1)))
        panel._controls['skip_x'].set_current_index(1)
        self.assertEqual(self.framing(sent), ((0, 0, 1280, 720), 1, (2, 2), (1, 1)))

    def test_the_window_goes_to_what_the_factors_allow(self):
        panel, sent = panel_with_signals()
        panel._controls['skip_x'].set_current_index(2)                         # 3x: widths are multiples of 48
        crop = self.framing(sent)[0]
        self.assertEqual((crop[2] % 48, crop[2]), (0, 1248))
        panel._controls['skip_x'].set_current_index(0)
        panel._controls['binning_x'].set_current_index(1)                      # 2x: multiples of 32
        self.assertEqual(self.framing(sent)[0][2] % 32, 0)

    def test_the_scales_on_offer_follow_the_window_and_the_factors(self):
        panel, _ = panel_with_signals()
        resolution = panel._rows['framing_resolution'].findChild(QComboBox)
        self.assertEqual([resolution.itemData(i) for i in range(resolution.count())], [1, 2])
        panel._controls['skip_y'].set_current_index(1)
        for i in range(resolution.count()):
            scale = resolution.itemData(i)
            self.assertEqual(720 // (2 * scale) * 2 * scale, 720)             # all of them divide
        self.assertIn('1280 x 360', resolution.itemText(0))

    def test_binning_and_skipping_of_columns_exclude_each_other(self):
        panel, _ = panel_with_signals()
        self.assertTrue(enabled(panel, 'skip_x') and enabled(panel, 'binning_x'))
        panel._controls['binning_x'].set_current_index(1)
        self.assertFalse(enabled(panel, 'skip_x'))
        self.assertTrue(enabled(panel, 'skip_y'))
        panel._controls['binning_x'].set_current_index(0)
        panel._controls['skip_x'].set_current_index(1)
        self.assertFalse(enabled(panel, 'binning_x'))

    def test_they_are_shown_as_the_deck_has_them_without_sending_anything(self):
        panel, sent = panel_with_signals()
        panel.set_values({'framing': CameraFraming((0, 0, 1280, 704), (1, 2), (2, 1), (2, 2))})
        self.assertEqual([panel._controls[n].current_index() for n in ('skip_x', 'skip_y', 'binning_x')], [0, 1, 1])
        self.assertEqual(sent, [])
        self.assertFalse(enabled(panel, 'skip_x'))

    def test_reset_goes_back_to_the_whole_view_with_nothing_left_out(self):
        panel, sent = panel_with_signals()
        panel._controls['skip_y'].set_current_index(1)
        reset = [b for b in panel._rows['framing'].findChildren(QPushButton) if b.text() == 'Reset'][0]
        self.assertTrue(reset.isEnabled())
        reset.click()
        self.assertEqual(self.framing(sent), ((0, 0, 1280, 720), 1, (1, 1), (1, 1)))
        self.assertEqual(panel._controls['skip_y'].current_index(), 0)
        self.assertFalse(reset.isEnabled())

    def test_a_box_drawn_on_the_video_follows_the_steps(self):
        panel, sent = panel_with_signals()
        panel._controls['binning_x'].set_current_index(1)
        panel.apply_selection((10, 10, 300, 150), (640, 720))
        crop = self.framing(sent)[0]
        self.assertEqual(crop[2] % 32, 0)


class UnavailableRowsTest(unittest.TestCase):
    def test_mirror_and_flip_are_greyed_out_when_cflib_does_not_have_them_yet(self):
        panel, _ = panel_with_signals()
        values, unavailable, _ = fake_deck(FakeCameraEndpoint()).read_all()
        panel.set_unavailable(unavailable)
        panel.set_values(values)
        for name in unavailable & {'mirror', 'flip'}:
            self.assertFalse(enabled(panel, name), name)
        self.assertTrue(enabled(panel, 'skip_y'))


class AutoExposureRowsTest(unittest.TestCase):
    def test_each_slider_sends_its_setting(self):
        panel, sent = panel_with_signals()
        for name, value in (('ae_target', 120), ('ae_speed', 3), ('ae_detect_range', 20), ('ae_converge_range', 2),
                            ('ae_max_periods', 5)):
            panel._controls[name].setValue(value)
            self.assertEqual(sent[-1], (name, value))

    def test_the_values_of_the_deck_are_shown_without_sending_anything(self):
        panel, sent = panel_with_signals()
        zones = tuple(range(4)) * 4
        panel.set_values({'ae_target': 90, 'ae_speed': 12, 'ae_detect_range': 30, 'ae_converge_range': 10,
                          'ae_max_periods': 8, 'ae_zones': zones, 'ae_brightness': 77})
        names = ('ae_target', 'ae_speed', 'ae_detect_range', 'ae_converge_range', 'ae_max_periods')
        self.assertEqual([panel._controls[name].value() for name in names], [90, 12, 30, 10, 8])
        self.assertEqual(panel._zone_grid.weights(), zones)
        self.assertIn('77', panel._brightness_label.text())
        self.assertIn('90', panel._brightness_label.text())                     # and the target it steers to
        self.assertEqual(sent, [])

    def test_the_tuning_is_only_used_with_auto_exposure_but_the_brightness_is_always_read(self):
        panel, _ = panel_with_signals()
        for name in ('ae_target', 'ae_speed', 'ae_zones'):
            self.assertTrue(enabled(panel, name), name)
        panel._controls['auto_exposure'].set_current_index(1)
        for name in ('ae_target', 'ae_speed', 'ae_detect_range', 'ae_converge_range', 'ae_max_periods', 'ae_zones'):
            self.assertFalse(enabled(panel, name), name)
        panel.set_values({'ae_brightness': 50})
        self.assertIn('50', panel._brightness_label.text())

    def test_the_tuning_is_in_the_exposure_section_with_the_mode_switch(self):
        panel, _ = panel_with_signals()
        sections = {section._toggle.text(): section for section in panel._accordion.findChildren(AccordionSection)}
        self.assertNotIn('Auto Exposure Tuning', sections)
        exposure = sections['Exposure']
        for name in ('auto_exposure', 'exposure_time', 'gain', 'anti_flicker', 'ae_target', 'ae_zones',
                     'max_frame_rate'):
            self.assertTrue(exposure.isAncestorOf(panel._rows[name]), name)

    def test_reset_goes_back_to_what_the_deck_starts_with_and_tells_it(self):
        panel, sent = panel_with_signals()
        reset = [b for b in panel.findChildren(QPushButton) if b.text() == 'Reset tuning' and
                 b.toolTip().startswith('Go back to what the camera deck starts')][0]
        self.assertFalse(reset.isEnabled())                                       # nothing to go back from
        panel._controls['ae_target'].setValue(200)
        panel._zone_grid._step(0, 1)
        self.assertTrue(reset.isEnabled())
        sent.clear()
        reset.click()
        names = [name for name, _ in sent]
        self.assertIn('ae_target', names)
        self.assertIn('ae_zones', names)
        self.assertEqual(panel._controls['ae_target'].value(), AE_DEFAULTS['ae_target'])
        self.assertEqual(panel._zone_grid.weights(), AE_DEFAULTS['ae_zones'])
        self.assertFalse(reset.isEnabled())

    def test_a_deck_without_the_settings_greys_out_their_rows(self):
        panel, _ = panel_with_signals()
        panel.set_unavailable({'ae_target', 'gain'})
        self.assertTrue(panel._rows['ae_target'].property('unavailable'))
        self.assertTrue(panel._rows['gain'].property('unavailable'))
        self.assertFalse(panel._rows['ae_speed'].property('unavailable'))

    def test_a_locked_panel_locks_the_new_rows_too(self):
        panel, _ = panel_with_signals()
        panel.set_locked(True, 'because')
        for name in ('gain', 'gain_digital', 'ae_target', 'ae_zones'):
            self.assertFalse(enabled(panel, name), name)


class ZoneGridTest(unittest.TestCase):
    def test_a_click_raises_the_weight_and_a_right_click_lowers_it(self):
        grid = ZoneGrid()
        said = []
        grid.changed.connect(said.append)
        grid._step(5, 1)
        self.assertEqual(grid.weights()[5], 2)
        grid._step(5, -1)
        self.assertEqual(grid.weights()[5], 1)
        self.assertEqual(len(said), 2)

    def test_the_weights_go_round(self):
        grid = ZoneGrid()
        grid._step(0, 1)
        grid._step(0, 1)
        grid._step(0, 1)                                                         # 1 -> 2 -> 3 -> 0
        self.assertEqual(grid.weights()[0], 0)
        grid._step(0, -1)
        self.assertEqual(grid.weights()[0], 3)

    def test_the_last_zone_that_counts_cannot_be_turned_off(self):
        grid = ZoneGrid()
        grid.set_weights([0] * 15 + [1])
        said = []
        grid.changed.connect(said.append)
        grid._step(15, -1)                                                       # 1 -> 0 would leave nothing
        self.assertEqual(grid.weights()[15], 1)
        self.assertEqual(said, [])

    def test_setting_the_weights_announces_nothing(self):
        grid = ZoneGrid()
        said = []
        grid.changed.connect(said.append)
        grid.set_weights(range(16))                                              # more than 3 is cut to 3
        self.assertEqual(max(grid.weights()), 3)
        self.assertEqual(said, [])

    def test_the_buttons_show_the_weights(self):
        grid = ZoneGrid()
        grid.set_weights([0, 1, 2, 3] * 4)
        self.assertEqual([b.text() for b in grid._buttons[:4]], ['0', '1', '2', '3'])


def wait(seconds):
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


class ControllerTest(unittest.TestCase):
    def run_controller(self, actions, seconds=0.6, endpoint=None):
        controller = controller_module.CameraDeckController()
        applied = []
        controller.settingApplied.connect(lambda name, value: applied.append((name, value)))
        orig = (controller_module.FRAME_RATE_INTERVAL, controller_module.WIFI_INTERVAL)
        controller_module.FRAME_RATE_INTERVAL = controller_module.WIFI_INTERVAL = 0.05
        try:
            controller.attach(fake_deck(endpoint or FakeCameraEndpoint()))
            for action in actions:
                wait(0.2)
                action(controller)
            wait(seconds)
        finally:
            controller_module.FRAME_RATE_INTERVAL, controller_module.WIFI_INTERVAL = orig
            controller.stop()
        return applied

    def test_the_measured_brightness_is_read_now_and_then(self):
        applied = self.run_controller([])
        self.assertTrue([v for n, v in applied if n == 'ae_brightness'])
        self.assertTrue([v for n, v in applied if n == 'frame_rate'])

    def test_turning_auto_exposure_off_reads_what_it_picked(self):
        applied = self.run_controller([lambda c: c.request('auto_exposure', False)])
        names = [n for n, _ in applied]
        for name in ('exposure_time', 'gain', 'gain_digital'):
            self.assertIn(name, names)


class JpegQualityRowTest(unittest.TestCase):
    def test_it_is_the_first_row_of_image_quality(self):
        panel = CameraSettingsPanel()
        section = next(s for s in panel.findChildren(AccordionSection) if s._toggle.text() == 'Image Quality')
        first = section.content_layout.itemAt(0).widget()
        self.assertIs(first, panel._rows['jpeg_quality'])

    def test_a_drag_is_sent_once_when_it_is_let_go(self):
        panel, sent = panel_with_signals()
        slider = panel._controls['jpeg_quality']
        slider.setSliderDown(True)
        for value in (50, 60, 70):
            slider.setSliderPosition(value)
        self.assertEqual(sent, [])
        slider.setSliderDown(False)
        self.assertEqual(sent, [('jpeg_quality', 70)])

    def test_a_value_of_the_deck_is_shown_without_being_sent(self):
        panel, sent = panel_with_signals()
        panel.set_values({'jpeg_quality': 65})
        self.assertEqual(panel._controls['jpeg_quality'].value(), 65)
        self.assertEqual(sent, [])


if __name__ == '__main__':
    unittest.main()
