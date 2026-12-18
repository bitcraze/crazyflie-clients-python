"""
Tests that the status of the camera tab shows what the Wifi of the camera deck is doing.
Run with: uv run python -m unittest discover test
"""

import os
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QApplication,  # noqa: E402
                             QComboBox, QToolButton)

from cfclient.ui.widgets.info_label import InfoLabel  # noqa: E402

from cfclient.utils import camera_wifi  # noqa: E402

if not camera_wifi.WIFI_API_AVAILABLE:
    raise unittest.SkipTest('cflib without cf.wifi')

from cfclient.ui.camera_deck_controller import CameraDeckController  # noqa: E402
import importlib  # noqa: E402

tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, FakeWifi, fake_deck  # noqa: E402
from cfclient.utils.camera_wifi import CameraWifi, WifiStatus  # noqa: E402
from cfclient.ui.widgets.link_health import details_html  # noqa: E402
from cfclient.utils.wifi_mode import WifiMode  # noqa: E402


def collect(wifi_state_changes, wifi=None, wait=0.3):
    """Run a controller on a fake deck and return what it said about the Wifi, after the changes were made"""
    QApplication.instance() or QApplication([])
    endpoint = FakeCameraEndpoint()
    if wifi is None:
        fake = FakeWifi(scan_seconds=0.01, join_seconds=0.01)
        wifi = CameraWifi(fake, fake.contracts)
    controller = CameraDeckController()
    said = []
    controller.wifiStatusChanged.connect(said.append)
    with mock.patch('cfclient.ui.camera_deck_controller.WIFI_INTERVAL', 0.05), \
            mock.patch('cfclient.ui.camera_deck_controller.FRAME_RATE_INTERVAL', 0.05):
        controller.attach(fake_deck(endpoint), wifi)
        for change in wifi_state_changes:
            loop = QEventLoop()
            QTimer.singleShot(300, loop.quit)
            loop.exec()
            change(wifi)
        loop = QEventLoop()
        QTimer.singleShot(int(wait * 1000), loop.quit)
        loop.exec()
    controller.stop()
    return said


class ControllerTest(unittest.TestCase):
    def test_the_state_is_told_when_the_deck_is_found_and_when_it_changes_only(self):
        said = collect([lambda wifi: wifi.join('QuatroGansos', FakeWifi.PASSWORD), lambda wifi: wifi.leave()])
        said = [s for s in said if s.state != 'connecting']       # a quick join can be seen while it goes on
        self.assertEqual([s.state for s in said], ['disconnected', 'got_ip', 'disconnected'])
        self.assertEqual(said[1].ssid, 'QuatroGansos')
        self.assertEqual(said[1].ip, '192.168.68.126')


class JoiningTest(unittest.TestCase):
    def test_the_status_stays_joining_for_the_whole_join(self):
        # A deck that reports 'disconnected' in the middle of the attempt, as the real one does
        fake = FakeWifi(scan_seconds=0.01, join_seconds=1.0, join_state=camera_wifi.WifiState.CONNECTED)
        wifi = CameraWifi(fake, fake.contracts)
        said = collect([lambda w: threading.Thread(target=w.join, args=('QuatroGansos', FakeWifi.PASSWORD)).start()],
                       wifi=wifi, wait=1.5)
        states = [s.state for s in said]
        self.assertIn('connecting', states)
        self.assertEqual(states[-1], 'got_ip')
        self.assertNotIn('disconnected', states[states.index('connecting'):])
        self.assertIsNone(CameraWifi.joining)


def tab(status=None, deck_connected=False, mode=WifiMode.JOIN, network=None, pc_on_network=True,
        crazyflie=True, own_network=None, clients=None, deck_available=False):
    return SimpleNamespace(_isConnected=crazyflie, _wifi_mode=mode, _deck_wifi=status, _deck_available=deck_available,
                           _deck_connected=deck_connected, _network=network, _own_network=own_network,
                           _pc_on_network=pc_on_network, _deck_channel_and_clients=lambda: (6, clients))


def text(**kwargs):
    """The connection part of the status, as (kind, text)"""
    return tuple(tab_module.WifiCameraTab._camera_status(tab(**kwargs)))[:2]


def status(state, ssid='QuatroGansos', ip='0.0.0.0'):
    return WifiStatus(state, ssid, ip, '0.0.0.0', '0.0.0.0', '0.0.0.0')


