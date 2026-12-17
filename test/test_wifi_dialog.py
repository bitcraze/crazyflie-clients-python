"""
Tests of the scan, connect and disconnect in the Wifi dialog, with a fake camera deck. Run with:
uv run python -m unittest discover test
"""

import logging
import os
import time
import unittest
from unittest.mock import MagicMock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QPushButton  # noqa: E402

from cfclient.utils import camera_wifi  # noqa: E402

if not camera_wifi.WIFI_API_AVAILABLE:
    raise unittest.SkipTest('cflib without cf.wifi')

from cflib.crazyflie.wifi import WifiFailReason, WifiState  # noqa: E402

from cfclient.ui.dialogs.wifi_dialog import WifiCameraDialog, manual_address_problem, networks_from_scan  # noqa: E402
from cfclient.utils.camera_deck_fake import FakeWifi  # noqa: E402
from cfclient.utils.camera_wifi import AccessPoint, CameraWifi  # noqa: E402
from cfclient.utils.wifi_mode import AddressMode, WifiMode  # noqa: E402

app = QApplication.instance() or QApplication([])


def ap(ssid, rssi, channel=1, security=3):
    return AccessPoint(ssid, rssi, channel, security, bytes(6))


class DictConfig(dict):
    """The client's Config, with get and set, without the user's real configuration"""

    def get(self, key):
        return self[key]

    def set(self, key, value):
        self[key] = value


def wait_for(condition, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class NetworksFromScanTest(unittest.TestCase):
    def test_one_network_per_name_with_the_strongest_access_point(self):
        found = networks_from_scan([ap('Home', -76, 8), ap('Office', -50, 1, 0), ap('Home', -26, 6)])
        self.assertEqual(found, [('Home', 6, -26, 3, None, None), ('Office', 1, -50, 0, None, None)])

    def test_hidden_networks_are_left_out(self):
        self.assertEqual(networks_from_scan([ap('', -20), ap('Home', -60)]), [('Home', 1, -60, 3, None, None)])

    def test_nothing_found(self):
        self.assertEqual(networks_from_scan([]), [])


class ScanButtonTest(unittest.TestCase):
    def dialog(self, link='usb://0', ssid=None, config=None, country=None, **wifi_arguments):
        helper = MagicMock()
        helper.cf.link_uri = link
        helper.cf.is_connected.return_value = True
        self.fake = FakeWifi(**wifi_arguments)
        if ssid is not None:
            # Before the dialog is made: it reads the status in a thread as soon as it has a link
            self.fake.contracts.wifi.values['ssid'] = ssid
        if country is not None:
            self.fake.contracts.wifi.values['country'] = country
        wifi = CameraWifi(self.fake, self.fake.contracts)
        self.config = config if config is not None else DictConfig(wifi_country='')
        dialog = WifiCameraDialog(helper, wifi_factory=lambda: wifi, config=self.config)
        dialog.set_link(link)
        return dialog

    def names(self, dialog):
        return [b.text() for b in dialog.findChildren(QPushButton) if '(' in b.text()]

    def test_scan_shows_the_networks(self):
        dialog = self.dialog(scan_seconds=0.2)
        dialog.scanButton.click()
        self.assertFalse(dialog.scanButton.isEnabled())
        self.assertEqual(dialog.scanButton.text(), 'Scanning...')
        dialog.scanButton.click()                     # a second click does nothing
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertEqual(dialog.scanButton.text(), 'Scan for Networks')
        self.assertEqual(self.names(dialog), ['QuatroGansos  (channel 8, -26 dBm)',
                                              'DIRECT-UpC48x Series  (channel 11, -51 dBm)',
                                              'Guest  (channel 1, 40 MHz, -80 dBm, open)'])

    def test_a_failed_scan_says_so(self):
        dialog = self.dialog(scan_fails=True)
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertIn('did not work', dialog.statusHintLabel.text())
        self.assertEqual(self.names(dialog), [])

    def test_no_networks(self):
        dialog = self.dialog(access_points=[])
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertEqual(dialog.statusHintLabel.text(), 'No networks found.')

    def scanned(self, access_points):
        dialog = self.dialog(scan_seconds=0.05, access_points=access_points)
        dialog.show()
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        app.processEvents()
        return dialog

    def pick(self, dialog, name):
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith(name)).click()

    def test_long_names_do_not_make_the_dialog_wider(self):
        short = self.scanned([('Home', -40, 1, 3, '00:00:00:00:00:01')])
        long_name = 'A very long name of a network' * 1
        wide = self.scanned([(long_name + ' ' + 'x' * 10, -40, 1, 3, '00:00:00:00:00:02')])
        self.assertEqual(wide.width(), short.width())
        button = next(b for b in wide.findChildren(QPushButton) if 'very long' in b.text())
        self.assertLessEqual(button.width(), wide.width())
        self.assertIn('very long', button.toolTip())            # the whole name is in the tooltip

    def test_a_long_list_is_scrolled_not_stretched(self):
        many = [('Network %02d' % n, -40 - n, 1 + n % 11, 3, '00:00:00:00:00:%02x' % n) for n in range(40)]
        dialog = self.scanned(many)
        few = self.scanned(many[:3])
        from cfclient.ui.dialogs import wifi_dialog
        row = dialog.findChildren(QPushButton)[-1].sizeHint().height()
        self.assertLessEqual(dialog.scanResultsScroll.height(), wifi_dialog.SCAN_VISIBLE_ROWS * (row + 2))
        self.assertGreater(dialog.height(), few.height())
        self.assertLess(dialog.height() - few.height(), 4 * (row + 2))
        self.assertEqual(dialog.width(), few.width())

    def test_an_open_network_needs_no_password(self):
        dialog = self.scanned([('Cafe', -40, 1, 0, '00:00:00:00:00:01'), ('Home', -50, 6, 3, '00:00:00:00:00:02')])
        dialog.passwordEdit.setText('left over')
        self.pick(dialog, 'Cafe')
        self.assertFalse(dialog.passwordEdit.isEnabled())
        self.assertEqual(dialog.passwordEdit.text(), '')
        self.assertTrue(dialog.connectButton.isEnabled())
        self.pick(dialog, 'Home')
        self.assertTrue(dialog.passwordEdit.isEnabled())
        self.pick(dialog, 'Cafe')
        dialog.networkNameEdit.setText('Typed by hand')             # not known to be open any more
        self.assertTrue(dialog.passwordEdit.isEnabled())

    def test_networks_the_deck_may_not_join_get_a_hint(self):
        dialog = self.scanned([('Work', -40, 1, 5, '00:00:00:00:00:01'), ('Old', -50, 6, 1, '00:00:00:00:00:02'),
                               ('Home', -60, 11, 3, '00:00:00:00:00:03')])
        self.pick(dialog, 'Work')
        self.assertIn('Enterprise', dialog.joinSecurityHintLabel.text())
        self.pick(dialog, 'Old')
        self.assertIn('WEP', dialog.joinSecurityHintLabel.text())
        self.pick(dialog, 'Home')
        self.assertEqual(dialog.joinSecurityHintLabel.text(), '')
        names = [b.text() for b in dialog.findChildren(QPushButton) if '(' in b.text()]
        self.assertIn('Work  (channel 1, -40 dBm, enterprise)', names)
        self.assertIn('Old  (channel 6, -50 dBm, WEP)', names)

    def test_picking_a_network_fills_in_the_name(self):
        dialog = self.dialog(scan_seconds=0.1)
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith('Guest')).click()
        self.assertEqual(dialog.networkNameEdit.text(), 'Guest')


