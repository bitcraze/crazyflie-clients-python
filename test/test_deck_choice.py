import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui import camera_stream_controller as module  # noqa: E402
from cfclient.utils.camera_discovery import CameraAddress  # noqa: E402

A = CameraAddress('bccam-aaaaaa', '10.0.0.1', 5005)
B = CameraAddress('bccam-bbbbbb', '10.0.0.2', 5005)


def run(decks, **kwargs):
    QApplication.instance() or QApplication([])
    controller = module.CameraStreamController()
    asked, started = [], []
    controller.choiceNeeded.connect(asked.append)
    with mock.patch.object(module, 'discover', return_value=decks), \
            mock.patch.object(module, 'CameraStream') as stream:
        statistics = mock.Mock(fps=0.0, lost=0)
        stream.side_effect = lambda ip, **kw: started.append(ip) or mock.Mock(**{'stats.return_value': statistics})
        controller.start(**kwargs)
        loop = QEventLoop()
        QTimer.singleShot(500, loop.quit)
        loop.exec()
    controller.stop(quiet=True)
    return controller, asked, started


class DeckChoice(unittest.TestCase):
    def test_single_deck_is_used(self):
        controller, asked, started = run([A])
        self.assertEqual(started, ['10.0.0.1'])
        self.assertEqual(controller.deck_name(), 'bccam-aaaaaa')
        self.assertEqual(asked, [])

    def test_several_decks_ask(self):
        _, asked, started = run([A, B])
        self.assertEqual(started, [])
        self.assertEqual(asked, [[A, B]])

    def test_remembered_deck_is_used(self):
        controller, asked, started = run([A, B], preferred='bccam-bbbbbb')
        self.assertEqual(started, ['10.0.0.2'])
        self.assertEqual(controller.deck_name(), 'bccam-bbbbbb')
        self.assertEqual(asked, [])

    def test_choose_always_asks(self):
        _, asked, started = run([A, B], preferred='bccam-bbbbbb', choose=True)
        self.assertEqual(started, [])
        self.assertEqual(len(asked), 1)


if __name__ == '__main__':
    unittest.main()


class WaitingTest(unittest.TestCase):
    def test_a_deck_that_never_sends_is_told_not_to_answer(self):
        QApplication.instance() or QApplication([])
        controller = module.CameraStreamController()
        states = []
        controller.stateChanged.connect(lambda state, message: states.append((state, message)))
        with mock.patch.object(module, 'WAIT_SECONDS', 0.2), \
                mock.patch.object(module, 'CameraStream') as stream, \
                mock.patch.object(module, 'resolve', side_effect=lambda host: host):
            stream.return_value = mock.Mock(**{'stats.return_value': mock.Mock(fps=0.0, lost=0)})
            controller.start('10.0.0.1')
            loop = QEventLoop()
            QTimer.singleShot(1200, loop.quit)
            loop.exec()
        controller.stop(quiet=True)
        self.assertEqual(states[-1][0], 'error')
        self.assertIn('does not answer', states[-1][1])
