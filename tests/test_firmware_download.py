"""Exercise firmware downloads without a network or a Crazyflie."""
import io
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock
from unittest.mock import patch

from cfclient.ui.dialogs import bootloader


class FirmwareDownloadTest(unittest.TestCase):
    def setUp(self):
        self.downloader = bootloader.FirmwareDownloader(Mock(), Mock())
        self.addCleanup(self.downloader._tempDirectory.cleanup)
        self.signal = Mock()
        self.name = 'release - firmware-cf2-test.zip'
        self.path = Path(self.downloader._tempDirectory.name) / 'firmware-cf2-test.zip'
        network = patch.object(bootloader, 'urlopen')
        self.urlopen = network.start()
        self.addCleanup(network.stop)

    def download(self):
        self.downloader._download_release(self.signal, self.name, 'https://example.org/firmware.zip')

    def test_timeout(self):
        self.urlopen.side_effect = TimeoutError()
        self.download()
        self.signal.emit.assert_called_once_with(self.name, None)

    def test_release_list_offline(self):
        self.urlopen.side_effect = OSError()
        self.downloader._get_firmware_releases(self.signal)
        self.signal.emit.assert_called_once_with([])

    def test_invalid_download_then_retry_and_reuse(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('test', 'example')
        data.seek(0)
        self.urlopen.side_effect = [io.BytesIO(b'truncated'), data]
        self.download()
        self.signal.emit.assert_called_once_with(self.name, None)
        for _ in range(2):
            self.signal.reset_mock()
            self.download()
            self.signal.emit.assert_called_once_with(self.name, str(self.path))
        self.assertEqual(self.urlopen.call_count, 2)