class JoinTest(unittest.TestCase):
    PASSWORD = FakeWifi.PASSWORD

    def dialog(self, link='usb://0', ssid=None, **wifi_arguments):
        return ScanButtonTest.dialog(self, link, ssid, scan_seconds=0.02, join_seconds=0.3, **wifi_arguments)

    def scanned(self, **wifi_arguments):
        dialog = self.dialog(**wifi_arguments)
        dialog.show()
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        return dialog

    def pick(self, dialog, name):
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith(name)).click()

    def joined(self, dialog):
        return wait_for(lambda: 'joined' in dialog.statusHintLabel.text())

    def test_connecting_needs_a_password_of_the_right_length(self):
        dialog = self.scanned()
        self.pick(dialog, 'QuatroGansos')
        self.assertFalse(dialog.connectButton.isEnabled())
        dialog.passwordEdit.setText('short')
        self.assertFalse(dialog.connectButton.isEnabled())
        dialog.passwordEdit.setText(self.PASSWORD)
        self.assertTrue(dialog.connectButton.isEnabled())
        dialog.passwordEdit.setText('x' * 64)
        self.assertFalse(dialog.connectButton.isEnabled())

    def test_connecting_joins_the_network_and_shows_where(self):
        dialog = self.scanned()
        self.pick(dialog, 'QuatroGansos')
        dialog.passwordEdit.setText(self.PASSWORD)
        dialog.connectButton.click()
        # while it goes on: the password is gone, nothing else can be started
        self.assertEqual(dialog.passwordEdit.text(), '')
        self.assertIn('Connecting to "QuatroGansos"', dialog.statusHintLabel.text())
        for button in (dialog.connectButton, dialog.scanButton):
            self.assertFalse(button.isEnabled())
        self.assertTrue(self.joined(dialog))
        self.assertIn('192.168.68.126', dialog.statusHintLabel.text())
        self.assertEqual(dialog.statusLabel.text(), 'Connected to QuatroGansos')
        self.assertFalse(dialog.disconnectButton.isHidden())
        # On a network the deck must not scan, it can stop answering
        self.assertFalse(dialog.scanButton.isEnabled())
        self.assertEqual(self.fake.calls[-1], ('connect',))
        self.assertEqual(self.fake.contracts.wifi.values['ssid'], b'QuatroGansos')

    def test_an_open_network_is_joined_without_a_password(self):
        dialog = self.scanned()
        self.pick(dialog, 'Guest')
        self.assertTrue(dialog.connectButton.isEnabled())
        dialog.connectButton.click()
        self.assertTrue(self.joined(dialog))

    def test_the_wrong_password_says_so_and_is_not_kept(self):
        dialog = self.scanned()
        self.pick(dialog, 'QuatroGansos')
        dialog.passwordEdit.setText('not-the-password')
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'Could not connect' in dialog.statusHintLabel.text()))
        self.assertIn('did not accept the password', dialog.statusHintLabel.text())
        self.assertNotIn('not-the-password', dialog.statusHintLabel.text())
        self.assertEqual(dialog.passwordEdit.text(), '')
        self.assertEqual(dialog.statusLabel.text(), 'Not Connected')
        self.assertTrue(dialog.disconnectButton.isHidden())
        self.assertTrue(dialog.scanButton.isEnabled())

    def test_a_network_that_is_not_there(self):
        dialog = self.scanned()
        dialog.networkNameEdit.setText('Nowhere')
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'not found' in dialog.statusHintLabel.text()))

    def test_the_password_is_never_logged(self):
        records = []

        class Collect(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage() + ' ' + str(record.args))

        handler = Collect(logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            dialog = self.scanned()
            self.pick(dialog, 'QuatroGansos')
            dialog.passwordEdit.setText(self.PASSWORD)
            dialog.connectButton.click()
            self.assertTrue(self.joined(dialog))
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        self.assertTrue(records)
        self.assertFalse([r for r in records if self.PASSWORD in r])

    def test_disconnecting_leaves_the_network(self):
        dialog = self.scanned()
        self.pick(dialog, 'QuatroGansos')
        dialog.passwordEdit.setText(self.PASSWORD)
        dialog.connectButton.click()
        self.assertTrue(self.joined(dialog))
        dialog.disconnectButton.click()
        self.assertTrue(wait_for(lambda: 'left the network' in dialog.statusHintLabel.text()))
        self.assertEqual(dialog.statusLabel.text(), 'Not Connected')
        self.assertTrue(dialog.disconnectButton.isHidden())
        self.assertEqual(self.fake.state(), WifiState.DISCONNECTED)

    def test_a_deck_that_is_already_on_a_network_shows_it(self):
        helper_dialog = self.dialog(ssid=b'QuatroGansos', join_state=WifiState.CONNECTED, has_address=True)
        self.assertTrue(wait_for(lambda: helper_dialog.statusLabel.text() == 'Connected to QuatroGansos'))
        self.assertFalse(helper_dialog.disconnectButton.isHidden())

    def test_a_network_is_created_by_the_deck(self):
        dialog = self.dialog()
        dialog.createNameEdit.setText('MyDeck')
        dialog.createPasswordEdit.setText('longenough')
        dialog.createChannelCombo.setCurrentIndex(dialog.createChannelCombo.findData(11))
        dialog._on_create_clicked()
        self.assertEqual(dialog.createPasswordEdit.text(), '')          # not kept
        self.assertTrue(wait_for(lambda: 'MyDeck" is created' in dialog.statusHintLabel.text()))
        wifi, network = self.fake.contracts.wifi.values, self.fake.contracts.network.values
        self.assertEqual((wifi['mode'], wifi['ssid'], wifi['ap_channel'], network['ipv4.mode']), (1, b'MyDeck', 11, 3))
        self.assertEqual(dialog.statusLabel.text(), 'Network MyDeck is running')
        self.assertEqual(self.fake.contracts.storage.names(), [])      # not remembered unless asked

    def test_an_open_network_is_created_without_a_password(self):
        dialog = self.dialog()
        dialog.createNameEdit.setText('OpenDeck')
        dialog.createSecurityCombo.setCurrentIndex(1)
        dialog._on_create_clicked()
        self.assertTrue(wait_for(lambda: 'is created' in dialog.statusHintLabel.text()))

    def test_remembering_is_asked_for_and_the_network_can_be_forgotten(self):
        dialog = self.dialog()
        dialog.rememberCheck.setChecked(True)
        dialog.networkNameEdit.setText('Guest')
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'remembered in the Crazyflie' in dialog.statusHintLabel.text()))
        self.assertEqual(self.fake.contracts.storage.names(), ['cfc.0_wifi'])
        self.assertTrue(wait_for(lambda: not dialog.forgetButton.isHidden()))
        self.assertIn('Guest', dialog.rememberedLabel.text())
        dialog.forgetButton.click()
        self.assertTrue(wait_for(lambda: 'forgotten' in dialog.statusHintLabel.text()))
        self.assertTrue(wait_for(lambda: dialog.forgetButton.isHidden()))
        self.assertEqual(self.fake.contracts.storage.names(), [])

    def test_a_network_that_cannot_be_remembered_is_still_joined_and_says_so(self):
        dialog = self.dialog()
        self.fake.contracts.storage.online = False
        dialog.rememberCheck.setChecked(True)
        dialog.networkNameEdit.setText('Guest')
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'could not be remembered' in dialog.statusHintLabel.text()))
        self.assertEqual(dialog.statusLabel.text(), 'Connected to Guest')

    def test_a_deck_that_keeps_trying_can_be_stopped(self):
        dialog = self.dialog(ssid=b'QuatroGansos', join_state=WifiState.FAILED)
        self.assertTrue(wait_for(lambda: dialog.statusLabel.text() == 'Not connected, trying again'))
        self.assertFalse(dialog.disconnectButton.isHidden())

    def test_over_radio_the_remembered_network_can_still_be_seen(self):
        dialog = self.dialog(link='radio://0/80/2M')
        from cfclient.utils.camera_wifi import station
        CameraWifi(self.fake, self.fake.contracts).remember(station('Guest', ''))
        dialog.set_link('radio://0/80/2M')
        self.assertTrue(wait_for(lambda: not dialog.forgetButton.isHidden()))


