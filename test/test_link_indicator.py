"""
Tests of the link indicator of the Wifi camera tab: the stream counters and the signal read from a fake deck, the
controller that polls them, and what the tab shows. Run with: uv run python -m unittest discover test
"""

import importlib
import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.utils import camera_wifi  # noqa: E402

if not camera_wifi.WIFI_API_AVAILABLE:
    raise unittest.SkipTest('cflib without cf.wifi')

from cfclient.ui.camera_deck_controller import CameraDeckController  # noqa: E402
from cfclient.utils.camera_deck import CameraDeckError  # noqa: E402
from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, FakeWifi, fake_deck  # noqa: E402
from cfclient.utils.camera_stream import StreamStats  # noqa: E402
from cfclient.utils.camera_wifi import CameraWifi  # noqa: E402
from cfclient.utils.stream_health import COUNTER_PATHS, DeckCounters  # noqa: E402
from cfclient.utils.wifi_mode import WifiMode  # noqa: E402

tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
app = QApplication.instance() or QApplication([])


def run_events(seconds):
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


class DeckCountersTest(unittest.TestCase):
    def test_the_counters_are_read_through_the_camera_contract(self):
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
                mock.patch('cfclient.ui.camera_deck_controller.FRAME_RATE_INTERVAL', 0.05):
            controller.attach(fake_deck(endpoint), wifi)
            run_events(seconds)
        controller.stop()
        return said, endpoint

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


class TabTest(unittest.TestCase):
    """The real tab, with the stream and the readings faked"""

    def setUp(self):
        helper = mock.MagicMock()
        helper.cf.platform.get_protocol_version.return_value = 8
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

    def test_the_signal_alone_while_not_streaming(self):
        self.tab._link_read(None, -58)
        self.assertEqual(self.tab.signalStrengthLabel.text(), '-58 dBm')

    def test_the_dropped_frames_while_streaming(self):
        tab = self.tab
        tab.set_streaming(True)
        self.read(0, DeckCounters(1000, 1000, 0, 0, 0, 0), -58, 0)
        self.read(10, DeckCounters(1300, 1270, 30, 0, 0, 0), -58, 270)
        self.assertEqual(tab.signalStrengthLabel.text(), '-58 dBm · 10% dropped')
        tab._show_link_popup()
        html = tab._link_popup.label.text()
        self.assertIn('Dropped: Wifi stalled', html)
        self.assertIn('Move closer to the router', html)

    def test_a_new_stream_starts_from_nothing(self):
        tab = self.tab
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), -58, 0)
        self.read(10, DeckCounters(300, 150, 0, 0, 0, 0), -58, 150)
        tab.set_streaming(False)
        self.assertEqual(tab.signalStrengthLabel.text(), '-58 dBm')
        tab.set_streaming(True)
        self.assertIsNone(tab._health.summary())

    def test_the_own_network_has_no_signal_and_shows_only_while_streaming(self):
        tab = self.tab
        tab.set_wifi_mode(WifiMode.CREATE)
        tab._link_read(None, None)
        self.assertTrue(tab.signalStrengthLabel.isHidden())
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), None, 0)
        self.read(10, DeckCounters(300, 300, 0, 0, 0, 0), None, 300)
        self.assertFalse(tab.signalStrengthLabel.isHidden())
        self.assertEqual(tab.signalStrengthLabel.text(), '0% dropped')

    def own_network(self, clients):
        status = camera_wifi.WifiStatus('got_ip', 'my-deck', '192.168.4.1', '255.255.255.0', '0.0.0.0', '0.0.0.0',
                                        'access_point', '', 'SE', 6, clients)
        self.tab._deck_wifi_changed(status)

    def test_the_own_network_says_who_joined_it(self):
        tab = self.tab
        self.own_network(0)
        self.assertFalse(tab.signalStrengthLabel.isHidden())
        self.assertEqual(tab.signalStrengthLabel.text(), 'No device joined')
        tab._show_link_popup()
        self.assertIn('Network of the camera deck, channel 6: no device joined', tab._link_popup.label.text())
        self.assertIn('Join this computer', tab._link_popup.label.text())
        self.own_network(1)
        self.assertEqual(tab.signalStrengthLabel.text(), '1 device joined')
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), None, 0)
        self.read(10, DeckCounters(300, 300, 0, 0, 0, 0), None, 300)
        self.assertEqual(tab.signalStrengthLabel.text(), '1 device joined \u00b7 0% dropped')

    def test_the_breakdown_of_a_joined_network_has_its_channel(self):
        status = camera_wifi.WifiStatus('got_ip', 'Bitcraze', '192.168.5.17', '255.255.255.0', '192.168.5.1',
                                        '192.168.5.1', 'station', '', 'SE', 11, None)
        self.tab._deck_wifi_changed(status)
        self.tab._link_read(None, -44)
        self.tab._show_link_popup()
        self.assertIn('Signal: -44 dBm (good), channel 11', self.tab._link_popup.label.text())

    def joined(self, channel):
        status = camera_wifi.WifiStatus('got_ip', 'Bitcraze', '192.168.5.17', '255.255.255.0', '192.168.5.1',
                                        '192.168.5.1', 'station', '', 'SE', channel, None)
        self.tab._deck_wifi_changed(status)

    def test_a_wifi_channel_that_may_disturb_the_radio_link_wins(self):
        tab = self.tab
        tab.connected('radio://0/80/2M/E7E7E7E7E7')
        self.joined(13)
        tab._link_read(None, -44)
        self.assertEqual(tab.signalStrengthLabel.text(), '-44 dBm \u00b7 Radio overlap')
        self.assertIn('Use radio channel 0\u201355', tab.signalStrengthLabel.toolTip())
        tab._show_link_popup()
        self.assertIn('Wifi channel 13 may disturb the radio link on radio channel 80', tab._link_popup.label.text())
        self.joined(1)
        self.assertEqual(tab.signalStrengthLabel.text(), '-44 dBm')

    def test_no_overlap_warning_over_usb(self):
        self.tab.connected('usb://0')
        self.joined(13)
        self.tab._link_read(None, -44)
        self.assertEqual(self.tab.signalStrengthLabel.text(), '-44 dBm')

    def test_the_overlay_has_the_frame_rate_only(self):
        with mock.patch.object(self.tab._video, 'set_overlay') as overlay:
            self.tab._stream_stats_changed(29.14, 12)
        overlay.assert_called_with('29.1 fps')

    def test_a_video_that_stops_says_why_when_that_is_known(self):
        tab = self.tab
        tab.set_streaming(True)
        self.read(0, DeckCounters(0, 0, 0, 0, 0, 0), -80, 0)
        self.read(10, DeckCounters(300, 100, 200, 0, 0, 0), -80, 100)
        self.assertIn('Wifi of the camera deck stalled', tab._stalled_text('No video from the camera deck'))


if __name__ == '__main__':
    unittest.main()
