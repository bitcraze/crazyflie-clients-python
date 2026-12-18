"""
Tests of the link indicator of the Wifi camera tab: the stream counters and the signal read from a fake deck, the
controller that polls them, and what the tab shows. Run with: uv run python -m unittest discover test
"""

import importlib
import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.utils import camera_wifi  # noqa: E402

if not camera_wifi.WIFI_API_AVAILABLE:
    raise unittest.SkipTest('cflib without cf.wifi')

from cfclient.ui.camera_deck_controller import CameraDeckController  # noqa: E402
from cfclient.utils.camera_deck import CameraDeckError  # noqa: E402
from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, FakeCrazyflie, FakeWifi, fake_deck  # noqa: E402
from cfclient.utils.camera_stream import StreamStats  # noqa: E402
from cfclient.utils.camera_wifi import CameraWifi  # noqa: E402
from cfclient.utils.stream_health import COUNTER_PATHS, DeckCounters  # noqa: E402

tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
app = QApplication.instance() or QApplication([])


def run_events(seconds):
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


class DeckCountersTest(unittest.TestCase):
    def test_the_counters_are_read_through_cflib(self):
        endpoint = FakeCameraEndpoint()
        endpoint.advance_stream(300, link_stalled=10, sent=280)
        counters = fake_deck(endpoint).stream_counters()
        self.assertEqual(counters, DeckCounters(300, 280, 10, 0, 0, 0))

    def test_a_firmware_without_them_says_so(self):
        endpoint = FakeCameraEndpoint(without=['camera.' + path for path in COUNTER_PATHS])
        with self.assertRaises(CameraDeckError) as raised:
            fake_deck(endpoint).stream_counters()
        self.assertEqual(raised.exception.kind, 'unavailable')

    def test_the_counters_cannot_be_set(self):
        deck = fake_deck(FakeCameraEndpoint())
        with self.assertRaises(Exception):
            deck.camera.endpoint().set('camera.frames_sent', 0, None)


class SignalTest(unittest.TestCase):
    def wifi(self, rssi):
        fake = FakeWifi()
        fake.contracts.wifi.values['rssi'] = rssi
        return CameraWifi(fake, fake.contracts)

    def test_the_signal_of_the_network_the_deck_has_joined(self):
        self.assertEqual(self.wifi(-58).rssi(), -58)

    def test_none_when_on_no_network(self):
        self.assertIsNone(self.wifi(0).rssi())

    def test_none_when_it_cannot_be_read(self):
        fake = FakeWifi()
        del fake.contracts.wifi.values['rssi']
        self.assertIsNone(CameraWifi(fake, fake.contracts).rssi())


