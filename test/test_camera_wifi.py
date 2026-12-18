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
from cflib.crazyflie.wifi import AccessPoint, WifiAuth, WifiFailReason, WifiState  # noqa: E402

from cfclient.utils.camera_deck_fake import FakeWifi  # noqa: E402
from cfclient.utils.camera_wifi import (AP_ADDRESS, CameraWifi, StaticAddress, access_point, station,  # noqa: E402
                                        steps_of)

PASSWORD = FakeWifi.PASSWORD


def idle_mock():
    """A cf.wifi of MagicMock whose deck is on no network, which a scan needs"""
    fake = MagicMock()
    fake.state.return_value = WifiState.DISCONNECTED
    return fake


def make(**arguments):
    CameraWifi.forget_network_history()      # what an earlier test left
    fake = FakeWifi(scan_seconds=0.01, join_seconds=0.01, **arguments)
    return CameraWifi(fake, fake.contracts), fake


class ScanTest(unittest.TestCase):
    def test_a_deck_on_a_network_or_joining_one_is_not_scanned(self):
        for state in (WifiState.CONNECTING, WifiState.CONNECTED, WifiState.FAILED):
            fake = idle_mock()
            fake.state.return_value = state
            with self.assertRaises(CameraDeckError) as raised:
                CameraWifi(fake, MagicMock()).scan('SE')
            self.assertEqual(raised.exception.kind, 'busy')
            fake.scan.assert_not_called()
            fake.set_country.assert_not_called()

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
        fake = idle_mock()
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
        self.assertEqual(fake.calls[-1], ('connect',))
        self.assertEqual(fake.contracts.wifi.values['ssid'], b'QuatroGansos')
        self.assertEqual(fake.contracts.network.values['ipv4.mode'], 1)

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

    def test_a_secured_network_without_a_password_is_not_found_and_the_password_is_mentioned(self):
        # The deck only looks for a network that takes what it has, so it reports not found, not a wrong password
        with self.assertRaises(CameraDeckError) as raised:
            make()[0].join('QuatroGansos', '')
        self.assertIn('not found', raised.exception.message)
        self.assertIn('password', raised.exception.message)

    def test_a_lost_network_is_said_and_the_deck_joins_it_again(self):
        wifi, fake = make()
        wifi.join('QuatroGansos', PASSWORD)
        fake.lose_network()
        status = wifi.status()
        self.assertEqual((status.state, status.fail, status.channel), ('failed', 'LOST', None))
        self.assertIn('lost the network', status.reason)

    def test_a_lost_network_that_is_not_found_again_asks_to_check_the_network_not_the_password(self):
        # The deck replaces LOST with the reason of the join after it, as for a network that was switched off
        wifi, fake = make()
        wifi.join('QuatroGansos', PASSWORD)
        wifi.status()
        fake.lose_network()
        fake.contracts.wifi.values['fail_reason'] = int(WifiFailReason.AP_NOT_FOUND)
        status = wifi.status()
        self.assertEqual((status.state, status.fail), ('failed', 'LOST'))
        self.assertIn('switched on', status.reason)
        self.assertNotIn('password', status.reason)
        # Still so while the deck keeps looking
        self.assertEqual(wifi.status().reason, status.reason)

    def test_a_loss_is_forgotten_when_the_deck_is_back_or_joins_anew(self):
        wifi, fake = make()
        wifi.join('QuatroGansos', PASSWORD)
        fake.lose_network()
        wifi.status()
        wifi.join('QuatroGansos', PASSWORD)
        self.assertEqual(wifi.status().fail, '')
        wifi.leave()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('Nowhere', PASSWORD)
        self.assertIn('name and the password', raised.exception.message)

    def test_a_join_that_takes_too_long_times_out(self):
        fake = FakeWifi(join_seconds=5)
        wifi = CameraWifi(fake, fake.contracts)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', PASSWORD, timeout=0.2)
        self.assertEqual(raised.exception.kind, 'timeout')
        self.assertIn('address', raised.exception.message)

    def test_a_setup_the_deck_does_not_take(self):
        wifi, _ = make()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('', 'password1')
        self.assertIn('SSID', raised.exception.message)

    def test_a_deck_that_is_not_ready_is_said_in_words(self):
        from cflib.crazyflie.apiservice import EndpointNotReadyError
        fake = idle_mock()
        fake.scan.side_effect = EndpointNotReadyError('deck:bcCam is not ready')
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, None).scan()
        self.assertEqual(raised.exception.kind, 'busy')
        self.assertIn('not ready', raised.exception.message)

    def test_an_error_of_the_api_service_is_translated(self):
        fake = MagicMock()
        contracts = MagicMock()
        contracts.wifi.set.side_effect = EndpointError(ApiserviceErrorCode.BUSY, 'WiFi busy')
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, contracts).join('x', 'password1')
        self.assertEqual(raised.exception.kind, 'busy')


