"""
Tests of the video stream receiver (cfclient.utils.camera_stream) with packets made like the camera deck makes them,
and a fake deck on the loopback interface. Run with: uv run python -m unittest discover test
"""

import socket
import struct
import threading
import time
import unittest
import unittest.mock

from cfclient.utils import camera_stream
from cfclient.utils.camera_stream import HEADER, PACKET_PAYLOAD, CameraStream, FrameAssembler


def jpeg(size, fill=0x55):
    """Something that looks like a JPEG file to the receiver"""
    return b'\xff\xd8' + bytes([fill]) * (size - 4) + b'\xff\xd9'


def packets(number, data):
    """What the deck sends for one frame: packets of 1400 bytes, the last one padded with zeros"""
    count = (len(data) + PACKET_PAYLOAD - 1) // PACKET_PAYLOAD
    result = []
    for index in range(count):
        part = data[index * PACKET_PAYLOAD:(index + 1) * PACKET_PAYLOAD]
        result.append(HEADER.pack(number, index, count) + part.ljust(PACKET_PAYLOAD, b'\x00'))
    return result


class FrameAssemblerTest(unittest.TestCase):
    def test_a_frame_comes_out_without_the_padding(self):
        assembler = FrameAssembler()
        data = jpeg(4000)
        results = [assembler.add(p) for p in packets(7, data)]
        self.assertEqual(results[:-1], [None] * (len(results) - 1))
        self.assertEqual(results[-1], (7, data))
        self.assertEqual(assembler.lost, 0)

    def test_packets_in_any_order(self):
        assembler = FrameAssembler()
        data = jpeg(5000)
        result = None
        for p in reversed(packets(3, data)):
            result = assembler.add(p) or result
        self.assertEqual(result, (3, data))

    def test_a_frame_with_a_missing_packet_is_lost_when_a_newer_one_completes(self):
        assembler = FrameAssembler()
        first = packets(1, jpeg(4000))
        for p in first[:-1]:
            assembler.add(p)
        newer = jpeg(3000, 0x11)
        results = [assembler.add(p) for p in packets(2, newer)]
        self.assertEqual(results[-1], (2, newer))
        self.assertEqual(assembler.lost, 1)

    def test_the_packets_that_came_and_the_ones_missing_of_a_lost_frame_are_counted(self):
        assembler = FrameAssembler()
        broken = packets(1, jpeg(5000))          # 4 packets
        for packet in broken[:3]:
            assembler.add(packet)
        assembler.add(broken[0])                 # one that comes twice counts once
        for packet in packets(2, jpeg(100)):
            assembler.add(packet)
        self.assertEqual((assembler.packets, assembler.packets_missing, assembler.lost), (4, 1, 1))

    def test_old_unfinished_frames_are_given_up(self):
        assembler = FrameAssembler()
        assembler.add(packets(1, jpeg(4000))[0])
        for number in range(2, 9):
            assembler.add(packets(number, jpeg(3000))[0])      # all started, none finished
        self.assertGreaterEqual(assembler.lost, 1)

    def test_nonsense_is_ignored(self):
        assembler = FrameAssembler()
        for bad in (b'', b'short', HEADER.pack(1, 0, 0) + b'x' * 10, HEADER.pack(1, 5, 3) + b'x' * 10,
                    HEADER.pack(1, 0, 100000) + b'x' * 10, HEADER.pack(1, 0, 1)):
            self.assertIsNone(assembler.add(bad))

    def test_a_frame_that_is_not_a_jpeg_is_dropped(self):
        assembler = FrameAssembler()
        results = [assembler.add(p) for p in packets(1, b'\x00' * 3000)]
        self.assertIsNone(results[-1])
        self.assertEqual(assembler.lost, 1)

    def test_a_late_packet_of_an_old_frame_is_not_a_frame(self):
        assembler = FrameAssembler()
        for p in packets(20, jpeg(2000)):
            assembler.add(p)
        self.assertIsNone(assembler.add(packets(1, jpeg(1000))[0]))


