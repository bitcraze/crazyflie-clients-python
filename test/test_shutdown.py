import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6 import sip  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cfclient.ui.camera_stream_controller import CameraStreamController  # noqa: E402


class ShutdownTest(unittest.TestCase):
    def test_a_frame_that_comes_after_qt_deleted_the_controller_is_ignored(self):
        app = QApplication.instance() or QApplication([])
        controller = CameraStreamController()
        sip.delete(controller)
        # What the thread of the stream does after the client was closed, it used to raise RuntimeError
        controller._emit('frameAvailable')
        controller._emit('stateChanged', 'streaming', '')
        self.assertIsNotNone(app)

    def test_quitting_stops_the_stream_and_closes_a_recording(self):
        from cfclient.ui.tabs.WifiCameraTab import WifiCameraTab
        app = QApplication.instance() or QApplication([])
        tab = WifiCameraTab(MagicMock())
        calls = []
        tab._stream_controller.stop_recording = lambda: calls.append('recording')
        tab._stream_controller.stop = lambda quiet=False: calls.append(('stream', quiet))
        tab._deck_controller.stop = lambda: calls.append('deck')
        app.aboutToQuit.emit()
        self.assertEqual(calls, ['recording', ('stream', True), 'deck'])


if __name__ == '__main__':
    unittest.main()