class StaticAddressTest(unittest.TestCase):
    def test_a_manual_address_is_set_as_the_contract_has_it(self):
        wifi, fake = make()
        static = StaticAddress('192.168.1.50', '255.255.255.0', '192.168.1.1', '')
        status = wifi.join('QuatroGansos', PASSWORD, static)
        network = fake.contracts.network.values
        self.assertEqual((network['ipv4.mode'], network['ipv4.static_address'], network['ipv4.static_prefix_len'],
                          network['ipv4.static_gateway'], network['ipv4.static_dns']),
                         (2, bytes([192, 168, 1, 50]), 24, bytes([192, 168, 1, 1]), bytes(4)))
        self.assertEqual((status.state, status.ip, status.netmask, status.gateway),
                         ('got_ip', '192.168.1.50', '255.255.255.0', '192.168.1.1'))

    def test_a_gateway_that_is_not_on_the_network_is_refused_by_the_deck(self):
        wifi, _ = make()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', PASSWORD, StaticAddress('192.168.1.50', '255.255.255.0', '10.0.0.1', ''))
        self.assertEqual(raised.exception.kind, 'busy')

    def test_the_steps_set_everything_so_that_nothing_is_left_of_an_earlier_setup(self):
        static = StaticAddress('10.0.0.5', '255.255.0.0', '', '')
        paths = [(contract, path) for contract, path, *_ in steps_of(station('x', 'password1', static))]
        for path in ('ipv4.mode', 'ipv4.static_address', 'ipv4.static_prefix_len', 'ipv4.static_gateway',
                     'ipv4.static_dns'):
            self.assertIn(('network', path), paths)

    def test_only_the_password_is_secret(self):
        secret = [path for _, path, _, _, is_secret in steps_of(station('x', 'password1')) if is_secret]
        self.assertEqual(secret, ['password'])


class AccessPointTest(unittest.TestCase):
    def test_the_deck_makes_a_network_and_gives_out_addresses(self):
        wifi, fake = make()
        status = wifi.create('my-deck', 'password1', 11)
        wifi_values, network = fake.contracts.wifi.values, fake.contracts.network.values
        self.assertEqual((wifi_values['mode'], wifi_values['ap_channel'], network['ipv4.mode']), (1, 11, 3))
        self.assertEqual((status.state, status.mode, status.ip, status.netmask),
                         ('got_ip', 'access_point', AP_ADDRESS, '255.255.255.0'))

    def test_it_cannot_scan_while_it_makes_a_network(self):
        wifi, _ = make()
        wifi.create('my-deck', 'password1', 11)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.scan()
        self.assertEqual(raised.exception.kind, 'busy')
        self.assertIn('Disconnect', raised.exception.message)

    def test_an_open_network_has_no_password(self):
        password = next(value for _, path, value, *_ in steps_of(access_point('open-deck', '', 6))
                        if path == 'password')
        self.assertEqual(password, '')