class StatusTextTest(unittest.TestCase):
    def test_without_a_deck(self):
        self.assertEqual(text(), ('info', 'No camera deck found'))

    def test_a_deck_whose_wifi_is_not_read_yet(self):
        self.assertEqual(text(deck_available=True), ('info', 'Reading the Wifi of the camera deck...'))

    def test_without_a_crazyflie(self):
        self.assertEqual(text(crazyflie=False), ('info', 'Connect a Crazyflie'))

    def test_a_deck_that_is_on_no_network(self):
        self.assertEqual(text(status=status('disconnected', ssid='')), ('info', 'Camera deck is not on Wifi'))

    def test_a_deck_that_is_joining(self):
        self.assertEqual(text(status=status('connecting')), ('info', 'Camera deck is joining "QuatroGansos"...'))

    def test_a_deck_that_could_not_join_is_something_to_do(self):
        self.assertEqual(text(status=status('failed')), ('warn', 'Camera deck could not join "QuatroGansos"'))

    def test_a_deck_that_lost_its_network_joins_it_again(self):
        self.assertEqual(text(status=status('failed')._replace(fail='LOST')),
                         ('warn', 'Camera deck lost "QuatroGansos", joining again...'))

    def test_what_to_check_is_why_the_deck_is_off_its_network(self):
        reason = 'The camera deck lost the network and does not find it again. Is the network switched on?'
        connection = tab_module.WifiCameraTab._camera_status(tab(status=status('failed')._replace(fail='LOST',
                                                                                                  reason=reason)))
        html = details_html(connection, False)
        self.assertIn('switched on', html)
        self.assertNotIn('password', html)

    def test_a_deck_on_a_network_is_the_network(self):
        self.assertEqual(text(status=status('got_ip', ip='192.168.68.126'), deck_connected=True,
                              network='QuatroGansos'), ('ok', 'QuatroGansos'))

    def test_a_computer_that_seems_to_be_on_another_network_is_not_held_back(self):
        # Bitcraze_dev and Bitcraze can be two networks that the router connects: only trying the video tells
        said = text(status=status('got_ip', ip='192.168.6.17'), deck_connected=True, network='Bitcraze_dev',
                    pc_on_network=False)
        self.assertEqual(said, ('ok', 'Bitcraze_dev'))

    def test_the_own_network_of_the_deck_says_who_joined_it(self):
        own = dict(status=status('got_ip', ssid='cf-cam', ip='192.168.4.1'), deck_connected=True,
                   mode=WifiMode.CREATE, own_network='cf-cam')
        self.assertEqual(text(clients=1, **own), ('ok', 'cf-cam \u00b7 1 device'))
        self.assertEqual(text(clients=None, **own), ('ok', 'cf-cam'))
        self.assertEqual(text(clients=0, pc_on_network=False, **own), ('ok', 'cf-cam \u00b7 no devices'))


class DeckAddressTest(unittest.TestCase):
    def address(self, status):
        return tab_module.WifiCameraTab._deck_address(SimpleNamespace(_deck_wifi=status))

    def test_the_address_the_deck_has_is_used(self):
        self.assertEqual(self.address(status('got_ip', ip='192.168.6.17')), '192.168.6.17')

    def test_without_an_address_there_is_none_and_no_other_deck_is_looked_for(self):
        self.assertIsNone(self.address(None))
        self.assertIsNone(self.address(status('connecting')))
        self.assertIsNone(self.address(status('disconnected', ip='192.168.6.17')))


class StreamButtonTest(unittest.TestCase):
    def button(self, deck_connected, pc_on_network, streaming=False, state='stopped', crazyflie=True):
        button = mock.Mock()
        fake = SimpleNamespace(streamButton=button, _deck_connected=deck_connected, _pc_on_network=pc_on_network,
                               _isConnected=crazyflie, _streaming=streaming,
                               _stream_controller=mock.Mock(**{'state.return_value': state}))
        tab_module.WifiCameraTab._update_stream_button(fake)
        tip = button.setToolTip.call_args.args[0] if button.setToolTip.called else ''
        return button.setEnabled.call_args.args[0], tip

    def test_disabled_without_a_network_for_the_deck(self):
        enabled, reason = self.button(False, False)
        self.assertFalse(enabled)
        self.assertIn('not on a Wifi network', reason)

    def test_enabled_when_the_computer_seems_to_be_on_another_network(self):
        enabled, reason = self.button(True, False)
        self.assertTrue(enabled)
        self.assertEqual(reason, 'Start the video')

    def test_enabled_when_both_are_on_the_network(self):
        self.assertTrue(self.button(True, True)[0])

    def test_enabled_to_stop_the_video_whatever_the_status_says(self):
        self.assertTrue(self.button(False, False, streaming=True, state='streaming')[0])

    def test_enabled_to_cancel_while_the_video_is_on_its_way(self):
        # Even when the status says otherwise: the video can be waited for in vain, and then it has to be stoppable
        self.assertTrue(self.button(True, True, state='waiting')[0])
        self.assertTrue(self.button(False, False, state='waiting')[0])