class ControllerTest(unittest.TestCase):
    def run_controller(self, streaming, joined=True, endpoint=None, seconds=0.4):
        endpoint = endpoint or FakeCameraEndpoint()
        fake = FakeWifi(scan_seconds=0.01, join_seconds=0.01)
        wifi = CameraWifi(fake, fake.contracts)
        if joined:
            wifi.join('QuatroGansos', FakeWifi.PASSWORD)
            fake.contracts.wifi.values['rssi'] = -61
        controller = CameraDeckController()
        said = []
        controller.linkRead.connect(lambda counters, rssi: said.append((counters, rssi)))
        controller.set_streaming(streaming)
        with mock.patch('cfclient.ui.camera_deck_controller.WIFI_INTERVAL', 0.05), \
                mock.patch('cfclient.ui.camera_deck_controller.FRAME_RATE_INTERVAL', 0.05), \
                mock.patch('cfclient.ui.camera_deck_controller.STREAMING_LINK_INTERVAL', 0.05):
            controller.attach(fake_deck(endpoint), wifi)
            run_events(seconds)
        controller.stop()
        return said, endpoint

    def test_while_streaming_the_link_is_read_more_often_than_the_rest(self):
        def reads(streaming):
            endpoint = FakeCameraEndpoint()
            with mock.patch('cfclient.ui.camera_deck_controller.STREAMING_LINK_INTERVAL', 0.05), \
                    mock.patch('cfclient.ui.camera_deck_controller.WIFI_INTERVAL', 0.2), \
                    mock.patch('cfclient.ui.camera_deck_controller.FRAME_RATE_INTERVAL', 0.2):
                fake = FakeWifi(scan_seconds=0.01, join_seconds=0.01)
                controller = CameraDeckController()
                said = []
                controller.linkRead.connect(lambda counters, rssi: said.append(counters))
                controller.set_streaming(streaming)
                controller.attach(fake_deck(endpoint), CameraWifi(fake, fake.contracts))
                run_events(0.65)
                controller.stop()
            frame_rate_reads = sum(1 for _, path, *_ in endpoint.calls if path == 'camera.frame_rate')
            return len(said), frame_rate_reads

        streaming_links, streaming_settings = reads(True)
        idle_links, idle_settings = reads(False)
        self.assertGreaterEqual(streaming_links, 2 * idle_links)
        self.assertLessEqual(streaming_settings, idle_settings + 1)   # the settings at their own pace

    def test_the_counters_are_only_read_while_streaming(self):
        said, endpoint = self.run_controller(streaming=False)
        self.assertTrue(said)
        self.assertTrue(all(counters is None for counters, _ in said))
        self.assertFalse(any(path.startswith('camera.frames') for _, path, *_ in endpoint.calls))
        said, _ = self.run_controller(streaming=True)
        self.assertIsInstance(said[-1][0], DeckCounters)

    def test_the_signal_of_a_joined_network(self):
        said, _ = self.run_controller(streaming=False)
        self.assertEqual(said[-1][1], -61)
        said, _ = self.run_controller(streaming=False, joined=False)
        self.assertIsNone(said[-1][1])

    def test_a_firmware_without_counters_is_asked_once(self):
        endpoint = FakeCameraEndpoint(without=['camera.' + path for path in COUNTER_PATHS])
        said, _ = self.run_controller(streaming=True, endpoint=endpoint)
        self.assertTrue(len(said) > 2)
        self.assertTrue(all(counters is None for counters, _ in said))


class FindTest(unittest.TestCase):
    def found(self, ready_after, timeout=1.0):
        """If the controller finds a deck that answers its contract only after ready_after seconds"""
        from cflib.crazyflie.apiservice import EndpointNotReadyError
        endpoint = FakeCameraEndpoint()
        endpoint.unreadable = EndpointNotReadyError('deck:bcCam is not ready')
        with mock.patch('cfclient.ui.camera_deck_controller.FIND_RETRY_INTERVAL', 0.05), \
                mock.patch('cfclient.ui.camera_deck_controller.FIND_TIMEOUT', timeout):
            controller = CameraDeckController()
            said = []
            controller.availabilityChanged.connect(said.append)
            controller.connect_crazyflie(FakeCrazyflie(endpoint))
            QTimer.singleShot(int(ready_after * 1000), lambda: setattr(endpoint, 'unreadable', None))
            run_events(max(ready_after, timeout) + 0.3)
            controller.stop()
        return said

    def test_a_deck_that_starts_up_is_found_once_it_answers(self):
        self.assertEqual(self.found(ready_after=0.3), [True])

    def test_a_deck_that_never_answers_is_given_up_on(self):
        self.assertEqual(self.found(ready_after=2.0, timeout=0.3)[:1], [False])


