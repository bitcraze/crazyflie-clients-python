"""
Tests of the .mov writer and the recorder of the video stream. Run with: uv run python -m unittest discover test
"""

import csv
import os
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

from cfclient.utils import camera_recorder
from cfclient.utils.camera_recorder import CameraRecorder, next_recording_path, timing_path
from cfclient.utils.mov_writer import TIME_SCALE, MjpegMovWriter


def jpeg(size, fill=0x55):
    return b'\xff\xd8' + bytes([fill]) * (size - 4) + b'\xff\xd9'


def read_file(path):
    with open(path, 'rb') as f:
        return f.read()


def atoms(data):
    """The atoms next to each other in data: (kind, payload)"""
    found, position = [], 0
    while position < len(data):
        size, kind = struct.unpack('>I4s', data[position:position + 8])
        assert size >= 8 and position + size <= len(data), 'an atom runs past the end of its parent'
        found.append((kind, data[position + 8:position + size]))
        position += size
    assert position == len(data)
    return found


def find(data, *path):
    for kind in path:
        data = dict(atoms(data))[kind]
    return data


def read_mov(path):
    """The frames and the numbers of a .mov file, read the way a player does"""
    data = read_file(path)
    top = atoms(data)
    kinds = [kind for kind, _ in top]
    assert kinds[0] == b'ftyp' and kinds[1] == b'mdat', kinds
    result = {'kinds': kinds, 'frames': []}
    if b'moov' not in kinds:
        return result
    moov = dict(top)[b'moov']
    stbl = find(moov, b'trak', b'mdia', b'minf', b'stbl')
    tkhd = find(moov, b'trak', b'tkhd')
    mdhd = find(moov, b'trak', b'mdia', b'mdhd')
    stts, stsz, stco, stsd = (find(stbl, kind) for kind in (b'stts', b'stsz', b'stco', b'stsd'))
    sizes = struct.unpack('>%dI' % struct.unpack('>I', stsz[8:12])[0], stsz[12:])
    offsets = struct.unpack('>%dI' % struct.unpack('>I', stco[4:8])[0], stco[8:])
    durations = []
    for i in range(struct.unpack('>I', stts[4:8])[0]):
        count, duration = struct.unpack('>II', stts[8 + 8 * i:16 + 8 * i])
        durations += [duration] * count
    result['frames'] = [data[offset:offset + size] for offset, size in zip(offsets, sizes)]
    result['durations'] = durations
    result['timescale'], result['duration'] = struct.unpack('>II', mdhd[12:20])
    result['matrix'] = struct.unpack('>9I', tkhd[40:76])
    result['track_size'] = tuple(value >> 16 for value in struct.unpack('>II', tkhd[76:84]))
    entry = stsd[8:]
    result['codec'] = entry[4:8]
    result['entry_size'] = struct.unpack('>HH', entry[32:36])
    return result


