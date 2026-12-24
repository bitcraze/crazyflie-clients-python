"""Offline checks for the link statistics window."""
import os
import unittest
from threading import Thread
from unittest.mock import Mock
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox
from cflib.crazyflie.link_statistics import LinkStatistics
from cfclient.ui.dialogs.link_statistics import LinkStatisticsDialog


class LinkStatisticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.stats = LinkStatistics(Mock())
        self.dialog = LinkStatisticsDialog(self.stats)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.dialog.set_connected(True)

    def test_values_from_worker(self):
        def send():
            self.stats.link_quality_updated.call(97)
            self.stats.uplink_rssi_updated.call(62)
            self.stats.latency_updated.call(4.5)
            self.stats.downlink_congestion_updated.call(.23)
            self.stats.uplink_rate_updated.call(125)

        worker = Thread(target=send)
        worker.start()
        worker.join()
        self.dialog._refresh()
        labels = self.dialog._labels
        self.assertEqual(labels['link_quality'].text(), '97.0 %')
        self.assertEqual(labels['uplink_rssi'].text(), '-62.0 dBm')
        self.assertEqual(labels['latency'].text(), '4.5 ms')
        self.assertEqual(labels['downlink_congestion'].text(), '23.0 %')
        self.assertEqual(labels['uplink_rate'].text(), '125.0 packets/s')
        self.assertEqual(labels['downlink_rate'].text(), '—')

    def test_no_stale_values(self):
        with patch('cfclient.ui.dialogs.link_statistics.monotonic', return_value=1):
            self.stats.link_quality_updated.call(98)
        with patch('cfclient.ui.dialogs.link_statistics.monotonic', return_value=5):
            self.dialog._refresh()
        self.assertEqual(self.dialog._labels['link_quality'].text(), '—')

    def test_subscription_lifetime(self):
        caller = self.stats.link_quality_updated
        old = caller.callbacks[0]
        old(85)
        self.dialog._refresh()
        self.dialog.set_connected(False)
        self.assertFalse(caller.callbacks)
        self.assertFalse(self.dialog._history)
        self.dialog.set_connected(True)
        old(60)
        self.dialog._refresh()
        self.assertEqual(self.dialog._labels['link_quality'].text(), '—')
        self.dialog.hide()
        self.assertFalse(caller.callbacks)
        self.assertFalse(self.dialog._timer.isActive())
        self.dialog.show()
        self.assertEqual(len(caller.callbacks), 1)

    def test_close_button_and_escape(self):
        box = self.dialog.findChild(QDialogButtonBox)
        button = box.button(QDialogButtonBox.StandardButton.Close)
        self.assertTrue(button.isVisible())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(self.stats.link_quality_updated.callbacks)
        self.dialog.show()
        QTest.keyClick(self.dialog, Qt.Key.Key_Escape)
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(self.stats.link_quality_updated.callbacks)