class TabTest(unittest.TestCase):
    """The real tab, with the stream and the readings faked"""

    def setUp(self):
        helper = mock.MagicMock()
        helper.cf.platform.get_protocol_version.return_value = 8
        # No camera deck and no Wifi on the Crazyflie: the tests tell the tab what the deck does themselves
        helper.cf.camera = None
        helper.cf.wifi = None
        self.tab = tab_module.WifiCameraTab(helper)
        self.stats = StreamStats(0, 0, 0.0, 0, 0, 0)
        self.tab._stream_controller.stats = lambda: self.stats
        self.time = 0.0
        patcher = mock.patch.object(tab_module.time, 'monotonic', lambda: self.time)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        if self.tab._link_popup is not None:
            self.tab._link_popup.close()
        self.tab._shutdown()

    def read(self, time, counters, rssi, frames, lost=0):
        self.time = time
        self.stats = StreamStats(frames, lost, 0.0, 0, frames * 40, lost * 3)
        self.tab._link_read(counters, rssi)

    def joined(self, channel=1, pc_on_network=True, width=None, center=None, ip='192.168.5.17'):
        status = camera_wifi.WifiStatus('got_ip', 'Bitcraze', ip, '255.255.255.0', '192.168.5.1',
                                        '192.168.5.1', 'station', '', 'SE', channel, None, width, center)
        with mock.patch.object(tab_module, '_computer_is_on_network_of', lambda ip: pc_on_network):
            self.tab._deck_wifi_changed(status)

    def own_network(self, clients):
        status = camera_wifi.WifiStatus('got_ip', 'my-deck', '192.168.4.1', '255.255.255.0', '0.0.0.0', '0.0.0.0',
                                        'access_point', '', 'SE', 6, clients)
        with mock.patch.object(tab_module, '_computer_is_on_network_of', lambda ip: True):
            self.tab._deck_wifi_changed(status)

    def popup_text(self):
        self.tab._show_link_popup()
        return self.tab._link_popup.label.text()

    def test_ready_shows_the_network_and_the_bars_of_its_signal(self):
        tab = self.tab
        self.joined()
        tab._link_read(None, -58)
        self.assertEqual(tab.connectionStatusLabel.text(), 'Bitcraze')
        self.assertFalse(tab.signalBarsLabel.isHidden())
        self.assertIn('Good (-58 dBm)', tab.signalBarsLabel.toolTip())
        self.assertTrue(tab.videoStatusBox.isHidden())          # no video, nothing to say about it
        self.assertTrue(tab.radioConflictChip.isHidden())
        self.assertIn('Connected to "Bitcraze"', self.popup_text())

    def test_a_computer_on_another_network_gets_advice_and_can_still_stream(self):
        tab = self.tab
        tab._isConnected = True
        self.joined(pc_on_network=False)
        tab._link_read(None, -58)
        self.assertEqual(tab.connectionStatusLabel.text(), 'Bitcraze')     # no warning: it may well work
        self.assertFalse(tab.signalBarsLabel.isHidden())
        self.assertTrue(tab.streamButton.isEnabled())
        self.assertIn('seems to be on another network', self.popup_text())
        self.assertIn('if the router connects the two', tab.videoPlaceholderHintLabel.text())
        self.assertIn('Press "Stream"', tab.videoPlaceholderHintLabel.text())

    def test_when_no_video_comes_the_advice_says_what_to_check(self):
        from cfclient.ui.camera_stream_controller import NO_ANSWER_MESSAGE
        tab = self.tab
        tab._isConnected = True
        self.joined(pc_on_network=False)
        with mock.patch.object(tab_module, '_computer_is_on_network_of', lambda ip: False):
            tab._stream_state_changed('error', NO_ANSWER_MESSAGE)
        hint = tab.videoPlaceholderHintLabel.text()
        self.assertIn('No video came from the camera deck.', hint)
        self.assertIn('join "Bitcraze" on this computer', hint)
        # On the deck's network, the message stays what it was
        self.joined()
        with mock.patch.object(tab_module, '_computer_is_on_network_of', lambda ip: True):
            tab._stream_state_changed('error', NO_ANSWER_MESSAGE)
        self.assertEqual(tab.videoPlaceholderHintLabel.text(), NO_ANSWER_MESSAGE)

    def test_no_arrow_and_no_details_for_a_step_not_taken(self):
        tab = self.tab
        self.assertEqual(tab.connectionStatusLabel.text(), 'Connect a Crazyflie')
        self.assertTrue(tab.detailsArrowLabel.isHidden())
        tab._show_link_popup()
        self.assertIsNone(tab._link_popup)

    def test_while_streaming_the_video_says_how_smooth_it_is(self):
        tab = self.tab
        self.joined()
        tab.set_streaming(True)
        self.assertFalse(tab.videoStatusBox.isHidden())
        tab._stream_stats_changed(27.2, 0)
        self.assertEqual(tab.videoStatusLabel.text(), 'Streaming \u00b7 27 fps')     # until there is enough to tell
        self.read(0, DeckCounters(1000, 1000, 0, 0, 0, 0), -58, 0)
        self.read(10, DeckCounters(1300, 1270, 30, 0, 0, 0), -58, 270)
        self.assertEqual(tab.videoStatusLabel.text(), 'Some stutter \u00b7 27 fps')
        html = self.popup_text()
        self.assertIn('Some stutter</b>', html)
        self.assertIn('Move closer to the router', html)
        self.assertIn('Dropped: Wifi stalled', html)

    def test_the_frame_rate_is_in_the_status_not_on_the_video(self):
        tab = self.tab
        tab.set_streaming(True)
        with mock.patch.object(tab._video, 'set_overlay') as overlay:
            tab._stream_stats_changed(29.14, 12)
        overlay.assert_not_called()
        self.assertIn('29 fps', tab.videoStatusLabel.text())

    def test_a_stalled_video_says_so_in_the_status_and_on_the_video(self):
        tab = self.tab
        tab._stream_state_changed('streaming', '')
        with mock.patch.object(tab._video, 'set_overlay') as overlay:
            tab._stream_state_changed('stalled', 'No video from the camera deck')
            self.assertEqual(tab.videoStatusLabel.text(), 'Video stalled')
            self.assertIn('No video from the camera deck', overlay.call_args.args[0])
            tab._stream_state_changed('streaming', '')
            overlay.assert_called_with('')
        self.assertNotEqual(tab.videoStatusLabel.text(), 'Video stalled')

    def test_the_status_follows_a_video_that_came_back_while_the_details_keep_the_drops(self):
        tab = self.tab
        self.joined()
        tab.set_streaming(True)
        tab._stream_stats_changed(30.0, 0)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), -58, 0)
        self.read(2, DeckCounters(60, 0, 60, 0, 0, 0), -58, 0)          # two seconds of nothing through
        self.assertEqual(tab.videoStatusLabel.text(), 'Poor \u00b7 30 fps')
        for t in range(3, 7):
            self.read(t, DeckCounters(30 * t, 30 * t - 60, 60, 0, 0, 0), -58, 30 * t - 60)
        self.assertEqual(tab.videoStatusLabel.text(), 'Smooth \u00b7 30 fps')
        html = self.popup_text()
        self.assertIn('Smooth video', html)                              # the headline says what the status says
        self.assertIn('Dropped: Wifi stalled', html)                    # and the numbers still have the drops

    def test_the_details_have_a_button_to_the_wifi_settings(self):
        tab = self.tab
        tab._isConnected = True
        self.joined()
        asked = []
        tab.wifiSettingsRequested.connect(lambda: asked.append(True))
        tab.show()
        tab._show_link_popup()
        button = tab._link_popup.settingsButton
        self.assertEqual(button.text(), 'Wifi Camera Settings')
        self.assertFalse(button.isHidden())
        button.click()
        self.assertEqual(asked, [True])
        self.assertFalse(tab._link_popup.isVisible())       # the details close, the dialog takes over
        tab.hide()

    def test_no_wifi_settings_button_without_a_crazyflie(self):
        tab = self.tab
        self.joined()                                       # a video that goes on after the Crazyflie is gone
        tab._show_link_popup()
        self.assertTrue(tab._link_popup.settingsButton.isHidden())

    def test_a_new_stream_starts_from_nothing(self):
        tab = self.tab
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), -58, 0)
        self.read(10, DeckCounters(300, 150, 0, 0, 0, 0), -58, 150)
        tab.set_streaming(False)
        self.assertTrue(tab.videoStatusBox.isHidden())
        tab.set_streaming(True)
        self.assertIsNone(tab._health.summary())

    def test_the_arrow_opens_the_details(self):
        tab = self.tab
        self.joined()
        tab._link_read(None, -58)
        arrow = tab.detailsArrowLabel
        self.assertFalse(arrow.isHidden())
        self.assertFalse(arrow.pixmap().isNull())
        self.assertEqual(arrow.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        tab.show()
        QTest.mouseClick(arrow, Qt.MouseButton.LeftButton)
        self.assertTrue(tab._link_popup is not None and tab._link_popup.isVisible())
        tab._link_popup.close()
        QTest.mouseClick(tab.connectionStatusLabel, Qt.MouseButton.LeftButton)     # and so does the rest
        self.assertTrue(tab._link_popup.isVisible())
        tab.hide()

    def test_the_own_network_says_who_joined_it_and_has_no_bars(self):
        tab = self.tab
        self.own_network(0)
        self.assertEqual(tab.connectionStatusLabel.text(), 'my-deck \u00b7 no devices')
        self.assertTrue(tab.signalBarsLabel.isHidden())
        self.assertIn('Join "my-deck" on this computer', self.popup_text())
        self.own_network(1)
        self.assertEqual(tab.connectionStatusLabel.text(), 'my-deck \u00b7 1 device')

    def failed(self, lost, reason=''):
        self.tab._deck_wifi_changed(camera_wifi.WifiStatus(
            'failed', 'Bitcraze', '0.0.0.0', '0.0.0.0', '0.0.0.0', '0.0.0.0', 'station', reason, 'SE', lost=lost))

    def test_a_lost_network_is_said_until_the_deck_is_back_on_it(self):
        tab = self.tab
        tab.connected('radio://0/30/2M/E7E7E7E7E7')
        self.joined()
        # The deck says that it is lost, and some seconds later that it does not find the network
        for lost in (True, False):
            self.failed(lost)
            self.assertEqual(tab.connectionStatusLabel.text(), 'Camera deck lost "Bitcraze", reconnecting...')
            self.assertIn('lost the network "Bitcraze"', tab.videoPlaceholderHintLabel.text())
            self.assertFalse(tab.streamButton.isEnabled())
            self.assertIn('lost the network', tab.streamButton.toolTip())
            html = self.popup_text()
            self.assertIn('closer to the router', html)
            self.assertNotIn('password', html)
            # Once the deck says why it cannot join again, the dialog tells it
            self.assertEqual('Open Wifi Camera Settings to see why' in html, not lost)
            self.assertEqual('Open Wifi Camera Settings to see why' in tab.videoPlaceholderHintLabel.text(), not lost)
        self.joined()
        self.assertEqual(tab.connectionStatusLabel.text(), 'Bitcraze')
        self.assertNotIn('lost', tab.videoPlaceholderHintLabel.text())
        self.assertTrue(tab.streamButton.isEnabled())

    def test_a_join_that_failed_is_not_a_lost_network(self):
        self.tab.connected('usb://0')
        self.failed(False)
        self.assertEqual(self.tab.connectionStatusLabel.text(), 'Camera deck could not join "Bitcraze"')
        self.assertIn('Open Wifi Camera Settings to see why', self.popup_text())

    def test_a_video_that_stops_as_the_network_is_lost_says_so(self):
        tab = self.tab
        tab.connected('radio://0/30/2M/E7E7E7E7E7')
        self.joined()
        tab._stream_state_changed('streaming', '')
        tab._stream_state_changed('stalled', 'No video from the camera deck')
        self.assertEqual(tab._video._overlay, 'No video from the camera deck')
        self.assertFalse(tab.videoStatusBox.isHidden())
        self.failed(True)
        self.assertIn('lost the network "Bitcraze"', tab._video._overlay)
        self.assertTrue(tab.videoStatusBox.isHidden())
        html = self.popup_text()
        self.assertIn('Camera deck lost "Bitcraze"', html)
        self.assertNotIn('No video has come', html)
        # The other way around: the loss is told before the video is found to have stalled
        tab._stream_state_changed('streaming', '')
        self.failed(True)
        tab._stream_state_changed('stalled', 'No video from the camera deck')
        self.assertIn('lost the network "Bitcraze"', tab._video._overlay)
        self.joined()
        self.assertFalse(tab.videoStatusBox.isHidden())
        self.assertEqual(tab._video._overlay, 'No video from the camera deck')
        tab._stream_state_changed('streaming', '')
        self.assertEqual(tab._video._overlay, '')

    def test_the_video_is_asked_for_again_when_the_deck_comes_back_with_another_address(self):
        tab = self.tab
        tab.connected('radio://0/30/2M/E7E7E7E7E7')
        self.joined()
        with mock.patch.object(tab._stream_controller, 'start') as start:
            tab._on_stream_clicked()
            start.assert_called_once_with('192.168.5.17')
            tab._stream_state_changed('streaming', '')
            tab._stream_state_changed('stalled', 'No video from the camera deck')
            self.failed(True)
            self.joined()
            start.assert_called_once()      # the stream goes on by itself
            self.failed(True)
            self.joined(ip='192.168.5.18')
            self.assertEqual(start.call_args.args, ('192.168.5.18',))

    def test_the_radio_conflict_stays_while_the_network_is_lost(self):
        tab = self.tab
        tab.connected('radio://0/80/2M/E7E7E7E7E7')
        self.joined(13)
        for lost in (True, False):
            self.failed(lost)
            self.assertFalse(tab.radioConflictChip.isHidden())
        self.joined(1)
        self.assertTrue(tab.radioConflictChip.isHidden())
        self.failed(True)
        self.assertTrue(tab.radioConflictChip.isHidden())

    def test_a_video_that_was_waited_for_in_vain_as_the_network_is_lost(self):
        tab = self.tab
        tab.connected('radio://0/30/2M/E7E7E7E7E7')
        self.joined()
        tab._stream_state_changed('waiting', '')
        self.failed(True)
        tab._stream_state_changed('error', tab_module.NO_ANSWER_MESSAGE)
        self.assertIn('lost the network "Bitcraze"', tab.videoPlaceholderHintLabel.text())
        self.assertNotIn('This computer', tab.videoPlaceholderHintLabel.text())
        self.joined()
        self.assertEqual(tab.videoPlaceholderHintLabel.text(), 'Press "Stream" to start video feed.')

    def test_a_wifi_channel_that_may_disturb_the_radio_link_has_its_own_part(self):
        tab = self.tab
        tab.connected('radio://0/80/2M/E7E7E7E7E7')
        self.joined(13)
        tab._link_read(None, -44)
        self.assertFalse(tab.radioConflictChip.isHidden())
        self.assertIn('Use radio channel 0\u201355', tab.radioConflictChip.toolTip())
        html = self.popup_text()
        self.assertIn('Wifi channel 13 may disturb the radio link on radio channel 80', html)
        self.assertLess(html.index('Radio conflict'), html.index('Connected to'))
        self.joined(1)
        self.assertTrue(tab.radioConflictChip.isHidden())

    def test_a_wide_wifi_channel_is_warned_about_for_the_whole_of_it(self):
        tab = self.tab
        tab.connected('radio://0/60/2M/E7E7E7E7E7')
        self.joined(6, width=20, center=2437)
        self.assertTrue(tab.radioConflictChip.isHidden())
        self.joined(6, width=40, center=2447)
        self.assertFalse(tab.radioConflictChip.isHidden())
        html = self.popup_text()
        self.assertIn('Wifi channel 6 (40 MHz wide) may disturb the radio link on radio channel 60', html)
        self.assertIn('<b>6 (40 MHz wide)</b>', html)

    def test_no_overlap_warning_over_usb_before_the_radio_is_read(self):
        self.tab.connected('usb://0')
        self.joined(13)
        self.tab._link_read(None, -44)
        self.assertTrue(self.tab.radioConflictChip.isHidden())

    def test_a_video_that_stops_says_why_when_that_is_known(self):
        tab = self.tab
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), -80, 0)
        self.read(10, DeckCounters(300, 100, 200, 0, 0, 0), -80, 100)
        self.assertIn('The Wifi of the deck stalls', tab._stalled_text('No video from the camera deck'))


if __name__ == '__main__':
    unittest.main()
