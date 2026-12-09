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

from cflib.crazyflie.wifi import WifiState  # noqa: E402

from cfclient.ui.dialogs.wifi_dialog import WifiCameraDialog, manual_address_problem, networks_from_scan  # noqa: E402
from cfclient.utils.camera_deck_fake import FakeWifi  # noqa: E402
from cfclient.utils.camera_wifi import AccessPoint, CameraWifi  # noqa: E402
from cfclient.utils.wifi_mode import AddressMode, WifiMode  # noqa: E402

app = QApplication.instance() or QApplication([])


def ap(ssid, rssi, channel=1, security=3):
    return AccessPoint(ssid, rssi, channel, security, bytes(6))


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
        self.assertEqual(found, [('Home', 6, -26, 3), ('Office', 1, -50, 0)])

    def test_hidden_networks_are_left_out(self):
        self.assertEqual(networks_from_scan([ap('', -20), ap('Home', -60)]), [('Home', 1, -60, 3)])

    def test_nothing_found(self):
        self.assertEqual(networks_from_scan([]), [])


class ScanButtonTest(unittest.TestCase):
    def dialog(self, link='usb://0', ssid=None, **wifi_arguments):
        helper = MagicMock()
        helper.cf.link_uri = link
        helper.cf.is_connected.return_value = True
        self.fake = FakeWifi(**wifi_arguments)
        if ssid is not None:
            # Before the dialog is made: it reads the status in a thread as soon as it has a link
            self.fake.contracts.wifi.values['ssid'] = ssid
        wifi = CameraWifi(self.fake, self.fake.contracts)
        dialog = WifiCameraDialog(helper, wifi_factory=lambda: wifi)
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
                                              'Guest  (channel 1, -80 dBm, open)'])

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
        self.assertTrue(dialog.scanButton.isEnabled())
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
