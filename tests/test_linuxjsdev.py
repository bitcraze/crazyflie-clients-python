"""Linux joystick recovery without USB hardware or a running GUI."""
import errno
import sys
import unittest
from unittest.mock import Mock
from unittest.mock import patch

if sys.platform.startswith('linux'):
    from cfclient.utils.input import JoystickReader
    from cfclient.utils.input.inputreaders import InputDevice
    from cfclient.utils.input.inputreaders import linuxjsdev


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux jsdev only')
class JoystickRecovery(unittest.TestCase):
    identity = ('Gamepad', '0003', '1234', 'abcd', '0001', '')

    def setUp(self):
        self.driver = linuxjsdev.Joystick()
        self.driver._scan = Mock(return_value=[(0, self.identity)])
        with patch.object(linuxjsdev.os, 'access', return_value=True):
            self.driver.devices()
        self.device = InputDevice('Gamepad', 0, self.driver)
        self.device.input_map = {
            'Input.AXIS-0': dict(type='Input.AXIS', key='thrust', offset=0, scale=-1),
            'Input.AXIS-1': dict(type='Input.AXIS', key='roll', offset=0, scale=1),
        }
        self.device.input_map_name = 'my-profile'
        self.reader = JoystickReader(do_device_discovery=False)
        self.reader._read_timer = Mock()
        self.reader.input_updated = Mock()
        self.reader.device_error = Mock()
        self.device.input = self.reader
        self.reader._selected_mux._devs['Device'] = self.device
        old = self.driver._js[0]
        old.axes, old.buttons = [0, 0], [0]
        old._f = Mock()
        old._f.read.side_effect = OSError(errno.ENODEV, 'removed')
        self.reader.read_input()
        self.reader._read_timer.stop.assert_called_once()
        self.reader.input_updated.call.assert_called_once_with(0, 0, 0, 0)
        self.assertIs(self.reader.lost_device, self.device)
        self.driver._scan.return_value = [(3, self.identity)]
        self.pad = Mock(num=3, axes=[0, 0], buttons=[0])
        self.pad.read.return_value = (self.pad.axes, self.pad.buttons)
        factory = patch.object(linuxjsdev, '_JS', return_value=self.pad)
        self.create = factory.start()
        self.addCleanup(factory.stop)

    def test_new_number_preserves_mapping_and_starts_once(self):
        self.device._prev_thrust = 45
        self.assertTrue(self.reader.retry_input())
        self.assertFalse(self.reader.retry_input())
        self.create.assert_called_once_with(3, 'Gamepad')
        self.assertIs(self.driver._js[0], self.pad)
        self.assertEqual(self.device.input_map_name, 'my-profile')
        self.assertEqual(self.device._prev_thrust, 0)
        self.reader._read_timer.start.assert_called_once()

    def test_missing_wrong_or_ambiguous_device(self):
        for candidates in ([], [(0, ('Gamepad', 'different'))], [(1, self.identity), (2, self.identity)]):
            self.driver._scan.return_value = candidates
            self.assertFalse(self.reader.retry_input())
        self.create.assert_not_called()

    def test_wait_for_neutral(self):
        for axes, buttons in (([0, 0], [1]), ([-1, 0], [0]), ([0, .9], [0])):
            self.pad.read.return_value = axes, buttons
            self.assertFalse(self.reader.retry_input())
        self.reader._read_timer.start.assert_not_called()
        self.pad.read.return_value = [0, 0], [0]
        self.assertTrue(self.reader.retry_input())

    def test_non_spring_throttle_must_be_down(self):
        self.reader.springy_throttle = False
        self.assertFalse(self.reader.retry_input())
        self.pad.read.return_value = [1, 0], [0]
        self.assertTrue(self.reader.retry_input())

    def test_permission_race_and_changed_layout(self):
        self.pad.open.side_effect = [PermissionError(), None]
        self.assertFalse(self.reader.retry_input())
        self.pad.axes = [0]
        self.assertFalse(self.reader.retry_input())
        self.reader._read_timer.start.assert_not_called()

    def test_device_changes_during_open(self):
        self.driver._scan.side_effect = [[(3, self.identity)], []]
        self.assertFalse(self.reader.retry_input())
        self.pad.close.assert_called_once()
        self.reader._read_timer.start.assert_not_called()