class CountryTest(unittest.TestCase):
    ON_13 = [('Near', -30, 6, 3, '00:00:00:00:00:02'), ('Top', -40, 13, 3, '00:00:00:00:00:03')]

    def test_the_list_follows_the_contract(self):
        self.assertEqual(len(camera_wifi.COUNTRIES), 42)
        self.assertEqual(camera_wifi.DEFAULT_COUNTRY, 'WW')
        self.assertEqual(camera_wifi.country_channels('SE'), list(range(1, 14)))
        for code in ('US', 'CA', 'TW', 'WW'):
            self.assertEqual(camera_wifi.country_channels(code), list(range(1, 12)))
        self.assertEqual(camera_wifi.country_channels('JP'), list(range(1, 15)))
        # channel 14 is for joining only
        self.assertEqual(camera_wifi.ap_channels('JP'), list(range(1, 14)))

    def test_a_code_that_is_not_known_is_shown_as_it_is_with_the_channels_of_the_world(self):
        self.assertEqual(camera_wifi.country_name('XY'), 'XY')
        self.assertEqual(camera_wifi.country_channels('XY'), list(range(1, 12)))

    def test_the_country_comes_right_after_the_mode(self):
        for setup in (station('x', 'password1', country='SE'), access_point('x', 'password1', 13, 'SE')):
            steps = steps_of(setup)
            self.assertEqual([path for _, path, *_ in steps[:2]], ['mode', 'country'])
            self.assertEqual(steps[1][2], 'SE')
            self.assertEqual(steps[1][0], 'wifi')

    def test_a_setup_without_a_country_is_the_world(self):
        self.assertEqual(steps_of(station('x', 'password1'))[1][2], 'WW')

    def test_the_scan_covers_the_channels_of_the_country_it_is_given(self):
        wifi, fake = make(access_points=self.ON_13)
        self.assertEqual([a.ssid for a in wifi.scan()], ['Near'])
        self.assertEqual([a.ssid for a in wifi.scan('SE')], ['Near', 'Top'])
        self.assertEqual(fake.contracts.wifi.values['country'], 'SE')
        self.assertEqual(fake.calls[-2:], [('set', 'country'), ('scan',)])

    def test_a_network_on_a_channel_of_another_country_is_not_found(self):
        wifi, _ = make(access_points=self.ON_13)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('Top', PASSWORD)
        self.assertIn('not found', raised.exception.message)
        self.assertEqual(wifi.join('Top', PASSWORD, country='SE').state, 'got_ip')

    def test_the_own_network_can_be_on_13_where_the_country_allows_it(self):
        wifi, _ = make()
        with self.assertRaises(CameraDeckError):
            wifi.create('my-deck', 'password1', 13)
        status = wifi.start(access_point('my-deck', 'password1', 13, 'SE'))
        self.assertEqual((status.state, status.country), ('got_ip', 'SE'))

    def test_a_country_the_deck_does_not_know_is_said_in_words(self):
        wifi, _ = make()
        with self.assertRaises(CameraDeckError) as raised:
            wifi.join('QuatroGansos', PASSWORD, country='se')
        self.assertEqual(raised.exception.kind, 'rejected')
        self.assertIn('country se', raised.exception.message)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.scan('XY')
        self.assertIn('country XY', raised.exception.message)

    def test_the_status_and_the_remembered_network_say_the_country(self):
        wifi, _ = make()
        self.assertEqual(wifi.status().country, 'WW')
        wifi.remember(station('QuatroGansos', PASSWORD, country='SE'))
        self.assertEqual(wifi.remembered().country, 'SE')

    def test_a_deck_without_the_country_has_none(self):
        wifi, fake = make()
        del fake.contracts.wifi.values['country']
        self.assertEqual(wifi.status().country, '')

    def test_setting_the_country_needs_usb(self):
        wifi, _ = make(trusted=False)
        with self.assertRaises(CameraDeckError) as raised:
            wifi.scan('SE')
        self.assertEqual(raised.exception.kind, 'usb_required')


class ChannelAndClientsTest(unittest.TestCase):
    def test_a_joined_network_says_its_channel_and_has_no_clients(self):
        wifi, _ = make()
        status = wifi.join('QuatroGansos', PASSWORD)
        self.assertEqual((status.channel, status.clients), (8, None))

    def test_the_own_network_says_its_channel_and_who_joined(self):
        wifi, fake = make()
        self.assertEqual((wifi.create('my-deck', 'password1', 11).channel, wifi.status().clients), (11, 0))
        fake.contracts.wifi.values['ap_clients'] = 2
        self.assertEqual(wifi.status().clients, 2)

    def test_none_when_on_no_network(self):
        wifi, _ = make()
        wifi.join('QuatroGansos', PASSWORD)
        wifi.leave()
        self.assertEqual((wifi.status().channel, wifi.status().clients), (None, None))

    def test_a_firmware_without_them(self):
        wifi, fake = make()
        wifi.create('my-deck', 'password1', 11)
        del fake.contracts.wifi.values['channel']
        del fake.contracts.wifi.values['ap_clients']
        status = wifi.status()
        self.assertEqual((status.state, status.channel, status.clients), ('got_ip', None, None))

    def test_the_channel_has_the_width_the_deck_says(self):
        wifi, _ = make(access_points=[('Wide', -30, 11, 3, '00:00:00:00:00:01', 40)])
        self.assertEqual([(a.channel, a.channel.width, a.channel.center) for a in wifi.scan()], [(11, 40, 2452)])
        channel = wifi.join('Wide', PASSWORD).channel
        self.assertEqual((channel, channel.width, channel.center), (11, 40, 2452))

    def test_a_firmware_without_the_width(self):
        wifi, fake = make()
        wifi.join('QuatroGansos', PASSWORD)
        del fake.contracts.wifi.values['channel_width']
        del fake.contracts.wifi.values['center_freq']
        channel = wifi.status().channel
        self.assertEqual((channel, channel.width, channel.center), (8, 0, 0))