class CountryTest(unittest.TestCase):
    ON_13 = [('Near', -30, 6, 3, '00:00:00:00:00:02'), ('Top', -40, 13, 3, '00:00:00:00:00:03')]

    def dialog(self, **arguments):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, join_seconds=0.05, **arguments)
        dialog.show()
        return dialog

    def choose(self, dialog, code):
        index = dialog.countryCombo.findData(code)
        dialog.countryCombo.setCurrentIndex(index)
        dialog.countryCombo.activated.emit(index)

    def channels(self, dialog):
        return [dialog.createChannelCombo.itemData(i) for i in range(dialog.createChannelCombo.count())]

    def read(self, dialog, code):
        """Wait for the deck's country to be read"""
        self.assertTrue(wait_for(lambda: dialog._deck_country == code))

    def test_the_list_has_the_world_first_and_then_the_countries_by_name(self):
        dialog = self.dialog()
        texts = [dialog.countryCombo.itemText(i) for i in range(dialog.countryCombo.count())]
        self.assertEqual(len(texts), 42)
        self.assertEqual(texts[0], 'World-wide (WW)')
        self.assertEqual(texts[1:], sorted(texts[1:]))
        self.assertIn('Sweden (SE)', texts)

    def test_a_deck_on_the_world_says_what_that_leaves_out(self):
        dialog = self.dialog()
        self.read(dialog, 'WW')
        self.assertEqual(dialog.countryCombo.currentData(), 'WW')
        self.assertIn('12 and 13', dialog.countryHintLabel.text())
        self.assertEqual(self.channels(dialog), list(range(1, 12)))

    def test_the_list_shows_the_country_of_the_deck(self):
        dialog = self.dialog(country='SE', config=DictConfig(wifi_country='US'))
        self.read(dialog, 'SE')
        self.assertEqual(dialog.countryCombo.currentData(), 'SE')
        self.assertFalse(dialog.countryHintLabel.isVisibleTo(dialog))
        self.assertEqual(self.channels(dialog), list(range(1, 14)))

    def test_a_country_that_is_not_known_is_shown_as_its_code(self):
        dialog = self.dialog(country='XY')
        self.read(dialog, 'XY')
        self.assertEqual(dialog.countryCombo.currentText(), 'XY')
        self.assertEqual(self.channels(dialog), list(range(1, 12)))

    def test_choosing_a_country_is_kept_and_only_sent_with_the_next_scan(self):
        dialog = self.dialog(access_points=self.ON_13)
        self.read(dialog, 'WW')
        self.choose(dialog, 'SE')
        self.assertEqual(self.config['wifi_country'], 'SE')
        self.assertEqual(self.fake.contracts.wifi.values['country'], 'WW')     # nothing sent yet
        self.assertIn('changes to Sweden', dialog.countryHintLabel.text())
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertEqual(self.fake.contracts.wifi.values['country'], 'SE')
        self.assertFalse(dialog.countryHintLabel.isVisibleTo(dialog))
        self.assertTrue(any(b.text().startswith('Top') for b in dialog.findChildren(QPushButton)))

    def test_the_last_choice_is_offered_for_a_deck_on_the_world(self):
        dialog = self.dialog(config=DictConfig(wifi_country='SE'))
        self.read(dialog, 'WW')
        self.assertEqual(dialog.countryCombo.currentData(), 'SE')
        self.assertIn('last choice', dialog.countryHintLabel.text())
        self.assertEqual(self.fake.contracts.wifi.values['country'], 'WW')

    def test_the_channels_of_the_own_network_follow_the_country(self):
        dialog = self.dialog()
        self.choose(dialog, 'SE')
        dialog.createChannelCombo.setCurrentIndex(dialog.createChannelCombo.findData(13))
        self.choose(dialog, 'JP')
        self.assertEqual(self.channels(dialog), list(range(1, 14)))       # never 14 for its own network
        self.assertEqual(dialog.createChannelCombo.currentData(), 13)
        self.choose(dialog, 'US')
        self.assertEqual(self.channels(dialog), list(range(1, 12)))
        self.assertNotEqual(dialog.createChannelCombo.currentData(), 13)

    def test_a_network_on_a_channel_the_country_does_not_allow_cannot_be_joined(self):
        dialog = self.dialog(access_points=self.ON_13)
        self.choose(dialog, 'SE')
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith('Top')).click()
        dialog.passwordEdit.setText(FakeWifi.PASSWORD)
        self.assertTrue(dialog.connectButton.isEnabled())
        self.choose(dialog, 'US')
        self.assertFalse(dialog.connectButton.isEnabled())
        self.assertIn('not allowed in United States', dialog.joinChannelHintLabel.text())
        self.assertTrue(any('not allowed in United States' in b.text() for b in dialog.findChildren(QPushButton)))

    def test_connecting_sends_the_country(self):
        dialog = self.dialog()
        self.choose(dialog, 'DE')
        dialog.networkNameEdit.setText('QuatroGansos')
        dialog.passwordEdit.setText(FakeWifi.PASSWORD)
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'joined' in dialog.statusHintLabel.text()))
        self.assertEqual(self.fake.contracts.wifi.values['country'], 'DE')

    def test_the_remembered_network_says_its_country(self):
        dialog = self.dialog()
        self.choose(dialog, 'SE')
        dialog.rememberCheck.setChecked(True)
        dialog.networkNameEdit.setText('QuatroGansos')
        dialog.passwordEdit.setText(FakeWifi.PASSWORD)
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'Sweden' in dialog.rememberedLabel.text()))

    def test_the_country_can_only_be_changed_over_usb(self):
        dialog = self.dialog()
        dialog.set_link('radio://0/80/2M')
        self.assertFalse(dialog.countryCombo.isEnabled())

    def test_the_next_crazyflie_starts_from_its_own_deck(self):
        dialog = self.dialog(config=DictConfig(wifi_country='SE'))
        self.choose(dialog, 'DK')
        dialog.set_link(None)
        self.assertEqual(dialog.countryCombo.currentData(), 'DK')        # the last choice
        self.assertIsNone(dialog._deck_country)