class ComputerOnNetworkTest(unittest.TestCase):
    def test_a_garbage_address_is_not_a_network(self):
        QApplication.instance() or QApplication([])
        self.assertFalse(tab_module._computer_is_on_network_of('not an address'))
        self.assertFalse(tab_module._computer_is_on_network_of('0.0.0.0'))


if __name__ == '__main__':
    unittest.main()


class NotConnectedTest(unittest.TestCase):
    """The real tab, built without a Crazyflie, and what it shows to say that one has to be connected first"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tab = tab_module.WifiCameraTab(mock.MagicMock())

    def tearDown(self):
        self.tab._shutdown()

    def test_the_video_area_says_to_connect_first(self):
        t = self.tab
        self.assertEqual(t.videoPlaceholderTitleLabel.text(), tab_module.NOT_CONNECTED_TITLE)
        self.assertEqual(t.videoPlaceholderHintLabel.text(), tab_module.NOT_CONNECTED_HINT)
        self.assertTrue(t.wifiSettingsButton.isHidden())             # the Wifi is set up over the Crazyflie
        self.assertTrue(t.wifiDeckLabel.isHidden())

    def test_the_video_is_replaced_by_the_placeholder_when_the_crazyflie_is_lost(self):
        t = self.tab
        t._isConnected = True
        t._stream_state_changed('streaming', '')
        self.assertTrue(t._streaming)
        t._connection_lost('radio://0/80/2M', 'Too many packets lost')
        t.disconnected('radio://0/80/2M')
        QApplication.processEvents()
        self.assertFalse(t._streaming)
        self.assertTrue(t._video.isHidden())
        self.assertEqual(t.videoPlaceholderTitleLabel.text(), tab_module.NOT_CONNECTED_TITLE)

    def test_a_supervisor_message_does_not_move_the_video(self):
        t = self.tab
        t.show()
        QApplication.processEvents()
        without = t.commanderBox.sizeHint().height()
        t._supervisor_info_bitfield = 0x0010       # flying
        t._update_supervisor_state_label(True)
        QApplication.processEvents()
        self.assertFalse(t.supervisorFrame.isHidden())
        self.assertEqual(t.commanderBox.sizeHint().height(), without)

    def test_a_deck_that_lost_its_network_says_so_in_the_video_area_also_when_the_video_fails_after(self):
        t = self.tab
        t._isConnected = True
        t._stream_state_changed('streaming', '')
        reason = 'The camera deck lost the network and does not find it again. Is the network switched on?'
        t._deck_wifi_changed(WifiStatus('failed', 'Hotspot', '0.0.0.0', '0.0.0.0', '0.0.0.0', '0.0.0.0',
                                        reason=reason, fail='LOST'))
        t._stream_state_changed('error', 'Could not reach the camera deck: [Errno 101] Network is unreachable')
        QApplication.processEvents()
        hint = t.videoPlaceholderHintLabel.text()
        self.assertIn('switched on', hint)
        self.assertNotIn('another network', hint)
        self.assertNotIn('Errno', hint)

    def test_the_video_goes_on_when_the_client_disconnects_on_purpose(self):
        t = self.tab
        t._isConnected = True
        t._stream_state_changed('streaming', '')
        t.disconnected('radio://0/80/2M')
        QApplication.processEvents()
        self.assertTrue(t._streaming)
        self.assertFalse(t._video.isHidden())

    def test_the_settings_are_at_the_right_edge_and_the_video_is_as_large_as_the_window_allows(self):
        t = self.tab
        t.resize(1500, 700)
        t.show()
        QApplication.processEvents()
        margins = t.layout().contentsMargins()
        self.assertEqual(t.cameraSettingsBox.geometry().right() + 1, t.width() - margins.right())
        # A wide window is limited by its height, a high one by its width
        wide = t.videoFrame.width()
        self.assertAlmostEqual(wide / t.videoFrame.height(), tab_module.VIDEO_ASPECT, delta=0.05)
        t.resize(1000, 1000)
        QApplication.processEvents()
        self.assertEqual(t.cameraSettingsBox.geometry().right() + 1, t.width() - margins.right())
        self.assertLess(t.videoFrame.width(), wide)
        t.hide()

    def test_the_video_is_resized_when_the_controls_below_it_change_size(self):
        t = self.tab
        t.resize(1500, 700)
        t.show()
        QApplication.processEvents()
        before = t.videoFrame.height()
        t.commanderBox.setMinimumHeight(t.commanderBox.height() + 80)
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertLess(t.videoFrame.height(), before)
        t.hide()

    def test_the_settings_can_be_looked_at_but_not_changed(self):
        t = self.tab
        panel = t._camera_panel
        self.assertTrue(t.cameraSettingsBox.isEnabled())            # the sections open and the info icons work
        self.assertEqual(t.cameraSettingsBox.toolTip(), tab_module.SETTINGS_NOT_CONNECTED_TIP)
        for name in ('framing', 'framing_resolution', 'auto_exposure', 'color_mode', 'sharpness'):
            row = panel._rows[name]
            if row.property('unavailable'):
                continue
            controls = [c for c in row.findChildren(QAbstractButton) + row.findChildren(QAbstractSlider)
                        + row.findChildren(QAbstractSpinBox) + row.findChildren(QComboBox)
                        if not isinstance(c, InfoLabel)]
            self.assertTrue(controls, name)
            self.assertFalse(any(c.isEnabled() for c in controls), name)
            self.assertEqual(row.toolTip(), tab_module.SETTINGS_NOT_CONNECTED_TIP, name)

    def test_the_sections_open_while_the_settings_are_locked(self):
        accordion = self.tab._camera_panel._accordion
        toggles = [w for w in accordion.findChildren(QToolButton) if w.isCheckable()]
        self.assertTrue(toggles)
        for toggle in toggles:
            self.assertTrue(toggle.isEnabled())
        toggles[0].setChecked(True)
        self.assertTrue(toggles[0].isChecked())

    def test_the_flight_box_is_off_with_a_reason(self):
        t = self.tab
        t._update_flight_commander(False)
        self.assertEqual(t.commanderBox.toolTip(), tab_module.FLIGHT_NOT_CONNECTED_TIP)
        self.assertFalse(t.commanderTakeOffButton.isEnabled())

    def test_the_strip_says_that_there_is_no_crazyflie(self):
        self.assertEqual(self.tab.connectionStatusLabel.text(), 'Connect a Crazyflie')

    def test_the_message_is_centered_and_the_checklist_is_not(self):
        t = self.tab
        self.assertEqual(t.videoPlaceholderTitleLabel.alignment() & Qt.AlignmentFlag.AlignHCenter,
                         Qt.AlignmentFlag.AlignHCenter)
        t._isConnected = True
        t._update_camera_status()
        self.assertEqual(t.videoPlaceholderTitleLabel.alignment() & Qt.AlignmentFlag.AlignHCenter,
                         Qt.AlignmentFlag(0))

    def test_the_stream_button_says_why_it_is_off(self):
        t = self.tab
        self.assertFalse(t.streamButton.isEnabled())
        self.assertEqual(t.streamButton.toolTip(), tab_module.STREAM_NOT_CONNECTED_TIP)

    def test_with_a_crazyflie_the_checklist_is_back(self):
        t = self.tab
        t._isConnected = True
        t._update_camera_status()
        self.assertFalse(t.wifiDeckLabel.isHidden())
        self.assertEqual(t.videoPlaceholderTitleLabel.text(), 'Camera Not Ready:')
        self.assertEqual(t.videoPlaceholderHintLabel.text(), tab_module.WIFI_SETUP_HINT)

    def test_the_settings_come_on_when_a_deck_answers_and_go_off_with_the_crazyflie(self):
        t = self.tab
        t._isConnected = True
        t._camera_deck_availability_changed(True)
        self.assertTrue(t._camera_panel._rows['auto_exposure'].isEnabled())
        self.assertEqual(t.cameraSettingsBox.toolTip(), '')
        t._camera_deck_availability_changed(False)
        self.assertEqual(t.cameraSettingsBox.toolTip(), tab_module.SETTINGS_NO_DECK_TIP)
        t._isConnected = False
        t._camera_deck_availability_changed(False)
        self.assertEqual(t.cameraSettingsBox.toolTip(), tab_module.SETTINGS_NOT_CONNECTED_TIP)

    def test_the_setup_hint_has_a_button_to_the_wifi_dialog(self):
        t = self.tab
        t._isConnected = True
        t._update_camera_status()
        asked = []
        t.wifiSettingsRequested.connect(lambda: asked.append(True))
        self.assertFalse(t.wifiSettingsButton.isHidden())
        self.assertEqual(t.wifiSettingsButton.text(), 'Wifi Camera Settings')
        t.wifiSettingsButton.click()
        self.assertEqual(asked, [True])

    def test_the_button_is_dark_to_suit_the_video_area(self):
        style = self.tab.wifiSettingsButton.styleSheet()
        self.assertEqual(style, tab_module.STYLE_DARK_BUTTON)
        self.assertIn('#d0d0d0', style)

    def test_the_button_is_there_whatever_the_message(self):
        t = self.tab
        t._isConnected = True
        t._stream_state_changed('error', 'Could not reach the camera deck: Network is unreachable')
        self.assertFalse(t.wifiSettingsButton.isHidden())
        t._deck_connected = t._pc_on_network = True
        t._update_camera_status()
        self.assertFalse(t.wifiSettingsButton.isHidden())

    def test_the_button_goes_when_the_crazyflie_does(self):
        t = self.tab
        t._isConnected = True
        t._update_camera_status()
        self.assertFalse(t.wifiSettingsButton.isHidden())
        t._isConnected = False
        t._update_camera_status()
        self.assertTrue(t.wifiSettingsButton.isHidden())

    def test_the_button_goes_with_the_placeholder_while_streaming(self):
        t = self.tab
        t._isConnected = True
        t._update_camera_status()
        t.resize(1200, 900)
        t.show()
        QApplication.processEvents()
        self.assertTrue(t.wifiSettingsButton.isVisible())
        t.set_streaming(True)
        QApplication.processEvents()
        self.assertFalse(t.wifiSettingsButton.isVisible())
        t.set_streaming(False)
        QApplication.processEvents()
        self.assertTrue(t.wifiSettingsButton.isVisible())
        t.hide()

    def test_a_video_that_runs_can_be_stopped_without_a_crazyflie(self):
        t = self.tab
        t._streaming = True
        t._update_stream_button()
        self.assertTrue(t.streamButton.isEnabled())


def _dark_palette():
    from PyQt6.QtGui import QColor, QPalette
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor('#2b2b2b'))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor('#f0f0f0'))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor('#707070'))
    return palette


def _icon_lightness(button):
    """The lightness of the most opaque pixel of the icon of a button"""
    image = button.icon().pixmap(16, 16).toImage()
    best = max(((image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height()))),
               key=lambda c: c.alpha())
    return best.lightness()


class ThemeIconsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tab = tab_module.WifiCameraTab(mock.MagicMock())
        for button in (self.tab.commanderUpButton, self.tab.commanderYawLeftButton, self.tab.recordButton):
            button.setEnabled(True)

    def tearDown(self):
        self.tab._shutdown()

    def buttons(self):
        t = self.tab
        return (t.commanderUpButton, t.commanderDownButton, t.commanderYawLeftButton, t.commanderYawRightButton,
                t.recordButton)

    def test_on_a_dark_theme_the_icons_are_light(self):
        self.tab.setPalette(_dark_palette())
        for button in self.buttons():
            self.assertGreater(_icon_lightness(button), 200, button.objectName())

    def test_on_a_light_theme_they_are_dark_as_before(self):
        from PyQt6.QtGui import QColor, QPalette
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor('#efefef'))
        self.tab.setPalette(palette)
        for button in self.buttons():
            self.assertLess(_icon_lightness(button), 60, button.objectName())

    def test_the_icons_follow_a_change_of_theme_while_the_client_runs(self):
        from PyQt6.QtGui import QColor, QPalette
        self.tab.setPalette(_dark_palette())
        self.assertGreater(_icon_lightness(self.tab.commanderUpButton), 200)
        light = QPalette()
        light.setColor(QPalette.ColorRole.Window, QColor('#efefef'))
        self.tab.setPalette(light)
        self.assertLess(_icon_lightness(self.tab.commanderUpButton), 100)

    def test_the_colors_of_a_light_theme_are_the_chosen_ones(self):
        from PyQt6.QtGui import QColor, QPalette
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor('#ffffff'))
        widget = mock.Mock(**{'palette.return_value': palette})
        self.assertEqual(tab_module.theme_icon_colors(widget),
                         (tab_module.COLOR_ICON_ENABLED, tab_module.COLOR_ICON_DISABLED))
