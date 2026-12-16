"""
Tests of the stream controller: it streams from the address it is given, which is the camera deck of the connected
Crazyflie, and from nowhere else. Run with: uv run python -m unittest discover test
"""

import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui import camera_stream_controller as module  # noqa: E402


# Kept for the whole module: an application that is not referenced is deleted at once, and its event loop with it
app = QApplication.instance() or QApplication([])


def run(host, seconds=0.5, **patches):
    controller = module.CameraStreamController()
    states, started = [], []
    controller.stateChanged.connect(lambda state, message: states.append((state, message)))
    statistics = mock.Mock(fps=0.0, lost=0)
    with mock.patch.object(module, 'CameraStream') as stream:
        stream.side_effect = lambda ip, **kw: started.append(ip) or mock.Mock(**{'stats.return_value': statistics})
        for name, value in patches.items():
            setattr(module, name, value)
        controller.start(host)
        loop = QEventLoop()
        QTimer.singleShot(int(seconds * 1000), loop.quit)
        loop.exec()
    controller.stop(quiet=True)
    return states, started


class StartTest(unittest.TestCase):
    def test_it_streams_from_the_address_it_is_given_and_does_not_look_for_others(self):
        states, started = run('192.168.6.72')
        self.assertEqual(started, ['192.168.6.72'])
        self.assertEqual(states[0][0], 'waiting')
        self.assertFalse(hasattr(module, 'discover'))

    def test_without_an_address_it_does_not_stream_from_anything(self):
        states, started = run(None)
        self.assertEqual(started, [])
        self.assertEqual(states[-1][0], 'error')
        self.assertIn('no address', states[-1][1])


class WaitingTest(unittest.TestCase):
    def test_a_deck_that_never_sends_is_told_not_to_answer(self):
        original = module.WAIT_SECONDS
        try:
            states, _ = run('10.0.0.1', seconds=1.2, WAIT_SECONDS=0.2)
        finally:
            module.WAIT_SECONDS = original
        self.assertEqual(states[-1][0], 'error')
        self.assertIn('does not answer', states[-1][1])


if __name__ == '__main__':
    unittest.main()