class DeckChannelTest(unittest.TestCase):
    def test_the_channel_the_deck_is_on_is_checked_against_the_radio(self):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, join_seconds=0.05,
                                       access_points=[('Near13', -30, 13, 3, '00:00:00:00:00:03')])
        dialog.show()
        self.fake.contracts.wifi.values['country'] = 'SE'
        CameraWifi(self.fake, self.fake.contracts).join('Near13', FakeWifi.PASSWORD, country='SE')
        dialog.set_radio_settings(80, 2)
        dialog._read_status()
        self.assertTrue(wait_for(lambda: dialog._deck_wifi_channel == (13, 20, 2472)))
        self.assertIn('Wifi channel 13 may disturb the radio link on radio channel 80',
                      dialog.statusChannelLabel.text())
        self.assertIn('exclamation-triangle', dialog.statusChannelLabel.text())
        CameraWifi(self.fake, self.fake.contracts).leave()
        dialog._read_status()
        self.assertTrue(wait_for(lambda: dialog._deck_wifi_channel[0] is None))
        self.assertFalse(dialog.statusChannelLabel.text())


class LostNetworkTest(unittest.TestCase):
    def test_a_network_that_is_lost_while_the_dialog_is_open_is_shown(self):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, join_seconds=0.02)
        dialog.show()
        wifi = CameraWifi(self.fake, self.fake.contracts)
        dialog.show_deck_wifi(wifi.join('QuatroGansos', FakeWifi.PASSWORD))
        self.assertEqual(dialog.statusLabel.text(), 'Connected to QuatroGansos')
        self.fake.lose_network()
        dialog.show_deck_wifi(wifi.status())
        self.assertEqual(dialog.statusLabel.text(), 'Not connected, trying again')
        self.assertIn('lost the network', dialog.statusHintLabel.text())
        # The deck tries again, and the password may have been changed by then
        self.fake.lose_network(WifiFailReason.AUTHENTICATION_FAILED)
        dialog.show_deck_wifi(wifi.status())
        self.assertIn('did not accept the password', dialog.statusHintLabel.text())
        dialog.show_deck_wifi(wifi.join('QuatroGansos', FakeWifi.PASSWORD))
        self.assertEqual(dialog.statusLabel.text(), 'Connected to QuatroGansos')
        self.assertEqual(dialog.statusHintLabel.text(), '')


