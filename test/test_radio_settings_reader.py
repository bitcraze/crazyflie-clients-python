"""
Tests of the reader of the radio settings stored in the Crazyflie (cfclient.ui.radio_settings_reader), and of the
radio overlap warning of the Wifi camera tab over USB. Run with: uv run python -m unittest discover test
"""

import importlib
import os
import time
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui import radio_settings_reader  # noqa: E402
from cfclient.ui.radio_settings_reader import RadioSettingsReader  # noqa: E402
from cfclient.utils.camera_wifi import WifiStatus  # noqa: E402

app = QApplication.instance() or QApplication([])


class FakeI2CMemory:
    """The update() of the I2C memory of cflib: a read that starts while another one goes on is dropped"""

    def __init__(self, channel=30, speed=2):
        self.valid = False
        self.elements = {}
        self._values = {'radio_channel': channel, 'radio_speed': speed}
        self._callback = None
        self.reads = 0

    def update(self, callback):
        if not self._callback:
            self.reads += 1
            self._callback = callback
            self.valid = False

    def finish(self):
        self.elements = dict(self._values)
        self.valid = True
        callback, self._callback = self._callback, None
        if callback:
            callback(self)


def wait_for(condition, seconds=2.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


def crazyflie(memory):
    cf = mock.MagicMock()
    cf.mem.get_mems.return_value = [memory]
    return cf


class ReaderTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(radio_settings_reader, 'READ_DELAY_MS', 20)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reader(self, memory):
        reader = RadioSettingsReader(crazyflie(memory))
        said = []
        reader.radioSettingsRead.connect(lambda channel, speed: said.append((channel, speed)))
        return reader, said

    def test_it_reads_after_a_moment(self):
        memory = FakeI2CMemory()
        reader, said = self.reader(memory)
        reader.read()
        self.assertEqual(memory.reads, 0)               # not at once, Configure 2.x reads then
        self.assertTrue(wait_for(lambda: memory.reads == 1))
        memory.finish()
        self.assertTrue(wait_for(lambda: said == [(30, 2)]))

    def test_the_values_another_read_got_are_used(self):
        memory = FakeI2CMemory()
        memory.update(lambda _: None)
        memory.finish()
        reader, said = self.reader(memory)
        reader.read()
        self.assertTrue(wait_for(lambda: said == [(30, 2)]))
        self.assertEqual(memory.reads, 1)               # only the other one

    def test_a_read_that_was_dropped_is_made_up_for(self):
        memory = FakeI2CMemory()
        configure = []
        memory.update(configure.append)                 # Configure 2.x reads, and ours is dropped
        reader, said = self.reader(memory)
        reader.read()
        time.sleep(0.05)
        app.processEvents()
        memory.finish()
        self.assertEqual(configure, [memory])           # the read of Configure 2.x is not taken away
        self.assertTrue(wait_for(lambda: said == [(30, 2)]))

    def test_told_once(self):
        memory = FakeI2CMemory()
        reader, said = self.reader(memory)
        reader.read()
        self.assertTrue(wait_for(lambda: memory.reads == 1))
        memory.finish()
        self.assertTrue(wait_for(lambda: said))
        time.sleep(0.1)
        app.processEvents()
        self.assertEqual(said, [(30, 2)])

    def test_a_cancelled_read_is_not_told(self):
        memory = FakeI2CMemory()
        reader, said = self.reader(memory)
        reader.read()
        self.assertTrue(wait_for(lambda: memory.reads == 1))
        reader.cancel()
        memory.finish()
        time.sleep(0.05)
        app.processEvents()
        self.assertEqual(said, [])


class TabOverUsbTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(radio_settings_reader, 'READ_DELAY_MS', 20)
        patcher.start()
        self.addCleanup(patcher.stop)
        tab_module = importlib.import_module('cfclient.ui.tabs.WifiCameraTab')
        self.memory = FakeI2CMemory(channel=20)
        helper = mock.MagicMock()
        helper.cf.mem.get_mems.return_value = [self.memory]
        self.tab = tab_module.WifiCameraTab(helper)
        # Only what matters here of connecting, the rest needs a real Crazyflie
        self.tab._isConnected = True

    def tearDown(self):
        self.tab._shutdown()

    def joined(self, channel):
        self.tab._deck_wifi_changed(WifiStatus('got_ip', 'Bitcraze', '192.168.5.17', '255.255.255.0', '192.168.5.1',
                                               '192.168.5.1', 'station', '', 'SE', channel, None))

    def connect_usb(self):
        self.tab._radio = None
        self.tab._radio_reader.read()

    def test_over_usb_the_radio_stored_in_the_crazyflie_is_warned_about(self):
        tab = self.tab
        self.joined(1)
        tab._link_read(None, -46)
        self.connect_usb()
        self.assertTrue(wait_for(lambda: self.memory.reads == 1))
        self.memory.finish()
        self.assertTrue(wait_for(lambda: tab._radio == (20, 2)))
        self.assertEqual(tab.signalStrengthLabel.text(), '-46 dBm · Radio overlap')
        self.assertIn('radio channel 20', tab.signalStrengthLabel.toolTip())

    def test_no_warning_when_the_stored_radio_is_apart(self):
        self.memory._values['radio_channel'] = 30
        self.joined(1)
        self.tab._link_read(None, -46)
        self.connect_usb()
        self.assertTrue(wait_for(lambda: self.memory.reads == 1))
        self.memory.finish()
        self.assertTrue(wait_for(lambda: self.tab._radio == (30, 2)))
        self.assertEqual(self.tab.signalStrengthLabel.text(), '-46 dBm')


if __name__ == '__main__':
    unittest.main()
