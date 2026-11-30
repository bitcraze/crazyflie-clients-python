"""
Tests of the Wifi of the camera deck (cfclient.utils.camera_wifi) against a fake cf.wifi that fails the way the real
one does. Run with: uv run python -m unittest discover test
"""

import unittest
from unittest.mock import MagicMock

from cfclient.utils import camera_wifi
from cfclient.utils.camera_deck import CameraDeckError

if not camera_wifi.WIFI_API_AVAILABLE:
    raise unittest.SkipTest('cflib without cf.wifi')

from cflib.crazyflie.apiservice import ApiserviceErrorCode, EndpointError  # noqa: E402
from cflib.crazyflie.wifi import AccessPoint, WifiAuth, WifiState  # noqa: E402

from cfclient.utils.camera_deck_fake import FakeCameraEndpoint, FakeWifi  # noqa: E402
from cfclient.utils.camera_wifi import CameraWifi  # noqa: E402

PASSWORD = FakeWifi.PASSWORD


def make(**arguments):
    endpoint = FakeCameraEndpoint()
    fake = FakeWifi(endpoint, scan_seconds=0.01, join_seconds=0.01, **arguments)
    return CameraWifi(fake, endpoint), fake


class ScanTest(unittest.TestCase):
    def test_the_networks_come_strongest_first_with_text_names(self):
        wifi, _ = make(access_points=[('Far', -80, 1, 0, '00:00:00:00:00:01'),
                                      ('Near', -30, 6, 3, '00:00:00:00:00:02')])
        found = wifi.scan()
        self.assertEqual([(a.ssid, a.rssi, a.channel, a.security) for a in found],
                         [('Near', -30, 6, 3), ('Far', -80, 1, 0)])
        self.assertIsInstance(found[0].security, int)
        self.assertEqual(camera_wifi.security_name(found[0].security), 'WPA2-PSK')
        self.assertEqual(camera_wifi.security_name(0xff), 'unknown')

    def test_a_name_that_is_not_text_is_still_shown(self):
        fake = MagicMock()
        fake.scan.return_value = [AccessPoint(b'\xff\xfebad', -40, 1, WifiAuth.OPEN, bytes(6))]
        found = CameraWifi(fake, None).scan()
        self.assertIn('bad', found[0].ssid)

    def test_a_failed_scan_is_an_error_for_the_user(self):
        wifi, _ = make(scan_fails=True)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.scan()
        self.assertEqual(raised.exception.kind, 'error')
        self.assertIn('scan', raised.exception.message.lower())

    def test_a_scan_that_takes_too_long_times_out(self):
        wifi = CameraWifi(FakeWifi(scan_seconds=5), None)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.scan(timeout=0.2)
        self.assertEqual(raised.exception.kind, 'timeout')

    def test_no_networks(self):
        self.assertEqual(make(access_points=[])[0].scan(), [])


class JoinTest(unittest.TestCase):
    def test_joining_gives_the_address_and_the_name(self):
        wifi, fake = make()
        status = wifi.join('QuatroGansos', PASSWORD)
        self.assertEqual((status.state, status.ssid, status.ip, status.netmask, status.gateway, status.dns),
                         ('got_ip', 'QuatroGansos', '192.168.68.126', '255.255.255.0', '192.168.68.1',
                          '83.233.79.36'))
        self.assertEqual(fake.calls, [('set_credentials', 'QuatroGansos'), ('connect',)])

    def test_an_open_network_needs_no_password(self):
        self.assertEqual(make()[0].join('Guest', '').state, 'got_ip')

    def test_the_wrong_password_is_said_in_words_without_the_password(self):
        wifi, fake = make()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', 'not-the-password')
        self.assertEqual(raised.exception.kind, 'rejected')
        self.assertIn('password', raised.exception.message)
        self.assertNotIn('not-the-password', raised.exception.message)
        self.assertEqual(wifi.status().state, 'disconnected')       # the join was stopped, not left retrying

    def test_a_network_that_is_not_there_is_not_found(self):
        with self.assertRaises(CameraDeckError) as raised:
            make()[0].join('Nowhere', PASSWORD)
        self.assertIn('not found', raised.exception.message)

    def test_a_join_that_takes_too_long_times_out(self):
        wifi = CameraWifi(FakeWifi(join_seconds=5), None)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', PASSWORD, timeout=0.2)
        self.assertEqual(raised.exception.kind, 'timeout')

    def test_a_name_or_password_the_deck_does_not_take(self):
        wifi, _ = make()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', 'short')
        self.assertEqual(raised.exception.kind, 'rejected')
        self.assertNotIn('short', raised.exception.message)

    def test_a_deck_that_is_not_ready_is_said_in_words(self):
        from cflib.crazyflie.apiservice import EndpointNotReadyError
        fake = MagicMock()
        fake.scan.side_effect = EndpointNotReadyError('deck:bcCam is not ready')
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, None).scan()
        self.assertEqual(raised.exception.kind, 'busy')
        self.assertIn('not ready', raised.exception.message)

    def test_an_error_of_the_api_service_is_translated(self):
        fake = MagicMock()
        fake.set_credentials.side_effect = EndpointError(ApiserviceErrorCode.BUSY, 'WiFi busy')
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, None).join('x', 'password1')
        self.assertEqual(raised.exception.kind, 'busy')


class StatusTest(unittest.TestCase):
    def test_leaving_the_network(self):
        wifi, _ = make()
        wifi.join('QuatroGansos', PASSWORD)
        wifi.leave()
        status = wifi.status()
        self.assertEqual((status.state, status.ip), ('disconnected', '0.0.0.0'))
        self.assertEqual(status.ssid, 'QuatroGansos')       # the deck keeps the name, not the password

    def test_the_states_are_text(self):
        for state, name in ((WifiState.CONNECTING, 'connecting'), (WifiState.CONNECTED, 'connected'),
                            (WifiState.FAILED, 'failed')):
            wifi, _ = make(join_state=state)
            self.assertEqual(wifi.status().state, name)

    def test_without_cf_wifi_there_is_no_wifi(self):
        cf = MagicMock(spec=['apiservice'])
        self.assertIsNone(CameraWifi.from_crazyflie(cf))

    def test_it_is_made_from_a_crazyflie(self):
        cf = MagicMock()
        self.assertIsNotNone(CameraWifi.from_crazyflie(cf))


if __name__ == '__main__':
    unittest.main()