class ScanOnNetworkTest(unittest.TestCase):
    def test_no_scan_while_the_deck_is_on_a_network_and_again_once_it_left(self):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, join_seconds=0.02)
        dialog.show()
        CameraWifi(self.fake, self.fake.contracts).join('QuatroGansos', FakeWifi.PASSWORD)
        dialog._read_status()
        self.assertTrue(wait_for(lambda: not dialog.scanButton.isEnabled()))
        self.assertIn('Disconnect the camera deck', dialog.scanHintLabel.text())
        self.assertFalse(dialog.scanHintLabel.isHidden())
        dialog._on_scan_clicked()
        self.assertNotIn(('scan',), self.fake.calls)
        dialog.disconnectButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertTrue(dialog.scanHintLabel.isHidden())

    def test_no_scan_while_the_deck_keeps_trying_to_join(self):
        dialog = ScanButtonTest.dialog(self, ssid=b'QuatroGansos', join_state=WifiState.FAILED)
        self.assertTrue(wait_for(lambda: not dialog.scanButton.isEnabled()))

    def test_a_deck_that_does_not_answer_is_said_so(self):
        from cflib.crazyflie.apiservice import CrazyflieApiserviceError, FirmwareErrno
        dialog = ScanButtonTest.dialog(self)
        dialog.show()
        self.fake.scan = lambda timeout=None: (_ for _ in ()).throw(
            CrazyflieApiserviceError(FirmwareErrno.ETIMEDOUT, False))
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        self.assertEqual(dialog.statusHintLabel.text(), 'The scan did not work: The camera deck does not answer. '
                                                        'Switch the Crazyflie off and on to restart it.')