class DeckRestartTest(unittest.TestCase):
    def test_frames_of_a_deck_that_started_again_come_through(self):
        assembler = FrameAssembler()
        for number in (5000, 5001):
            for p in packets(number, jpeg(3000)):
                assembler.add(p)
        half = packets(5002, jpeg(3000))
        assembler.add(half[0])                    # the deck stops in the middle of a frame
        data = jpeg(3000, 0x22)
        results = [assembler.add(p) for p in packets(1, data)]       # and starts counting from the start
        self.assertEqual(results[-1], (1, data))
        self.assertEqual(assembler.lost, 1)       # the frame it stopped in

    def test_a_late_packet_is_still_not_a_restart(self):
        assembler = FrameAssembler()
        for p in packets(100, jpeg(3000)):
            assembler.add(p)
        late = packets(97, jpeg(3000))
        self.assertIsNone(assembler.add(late[0]))
        data = jpeg(3000, 0x33)
        results = [assembler.add(p) for p in packets(101, data)]
        self.assertEqual(results[-1], (101, data))


class FakeDeck(threading.Thread):
    """Waits for a registration and then sends frames to whoever sent it, like the deck"""

    def __init__(self, frames, ignore_registrations=0):
        super().__init__(daemon=True)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(('127.0.0.1', 0))
        self.socket.settimeout(0.2)
        self.port = self.socket.getsockname()[1]
        self.frames = frames
        self.ignore = ignore_registrations
        self.registrations = 0
        self.stopping = False

    def run(self):
        while not self.stopping:
            try:
                _, client = self.socket.recvfrom(100)
            except socket.timeout:
                continue
            self.registrations += 1
            if self.registrations <= self.ignore:
                continue
            for number, data in enumerate(self.frames, start=1):
                for packet in packets(number, data):
                    self.socket.sendto(packet, client)
                time.sleep(0.01)
            return

    def stop(self):
        self.stopping = True
        self.join(timeout=2)
        self.socket.close()


def wait_for(condition, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class CameraStreamTest(unittest.TestCase):
    def test_registers_and_receives_the_frames(self):
        frames = [jpeg(30000 + n * 1000, n) for n in range(1, 6)]
        deck = FakeDeck(frames)
        deck.start()
        received = []
        stream = CameraStream('127.0.0.1', port=deck.port,
                              on_frame=lambda data, number: received.append((number, data)))
        try:
            stream.start()
            self.assertTrue(wait_for(lambda: len(received) == 5))
        finally:
            stream.stop()
            deck.stop()
        self.assertEqual(received, list(enumerate(frames, start=1)))
        stats = stream.stats()
        self.assertEqual((stats.frames, stats.lost), (5, 0))
        self.assertGreater(stats.bytes, sum(len(f) for f in frames))

    def test_registers_again_when_nothing_comes(self):
        # A deck that was restarted has forgotten who to send to
        old = camera_stream.REGISTER_AFTER_SILENCE
        camera_stream.REGISTER_AFTER_SILENCE = 0.3
        deck = FakeDeck([jpeg(5000)], ignore_registrations=1)
        deck.start()
        received = []
        stream = CameraStream('127.0.0.1', port=deck.port, on_frame=lambda data, number: received.append(number))
        try:
            stream.start()
            self.assertTrue(wait_for(lambda: len(received) == 1))
        finally:
            stream.stop()
            deck.stop()
            camera_stream.REGISTER_AFTER_SILENCE = old
        self.assertGreaterEqual(deck.registrations, 2)

    def test_an_error_that_stops_the_stream_from_its_own_thread_is_told(self):
        errors = []
        stream = CameraStream('127.0.0.1', 9, on_error=lambda message: (errors.append(message), stream.stop()))
        with unittest.mock.patch.object(socket.socket, 'sendto', side_effect=OSError('unreachable')):
            stream.start()
            stream._thread.join(2)
        self.assertFalse(stream._thread.is_alive())
        self.assertEqual(len(errors), 1)

    def test_stop_ends_the_thread(self):
        deck = FakeDeck([])
        deck.start()
        stream = CameraStream('127.0.0.1', port=deck.port)
        stream.start()
        thread = stream._thread
        stream.stop()
        deck.stop()
        self.assertFalse(thread.is_alive())

    def test_the_frame_rate(self):
        deck = FakeDeck([jpeg(3000)] * 10)
        deck.start()
        stream = CameraStream('127.0.0.1', port=deck.port)
        try:
            stream.start()
            self.assertTrue(wait_for(lambda: stream.stats().frames == 10))
            self.assertGreater(stream.stats().fps, 10)
        finally:
            stream.stop()
            deck.stop()
        self.assertEqual(struct.calcsize('<III'), 12)


if __name__ == '__main__':
    unittest.main()
