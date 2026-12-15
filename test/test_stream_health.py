"""
Tests of how well the video gets through (cfclient.utils.stream_health) and of the link indicator's texts
(cfclient.ui.widgets.link_health). Run with: uv run python -m unittest discover test
"""

import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from cfclient.utils.camera_stream import StreamStats  # noqa: E402
from cfclient.utils.stream_health import (DeckCounters, StreamHealth, drop_quality, quality,  # noqa: E402
                                          signal_quality)
from cfclient.ui.widgets.link_health import (ConnectionStatus, details_html, percent, signal_bars,  # noqa: E402
                                             signal_word, video_status)


def stream(frames, lost=0, packets=None, missing=0):
    return StreamStats(frames, lost, 0.0, 0, frames * 40 if packets is None else packets, missing)


def deck(encoded, sent=None, link_stalled=0, no_memory=0, send_error=0, invalid=0):
    sent = encoded - link_stalled - no_memory - send_error - invalid if sent is None else sent
    return DeckCounters(encoded, sent, link_stalled, no_memory, send_error, invalid)


class SummaryTest(unittest.TestCase):
    def health(self, *readings):
        health = StreamHealth()
        for time, counters, stats in readings:
            health.add(time, counters, stats)
        return health.summary()

    def test_nothing_until_two_readings(self):
        self.assertIsNone(StreamHealth().summary())
        self.assertIsNone(self.health((0, deck(100), stream(0))))

    def test_the_last_seconds_follow_what_the_video_does_now(self):
        # A burst of drops, then the video comes whole again
        health = StreamHealth()
        readings = [(0, deck(0), stream(0)), (1, deck(30, link_stalled=30, sent=0), stream(0)),
                    (2, deck(60, link_stalled=60, sent=0), stream(0))]
        readings += [(t, deck(30 * t, link_stalled=60, sent=30 * t - 60), stream(30 * t - 60)) for t in range(3, 8)]
        for reading in readings:
            health.add(*reading)
        self.assertEqual(health.summary(3).dropped, 0)              # the last three seconds are smooth
        self.assertEqual(health.summary(3).seconds, 3)
        self.assertAlmostEqual(health.summary().dropped, 60 / 210)  # the whole window still has the burst

    def test_the_last_seconds_are_the_whole_window_while_it_is_shorter(self):
        health = StreamHealth()
        for reading in ((0, deck(0), stream(0)), (2, deck(60), stream(60))):
            health.add(*reading)
        self.assertEqual(health.summary(3).seconds, 2)

    def test_readings_close_together_say_too_little(self):
        self.assertIsNone(self.health((0, deck(0), stream(0)), (0.2, deck(6), stream(6))))

    def test_all_frames_through(self):
        summary = self.health((0, deck(1000), stream(0)), (10, deck(1300), stream(300)))
        self.assertEqual((summary.encoded, summary.skipped, summary.sent, summary.lost, summary.shown),
                         (300, 0, 300, 0, 300))
        self.assertAlmostEqual(summary.fps, 30.0)
        self.assertEqual(summary.dropped, 0)
        self.assertIsNone(summary.cause)

    def test_frames_lost_on_the_way_with_the_packets_that_did_not_come(self):
        # What was measured on the real deck: almost all sent, less than half shown
        summary = self.health((0, deck(0), stream(0)),
                              (6, deck(186, sent=183), stream(73, lost=67, packets=3000, missing=60)))
        self.assertEqual((summary.skipped, summary.lost, summary.shown), (3, 110, 73))
        self.assertEqual(summary.cause, 'lost')
        self.assertAlmostEqual(summary.packet_loss, 60 / 3060)
        self.assertEqual(summary.packets_per_frame, 22)       # 3060 packets of 140 frames

    def test_the_main_cause_on_the_deck(self):
        summary = self.health((0, deck(0), stream(0)), (10, deck(300, link_stalled=40, sent=250), stream(250)))
        self.assertEqual((summary.link_stalled, summary.skipped), (40, 10))
        self.assertEqual(summary.cause, 'link_stalled')
        summary = self.health((0, deck(0), stream(0)), (10, deck(300, sent=200), stream(200)))
        self.assertEqual(summary.cause, 'skipped')
        summary = self.health((0, deck(0), stream(0)), (10, deck(300, invalid=30), stream(270)))
        self.assertEqual(summary.cause, 'invalid')

    def test_a_few_lost_frames_are_no_cause(self):
        summary = self.health((0, deck(0), stream(0)), (10, deck(300, sent=299), stream(298)))
        self.assertLess(summary.dropped, 0.02)
        self.assertIsNone(summary.cause)

    def test_a_deck_that_restarts_starts_the_summary_again(self):
        health = StreamHealth()
        health.add(0, deck(5000), stream(0))
        health.add(2, deck(5060), stream(60))
        health.add(4, deck(10), stream(120))       # rebooted: its counters start over
        self.assertIsNone(health.summary())
        health.add(6, deck(70), stream(180))
        self.assertEqual(health.summary().encoded, 60)

    def test_a_new_stream_starts_the_summary_again(self):
        health = StreamHealth()
        health.add(0, deck(0), stream(500))
        health.add(2, deck(60), stream(5))
        self.assertIsNone(health.summary())

    def test_only_the_last_seconds_count(self):
        health = StreamHealth(window=10)
        health.add(0, deck(0), stream(0))
        health.add(5, deck(150, link_stalled=150, sent=0), stream(0))    # a bad moment that has passed
        for time in range(6, 21, 2):
            health.add(time, deck(150 + 30 * (time - 5), link_stalled=150, sent=30 * (time - 5)),
                       stream(30 * (time - 5)))
        summary = health.summary()
        self.assertLessEqual(summary.seconds, 12)
        self.assertEqual(summary.link_stalled, 0)
        self.assertIsNone(summary.cause)

    def test_a_firmware_without_counters_still_says_what_came_broken(self):
        summary = self.health((0, None, stream(0)), (10, None, stream(270, lost=30)))
        self.assertIsNone(summary.encoded)
        self.assertEqual((summary.shown, summary.lost), (270, 30))
        self.assertAlmostEqual(summary.dropped, 0.1)
        self.assertEqual(summary.cause, 'lost')

    def test_counters_that_come_or_go_start_again(self):
        health = StreamHealth()
        health.add(0, None, stream(0))
        health.add(2, deck(60), stream(60))
        self.assertIsNone(health.summary())