class OverlapWarningTest(unittest.TestCase):
    def dialog(self):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, country='SE',
                                       access_points=[('Office13', -40, 13, 3, '00:00:00:00:00:01'),
                                                      ('Lab', -60, 6, 3, '00:00:00:00:00:02')])
        dialog.show()
        dialog.set_radio_settings(80, 2)
        return dialog

    def test_a_network_that_may_disturb_the_radio_has_an_icon_and_a_warning(self):
        dialog = self.dialog()
        self.assertTrue(wait_for(lambda: dialog._deck_country == 'SE'))
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        buttons = {b.text().split()[0]: b for b in dialog.findChildren(QPushButton) if '(' in b.text()}
        self.assertFalse(buttons['Office13'].icon().isNull())
        self.assertTrue(buttons['Lab'].icon().isNull())
        self.assertIn('Use radio channel', buttons['Office13'].toolTip())
        buttons['Office13'].click()
        self.assertIn('may disturb the radio link', dialog.joinChannelHintLabel.text())
        self.assertIn('Configure 2.x', dialog.joinChannelHintLabel.text())

    def test_a_wide_network_is_warned_about_for_its_whole_channel(self):
        # Two networks on channel 6: only the wide one, with its second half above, reaches radio channel 60
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02,
                                       access_points=[('Wide', -40, 6, 3, '00:00:00:00:00:01', 2447),
                                                      ('Narrow', -60, 6, 3, '00:00:00:00:00:02')])
        dialog.show()
        dialog.set_radio_settings(60, 2)
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        buttons = {b.text().split()[0]: b for b in dialog.findChildren(QPushButton) if '(' in b.text()}
        self.assertFalse(buttons['Wide'].icon().isNull())
        self.assertTrue(buttons['Narrow'].icon().isNull())
        buttons['Wide'].click()
        self.assertIn('Wifi channel 6 (40 MHz wide) may disturb', dialog.joinChannelHintLabel.text())
        buttons['Narrow'].click()
        self.assertFalse(dialog.joinChannelHintLabel.text())
        # The same once the deck has joined it
        CameraWifi(self.fake, self.fake.contracts).join('Wide', FakeWifi.PASSWORD)
        dialog._read_status()
        self.assertTrue(wait_for(lambda: dialog._deck_wifi_channel == (6, 40, 2447)))
        self.assertIn('Wifi channel 6 (40 MHz wide) may disturb', dialog.statusChannelLabel.text())

    def test_a_channel_of_the_own_network_that_may_disturb_the_radio(self):
        dialog = self.dialog()
        self.assertTrue(wait_for(lambda: dialog._deck_country == 'SE'))
        combo = dialog.createChannelCombo
        combo.setCurrentIndex(combo.findData(13))
        self.assertFalse(combo.itemIcon(combo.findData(13)).isNull())
        self.assertTrue(combo.itemIcon(combo.findData(1)).isNull())
        self.assertIn('Pick Wifi channel 1\u201311 instead', dialog.createChannelHintLabel.text())
        combo.setCurrentIndex(combo.findData(1))
        self.assertFalse(dialog.createChannelHintLabel.text())

    def test_over_radio_the_channel_in_use_comes_from_the_address(self):
        dialog = ScanButtonTest.dialog(self, link='radio://0/65/250K')
        self.assertEqual((dialog._radio_channel, dialog._radio_speed), (65, 0))

    def test_the_warnings_are_boxes_that_stand_out(self):
        dialog = self.dialog()
        self.assertIn('border', dialog.statusChannelLabel.styleSheet())