class NoAnswerTest(unittest.TestCase):
    def test_a_deck_that_does_not_answer_is_said_in_words(self):
        from cflib.crazyflie.apiservice import CrazyflieApiserviceError, FirmwareErrno
        wifi = idle_mock()
        wifi.set_country.side_effect = CrazyflieApiserviceError(FirmwareErrno.ETIMEDOUT, False)
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(wifi, MagicMock()).scan('SE')
        self.assertEqual(raised.exception.kind, 'no_answer')
        self.assertIn('Switch the Crazyflie off and on', raised.exception.message)

    def test_also_when_it_is_why_the_contract_was_not_found(self):
        from cflib.crazyflie.apiservice import ContractNotFoundError, CrazyflieApiserviceError, FirmwareErrno
        endpoint = MagicMock(path='deck:bcCam')
        error = ContractNotFoundError('bitcraze.wifi@1.0',
                                      [(endpoint, CrazyflieApiserviceError(FirmwareErrno.ETIMEDOUT, False))])
        fake = MagicMock()
        fake.state.side_effect = error
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, None).status()
        self.assertEqual(raised.exception.kind, 'no_answer')

    def test_a_contract_that_is_not_there_is_still_no_deck(self):
        from cflib.crazyflie.apiservice import ContractNotFoundError
        fake = MagicMock()
        fake.state.side_effect = ContractNotFoundError('bitcraze.wifi@1.0')
        with self.assertRaises(CameraDeckError) as raised:
            CameraWifi(fake, None).status()
        self.assertEqual(raised.exception.kind, 'unavailable')


class OverRadioTest(unittest.TestCase):
    def test_a_change_of_the_wifi_needs_usb_and_says_so(self):
        wifi, _ = make(trusted=False)
        for action in (lambda: wifi.scan(), lambda: wifi.join('QuatroGansos', PASSWORD), wifi.leave):
            with self.assertRaises(CameraDeckError) as raised:
                action()
            self.assertEqual(raised.exception.kind, 'usb_required')
            self.assertIn('USB', raised.exception.message)

    def test_the_status_can_be_read_over_any_link(self):
        wifi, _ = make(trusted=False)
        self.assertEqual(wifi.status().state, 'disconnected')


class RememberTest(unittest.TestCase):
    def test_the_network_is_kept_in_a_script_with_the_password_as_a_secret(self):
        wifi, fake = make()
        wifi.remember(station('QuatroGansos', PASSWORD))
        storage = fake.contracts.storage
        self.assertEqual(storage.names(), ['cfc.0_wifi'])
        steps = storage.read('deck:bcCam', 'cfc.0_wifi')
        by_path = {step.path: step for step in steps}
        self.assertEqual(by_path['wifi.ssid'].value, b'QuatroGansos')
        self.assertIsNone(by_path['wifi.password'].value)           # never given back
        self.assertTrue(by_path['wifi.password'].secret)
        self.assertEqual(steps[-1].path, 'wifi.connect')            # and it joins
        self.assertNotIn(PASSWORD, str([str(step) for step in steps]))

    def test_it_says_which_network_is_remembered_and_forgets_it(self):
        wifi, _ = make()
        self.assertIsNone(wifi.remembered())
        wifi.remember(access_point('my-deck', 'password1', 11))
        self.assertEqual(tuple(wifi.remembered()), ('my-deck', True, 'WW'))
        wifi.forget()
        self.assertIsNone(wifi.remembered())

    def test_remembering_needs_usb(self):
        wifi, fake = make()
        fake.contracts.storage.online = False
        with self.assertRaises(CameraDeckError):
            wifi.remember(station('QuatroGansos', PASSWORD))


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

    def test_a_link_without_an_address_yet_is_connected_and_with_one_it_is_got_ip(self):
        self.assertEqual(make(join_state=WifiState.CONNECTED, has_address=True)[0].status().state, 'got_ip')

    def test_a_failed_link_says_why_and_the_deck_keeps_trying(self):
        wifi, fake = make()
        with self.assertRaises(CameraDeckError):
            wifi.join('QuatroGansos', 'wrong-password')
        fake._state = WifiState.FAILED          # the real deck is still trying, only the dialog told it to stop
        status = wifi.status()
        self.assertEqual(status.state, 'failed')
        self.assertIn('password', status.reason)

    def test_without_cf_wifi_there_is_no_wifi(self):
        cf = MagicMock(spec=['apiservice'])
        self.assertIsNone(CameraWifi.from_crazyflie(cf))

    def test_it_is_made_from_a_crazyflie(self):
        cf = MagicMock()
        self.assertIsNotNone(CameraWifi.from_crazyflie(cf))


if __name__ == '__main__':
    unittest.main()