class QualityTest(unittest.TestCase):
    def test_signal(self):
        self.assertEqual([signal_quality(d) for d in (-45, -60, -61, -75, -76, None)],
                         ['good', 'good', 'medium', 'medium', 'bad', None])

    def test_dropped(self):
        self.assertEqual([drop_quality(d) for d in (0, 0.05, 0.099, 0.1, 0.499, 0.5, None)],
                         ['good', 'good', 'good', 'medium', 'medium', 'bad', None])

    def test_the_worse_of_the_two(self):
        self.assertEqual(quality(-45, 0.5), 'bad')
        self.assertEqual(quality(-80, 0), 'bad')
        self.assertEqual(quality(-65, 0.01), 'medium')
        self.assertEqual(quality(None, 0.01), 'good')
        self.assertEqual(quality(-45, None), 'good')
        self.assertIsNone(quality(None, None))


class TextTest(unittest.TestCase):
    def summary(self, *readings):
        health = StreamHealth()
        for reading in readings:
            health.add(*reading)
        return health.summary()

    def test_percent(self):
        self.assertEqual([percent(s) for s in (0, None, 0.004, 0.026, 0.5)], ['0%', '0%', '<1%', '3%', '50%'])

    def test_the_bars_and_the_word_of_the_signal(self):
        self.assertEqual([signal_bars(d) for d in (-40, -55, -60, -70, -75, -80, None)], [4, 4, 3, 2, 2, 1, None])
        self.assertEqual([signal_word(d) for d in (-45, -70, -80, None)], ['Good', 'Fair', 'Weak', None])

    def test_the_video_says_how_smooth_it_is_and_the_frame_rate(self):
        smooth = self.summary((0, deck(0), stream(0)), (10, deck(300), stream(300)))
        almost = self.summary((0, deck(0), stream(0)), (10, deck(300, sent=279), stream(279)))
        stutter = self.summary((0, deck(0), stream(0)), (10, deck(300, sent=240), stream(240)))
        poor = self.summary((0, deck(0), stream(0)), (10, deck(300, sent=150), stream(150)))
        self.assertEqual(video_status(False, smooth, 29.6), ('good', 'Smooth \u00b7 30 fps'))
        self.assertEqual(video_status(False, almost, 27.9), ('good', 'Smooth \u00b7 28 fps'))     # 7% dropped
        self.assertEqual(video_status(False, stutter, 24), ('medium', 'Some stutter \u00b7 24 fps'))  # 20%
        self.assertEqual(video_status(False, poor, 15), ('bad', 'Poor \u00b7 15 fps'))                # half
        self.assertEqual(video_status(False, None, 12), ('neutral', 'Streaming \u00b7 12 fps'))   # not known yet
        self.assertEqual(video_status(True, smooth, 30), ('bad', 'Video stalled'))

    STREAMING = ConnectionStatus('ok', 'Bitcraze')

    def test_the_details_say_what_is_wrong_and_what_helps_then_the_numbers(self):
        summary = self.summary((0, deck(0), stream(0)),
                               (10, deck(300, link_stalled=30, sent=264), stream(264)))
        html = details_html(self.STREAMING, True, summary=summary, network='Bitcraze', dbm=-58, channel=1)
        for text in ('Some stutter</b>', 'The Wifi of the deck stalls', 'Move closer to the router',
                     'Details, last 10 s', 'Good (-58 dBm)', 'Wifi channel', 'Made by the deck', '300 (30 fps)',
                     'Skipped on the deck', 'Dropped: Wifi stalled', 'Lost on the way', 'Shown', '264 (26.4 fps)'):
            self.assertIn(text, html)
        self.assertLess(html.index('Move closer'), html.index('Details'))     # the advice before the numbers
        self.assertNotIn('out of memory', html)          # reasons that did not happen are left out

    def test_frames_lost_on_the_way_and_the_packets_missing_apart(self):
        summary = self.summary((0, deck(0), stream(0)),
                               (6, deck(186, sent=183), stream(73, lost=67, packets=3000, missing=60)))
        html = details_html(self.STREAMING, True, summary=summary, dbm=-45)
        self.assertIn('Poor video', html)
        self.assertIn('Frames get lost over the Wifi', html)
        self.assertIn('Packets missing', html)                 # the packets have a row of their own
        self.assertNotIn('% of the frames', html)              # and only one kind of share is told

    def test_the_details_of_a_smooth_video(self):
        summary = self.summary((0, deck(0), stream(0)), (10, deck(300), stream(300)))
        html = details_html(self.STREAMING, True, summary=summary, dbm=-45)
        self.assertIn('Smooth video', html)
        self.assertIn('All the frames the camera deck makes arrive', html)

    def test_the_details_before_the_stream_and_while_measuring(self):
        ready = details_html(self.STREAMING, False, network='Bitcraze', dbm=-80, address='192.168.5.17')
        self.assertIn('Connected to "Bitcraze"', ready)
        self.assertIn('The signal is weak', ready)
        self.assertIn('Press Stream', ready)
        self.assertIn('Weak (-80 dBm)', ready)
        self.assertIn('192.168.5.17', ready)
        self.assertIn('Measuring the video', details_html(self.STREAMING, True, dbm=-50))

    def test_the_details_of_the_own_network_of_the_deck(self):
        html = details_html(ConnectionStatus('ok', 'cf-cam \u00b7 no devices'), False, network='cf-cam',
                            own_network=True, clients=0, channel=6)
        self.assertIn('Camera deck network "cf-cam"', html)
        self.assertIn('Join "cf-cam" on this computer', html)
        self.assertIn('Devices joined', html)
        self.assertNotIn('Signal', html)

    def test_the_details_of_a_computer_that_seems_to_be_on_another_network(self):
        html = details_html(self.STREAMING, False, network='Bitcraze_dev', dbm=-50, pc_on_network=False)
        self.assertIn('Connected to "Bitcraze_dev"', html)
        self.assertIn('seems to be on another network', html)
        self.assertIn('join "Bitcraze_dev" on this computer', html)
        self.assertIn('Press Stream', html)                     # it is advice: trying is still the way
        self.assertNotIn('another network', details_html(self.STREAMING, False, network='Bitcraze', dbm=-50))

    def test_a_radio_conflict_comes_first(self):
        summary = self.summary((0, deck(0), stream(0)), (10, deck(300), stream(300)))
        html = details_html(self.STREAMING, True, summary=summary, dbm=-45,
                            radio_overlap=('Wifi channel 3 may disturb the radio link on radio channel 30.',
                                           'Use radio channel 0\u20135 or 39\u201380 instead.'))
        self.assertLess(html.index('Radio conflict'), html.index('Smooth video'))
        self.assertIn('can lose its connection while it flies', html)

    def test_the_details_of_a_firmware_without_counters(self):
        summary = self.summary((0, None, stream(0)), (10, None, stream(270, lost=30)))
        html = details_html(self.STREAMING, True, summary=summary)
        self.assertIn('does not tell what happens to the frames on the deck', html)
        self.assertNotIn('Made by the deck', html)


if __name__ == '__main__':
    unittest.main()