class ManualAddressProblemTest(unittest.TestCase):
    def test_an_address_that_fits_is_fine(self):
        self.assertIsNone(manual_address_problem('192.168.1.50', '255.255.255.0', '192.168.1.1'))

    def test_what_is_not_typed_yet_is_not_a_problem(self):
        self.assertIsNone(manual_address_problem('', '', ''))
        self.assertIsNone(manual_address_problem('192.168.1.50', '', ''))

    def test_each_part_is_checked(self):
        self.assertIn('IPv4 address', manual_address_problem('192.168.1', '255.255.255.0', '192.168.1.1'))
        self.assertIn('netmask', manual_address_problem('192.168.1.50', '255.255.0', '192.168.1.1'))
        self.assertIn('netmask', manual_address_problem('192.168.1.50', '255.0.255.0', '192.168.1.1'))
        self.assertIn('netmask', manual_address_problem('192.168.1.50', '0.0.0.0', '192.168.1.1'))
        self.assertIn('gateway', manual_address_problem('192.168.1.50', '255.255.255.0', 'router'))

    def test_the_gateway_has_to_be_on_the_network_of_the_address(self):
        self.assertIn('same network', manual_address_problem('192.168.1.50', '255.255.255.0', '192.168.2.1'))

    def test_the_address_of_the_whole_network_is_not_one_to_use(self):
        self.assertIn('whole network', manual_address_problem('192.168.1.0', '255.255.255.0', '192.168.1.1'))
        self.assertIn('whole network', manual_address_problem('192.168.1.255', '255.255.255.0', '192.168.1.1'))


class FakeI2CMemory:
    """The update() of the I2C memory of cflib: a read that starts while another one goes on is dropped"""

    def __init__(self):
        self.valid = False
        self.elements = {}
        self._callback = None

    def update(self, callback):
        if not self._callback:
            self._callback = callback
            self.valid = False

    def finish(self):
        self.elements = {'radio_channel': 70, 'radio_speed': 2}
        self.valid = True
        callback, self._callback = self._callback, None
        if callback:
            callback(self)


class RadioSettingsTest(unittest.TestCase):
    """Configure 2.x reads the same memory when the Crazyflie connects, the dialog must not take that read away"""

    def dialog(self, memory):
        dialog = ScanButtonTest.dialog(self)
        dialog._helper.cf.mem.get_mems.return_value = [memory]
        return dialog

    def test_a_hidden_dialog_does_not_read_when_the_crazyflie_connects(self):
        memory = FakeI2CMemory()
        dialog = self.dialog(memory)
        dialog.set_link('usb://0')                      # as on connecting, with the dialog closed
        configure = []
        memory.update(configure.append)                 # what Configure 2.x does then
        memory.finish()
        self.assertEqual(configure, [memory])

    def test_the_values_configure_read_are_used_when_the_dialog_is_opened(self):
        memory = FakeI2CMemory()
        memory.update(lambda _: None)
        memory.finish()
        dialog = self.dialog(memory)
        dialog.show()
        self.assertTrue(wait_for(lambda: dialog._radio_channel == 70))

    def test_an_open_dialog_waits_for_the_read_of_configure(self):
        memory = FakeI2CMemory()
        dialog = self.dialog(memory)
        dialog.show()
        dialog.set_link('usb://0')
        configure = []
        memory.update(configure.append)
        memory.finish()
        self.assertEqual(configure, [memory])
        self.assertTrue(wait_for(lambda: dialog._radio_channel == 70))


class DeckRulesOfTheAddressTest(unittest.TestCase):
    def test_the_gateway_and_the_dns_server_are_optional_but_checked_when_typed(self):
        self.assertIsNone(manual_address_problem('192.168.1.50', '255.255.255.0', '', ''))
        self.assertIn('DNS', manual_address_problem('192.168.1.50', '255.255.255.0', '', 'dns'))
        self.assertIn('DNS', manual_address_problem('192.168.1.50', '255.255.255.0', '', '224.0.0.1'))

    def test_the_deck_takes_a_prefix_of_at_most_30_bits(self):
        self.assertIsNone(manual_address_problem('192.168.1.50', '255.255.255.252', ''))
        for mask in ('255.255.255.254', '255.255.255.255'):
            self.assertIn('netmask', manual_address_problem('192.168.1.50', mask, ''))

    def test_an_address_of_a_device_is_unicast(self):
        for address in ('127.0.0.1', '224.0.0.5', '240.0.0.1', '0.1.2.3'):
            self.assertIn('pick another', manual_address_problem(address, '255.0.0.0', ''))

    def test_the_gateway_is_another_host_of_the_network(self):
        self.assertIn('same as', manual_address_problem('192.168.1.50', '255.255.255.0', '192.168.1.50'))
        self.assertIn('whole network', manual_address_problem('192.168.1.50', '255.255.255.0', '192.168.1.255'))