IDENTITY = (0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


class MovWriterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'test.mov')

    def tearDown(self):
        self.dir.cleanup()

    def write(self, times, rotated=False, width=64, height=48):
        writer = MjpegMovWriter(self.path, width, height, rotated)
        frames = [jpeg(100 + n, n) for n in range(len(times))]        # odd and even sizes
        for frame, moment in zip(frames, times):
            writer.add_frame(frame, moment)
        writer.close()
        return frames

    def test_frames_are_saved_byte_for_byte(self):
        frames = self.write([10.0 + 0.04 * n for n in range(7)])
        mov = read_mov(self.path)
        self.assertEqual(mov['frames'], frames)
        self.assertEqual(mov['codec'], b'jpeg')
        self.assertEqual(mov['entry_size'], (64, 48))

    def test_every_frame_lasts_until_the_next_one_came(self):
        # a gap where frames were lost, and a long stall
        times = [5.0, 5.04, 5.08, 5.38, 5.42, 6.42]
        self.write(times)
        mov = read_mov(self.path)
        expected = [round(0.04 * TIME_SCALE), round(0.04 * TIME_SCALE), round(0.30 * TIME_SCALE),
                    round(0.04 * TIME_SCALE), round(1.0 * TIME_SCALE)]
        for got, want in zip(mov['durations'], expected):
            self.assertAlmostEqual(got, want, delta=2)
        self.assertEqual(len(mov['durations']), len(times))
        self.assertEqual(mov['duration'], sum(mov['durations']))
        self.assertEqual(mov['timescale'], TIME_SCALE)

    def test_the_last_frame_lasts_as_long_as_usual(self):
        self.write([0.0, 0.04, 0.08, 0.12, 0.16])
        durations = read_mov(self.path)['durations']
        self.assertAlmostEqual(durations[-1], 0.04 * TIME_SCALE, delta=2)

    def test_a_single_frame_lasts_a_tenth_of_a_second(self):
        self.write([3.0])
        self.assertEqual(read_mov(self.path)['durations'], [TIME_SCALE // 10])

    def test_rotation_is_a_flag_and_the_frames_are_not_changed(self):
        frames = self.write([0.0, 0.04], rotated=False, width=1280, height=720)
        self.assertEqual(read_mov(self.path)['matrix'], IDENTITY)
        frames_rotated = self.write([0.0, 0.04], rotated=True, width=1280, height=720)
        mov = read_mov(self.path)
        self.assertEqual(mov['frames'], frames_rotated)
        self.assertEqual(frames, frames_rotated)
        # half a turn: minus one on the diagonal, and moved back into the picture
        self.assertEqual(mov['matrix'], (0xFFFF0000, 0, 0, 0, 0xFFFF0000, 0, 1280 << 16, 720 << 16, 0x40000000))
        self.assertEqual(mov['track_size'], (1280, 720))

    def test_the_atoms_add_up_to_the_file(self):
        self.write([0.0, 0.04, 0.08])
        data = read_file(self.path)
        kinds = [kind for kind, _ in atoms(data)]       # raises if a size is wrong
        self.assertEqual(kinds, [b'ftyp', b'mdat', b'moov'])
        mdat = dict(atoms(data))[b'mdat']
        self.assertEqual(len(mdat), 100 + 101 + 102)

    def test_no_frames_is_a_valid_file_without_an_index(self):
        writer = MjpegMovWriter(self.path, 64, 48)
        writer.close()
        self.assertEqual(read_mov(self.path)['kinds'], [b'ftyp', b'mdat'])

    def test_the_size_estimate_is_not_less_than_the_file(self):
        writer = MjpegMovWriter(self.path, 64, 48)
        for n in range(20):
            writer.add_frame(jpeg(500), n * 0.04)
        expected = writer.size()
        writer.close()
        self.assertGreaterEqual(expected, os.path.getsize(self.path))


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'rec.mov')

    def tearDown(self):
        self.dir.cleanup()

    def test_records_the_frames_with_their_time(self):
        recorder = CameraRecorder(self.path)
        frames = [jpeg(500 + n, n) for n in range(12)]
        for n, frame in enumerate(frames):
            self.assertTrue(recorder.add(frame, (640, 360), 100 + n))
            time.sleep(0.2 if n == 5 else 0.03)           # a stall after the sixth frame
        result = recorder.stop()
        self.assertEqual((result.path, result.frames, result.reason), (self.path, 12, ''))
        mov = read_mov(self.path)
        self.assertEqual(mov['frames'], frames)           # all of them, as they came, and nothing added
        self.assertEqual(mov['entry_size'], (640, 360))
        self.assertGreater(mov['durations'][5], 4 * mov['durations'][2])      # the stall is a gap
        self.assertAlmostEqual(sum(mov['durations'][:-1]) / TIME_SCALE, result.seconds, delta=0.05)

    def test_the_times_are_also_in_a_csv_file(self):
        recorder = CameraRecorder(self.path)
        for number in (7, 8, 11, 12):                     # frames 9 and 10 did not come
            recorder.add(jpeg(300 + number), (64, 48), number)
            time.sleep(0.02)
        recorder.add(jpeg(300), (64, 48))                 # a frame without a number
        recorder.stop()
        self.assertEqual(timing_path(self.path), os.path.join(self.dir.name, 'rec.csv'))
        with open(timing_path(self.path), newline='') as file:
            rows = list(csv.reader(file))
        self.assertEqual(rows[0], ['frame', 'seconds', 'deck_frame_number', 'jpeg_bytes'])
        self.assertEqual([row[0] for row in rows[1:]], ['0', '1', '2', '3', '4'])
        self.assertEqual([row[2] for row in rows[1:]], ['7', '8', '11', '12', ''])
        self.assertEqual(rows[1][1], '0.000000')
        seconds = [float(row[1]) for row in rows[1:]]
        self.assertEqual(seconds, sorted(seconds))
        self.assertEqual([int(row[3]) for row in rows[1:3]], [307, 308])

    def test_rotated_is_a_flag_of_the_file(self):
        recorder = CameraRecorder(self.path, rotated=True)
        recorder.add(jpeg(300), (64, 48))
        recorder.stop()
        self.assertEqual(read_mov(self.path)['frames'], [jpeg(300)])
        self.assertEqual(read_mov(self.path)['matrix'][0], 0xFFFF0000)

    def test_nothing_recorded_leaves_no_file(self):
        result = CameraRecorder(self.path).stop()
        self.assertEqual((result.path, result.frames), (None, 0))
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(timing_path(self.path)))

    def test_it_ends_itself_when_the_size_changes(self):
        finished = []
        done = threading.Event()
        recorder = CameraRecorder(self.path, on_finished=lambda r: (finished.append(r), done.set()))
        recorder.add(jpeg(300), (640, 360))
        recorder.add(jpeg(300), (640, 360))
        recorder.add(jpeg(300), (320, 180))
        self.assertTrue(done.wait(3))
        self.assertEqual((finished[0].frames, finished[0].path), (2, self.path))
        self.assertIn('size', finished[0].reason)
        self.assertEqual(len(read_mov(self.path)['frames']), 2)
        self.assertFalse(recorder.add(jpeg(300), (320, 180)))        # it has ended
        self.assertEqual(recorder.stop().frames, 2)

    def test_stop_does_not_call_on_finished(self):
        finished = []
        recorder = CameraRecorder(self.path, on_finished=finished.append)
        recorder.add(jpeg(300), (64, 48))
        recorder.stop()
        time.sleep(0.1)
        self.assertEqual(finished, [])

    def test_frames_are_dropped_and_counted_when_the_writer_is_too_slow(self):
        gate = threading.Event()
        original = MjpegMovWriter.add_frame

        def slow(writer, data, seconds):
            gate.wait(5)
            original(writer, data, seconds)

        with mock.patch.object(MjpegMovWriter, 'add_frame', slow):
            recorder = CameraRecorder(self.path)
            accepted = sum(recorder.add(jpeg(300), (64, 48)) for _ in range(camera_recorder.QUEUE_SIZE + 20))
            gate.set()
            result = recorder.stop()
        self.assertEqual(result.frames + result.dropped, camera_recorder.QUEUE_SIZE + 20)
        self.assertGreater(result.dropped, 0)
        self.assertLessEqual(accepted, camera_recorder.QUEUE_SIZE + 1)

    def test_a_file_that_cannot_be_written(self):
        finished = threading.Event()
        with self.assertLogs(camera_recorder.logger, 'ERROR'):
            recorder = CameraRecorder(os.path.join(self.dir.name, 'missing', 'rec.mov'),
                                      on_finished=lambda result: finished.set())
            recorder.add(jpeg(300), (64, 48))
            self.assertTrue(finished.wait(3))
        self.assertIn('could not be written', recorder.stop().reason)


class RecordingPathTest(unittest.TestCase):
    def test_names_count_up_per_day(self):
        with tempfile.TemporaryDirectory() as directory:
            when = time.strptime('2026-11-26 12:00:00', '%Y-%m-%d %H:%M:%S')
            first = next_recording_path(os.path.join(directory, 'new', 'folder'), when)
            self.assertTrue(first.endswith('rec261126_1.mov'))
            self.assertTrue(os.path.isdir(os.path.dirname(first)))
            open(first, 'w').close()
            self.assertTrue(next_recording_path(os.path.dirname(first), when).endswith('rec261126_2.mov'))
            other_day = time.strptime('2026-11-27 12:00:00', '%Y-%m-%d %H:%M:%S')
            self.assertTrue(next_recording_path(os.path.dirname(first), other_day).endswith('rec261127_1.mov'))


if __name__ == '__main__':
    unittest.main()