class WifiAndNetworkSettingsTest(unittest.TestCase):
    def dialog(self):
        dialog = ScanButtonTest.dialog(self, scan_seconds=0.02, join_seconds=0.2)
        dialog.show()
        return dialog

    def enabled(self, dialog):
        return [button.isEnabled() for button in dialog._address_selector._buttons]

    def test_the_wifi_modes_are_infrastructure_and_access_point(self):
        dialog = self.dialog()
        self.assertEqual(len(dialog._mode_selector._buttons), 2)
        self.assertEqual(dialog._wifi_mode(), WifiMode.JOIN)
        self.assertFalse(dialog.joinPanel.isHidden())
        self.assertTrue(dialog.createPanel.isHidden())
        self.assertFalse(dialog.connectButton.isHidden())
        self.assertTrue(dialog.createButton.isHidden())

    def test_an_access_point_has_its_own_network_and_shares_addresses(self):
        dialog = self.dialog()
        dialog._mode_selector.set_current_index(1)
        self.assertTrue(dialog.joinPanel.isHidden())
        self.assertFalse(dialog.createPanel.isHidden())
        self.assertFalse(dialog.createButton.isHidden())
        self.assertTrue(dialog.connectButton.isHidden())
        self.assertEqual(dialog._address_mode(), AddressMode.SHARED)
        self.assertEqual(self.enabled(dialog), [False, False, True])

    def test_infrastructure_picks_between_auto_and_manual_and_starts_on_auto(self):
        dialog = self.dialog()
        self.assertEqual(dialog._address_mode(), AddressMode.AUTO)
        self.assertEqual(self.enabled(dialog), [True, True, False])
        self.assertTrue(dialog.manualPanel.isHidden())

    def test_what_was_picked_for_infrastructure_is_there_again_after_an_access_point(self):
        dialog = self.dialog()
        dialog._address_selector.set_current_index(1)
        self.assertFalse(dialog.manualPanel.isHidden())
        dialog._mode_selector.set_current_index(1)
        self.assertEqual(dialog._address_mode(), AddressMode.SHARED)
        self.assertTrue(dialog.manualPanel.isHidden())
        dialog._mode_selector.set_current_index(0)
        self.assertEqual(dialog._address_mode(), AddressMode.MANUAL)
        self.assertFalse(dialog.manualPanel.isHidden())

    def test_a_manual_address_has_to_be_complete_and_right_before_connecting(self):
        dialog = self.dialog()
        dialog.networkNameEdit.setText('Open')
        self.assertTrue(dialog.connectButton.isEnabled())
        dialog._address_selector.set_current_index(1)
        self.assertFalse(dialog.connectButton.isEnabled())
        dialog.ipAddressEdit.setText('192.168.1.50')
        dialog.netmaskEdit.setText('255.255.0')
        dialog.gatewayEdit.setText('192.168.1.1')
        self.assertFalse(dialog.connectButton.isEnabled())
        self.assertIn('netmask', dialog.manualHintLabel.text())
        dialog.netmaskEdit.setText('255.255.255.0')
        self.assertTrue(dialog.connectButton.isEnabled())
        self.assertTrue(dialog.manualHintLabel.isHidden())

    def test_a_manual_address_is_sent_to_the_deck(self):
        dialog = self.dialog()
        dialog.networkNameEdit.setText('Guest')
        dialog._address_selector.set_current_index(1)
        for edit, text in ((dialog.ipAddressEdit, '192.168.1.50'), (dialog.netmaskEdit, '255.255.255.0'),
                           (dialog.gatewayEdit, '192.168.1.1'), (dialog.dnsEdit, '192.168.1.2')):
            edit.setText(text)
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: '192.168.1.50' in dialog.statusHintLabel.text()))
        network = self.fake.contracts.network.values
        self.assertEqual((network['ipv4.mode'], network['ipv4.static_prefix_len'], network['ipv4.static_dns']),
                         (2, 24, bytes([192, 168, 1, 2])))

    def test_the_gateway_and_the_dns_server_are_not_needed(self):
        dialog = self.dialog()
        dialog.networkNameEdit.setText('Guest')
        dialog._address_selector.set_current_index(1)
        dialog.ipAddressEdit.setText('192.168.1.50')
        dialog.netmaskEdit.setText('255.255.255.0')
        self.assertTrue(dialog.connectButton.isEnabled())

    def test_auto_still_connects(self):
        dialog = self.dialog()
        dialog.scanButton.click()
        self.assertTrue(wait_for(lambda: dialog.scanButton.isEnabled()))
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith('QuatroGansos')).click()
        dialog.passwordEdit.setText(FakeWifi.PASSWORD)
        dialog.connectButton.click()
        self.assertTrue(wait_for(lambda: 'joined' in dialog.statusHintLabel.text()))

    def test_the_new_settings_follow_the_usb_link(self):
        dialog = self.dialog()
        dialog.set_link('radio://0/80/2M')
        for widget in (dialog.networkSettingsPanel, dialog.actionPanel, dialog._mode_selector, dialog.joinPanel):
            self.assertFalse(widget.isEnabled())
        dialog.set_link('usb://0')
        for widget in (dialog.networkSettingsPanel, dialog.actionPanel, dialog._mode_selector, dialog.joinPanel):
            self.assertTrue(widget.isEnabled())


if __name__ == '__main__':
    unittest.main()
