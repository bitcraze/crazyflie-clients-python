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
from cfclient.ui.widgets.link_health import breakdown_html, indicator_text, percent  # noqa: E402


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
        self.assertEqual([drop_quality(d) for d in (0, 0.019, 0.02, 0.099, 0.1, None)],
                         ['good', 'good', 'medium', 'medium', 'bad', None])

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

    def test_the_indicator(self):
        summary = self.summary((0, deck(0), stream(0)), (10, deck(300, sent=291), stream(291)))
        self.assertEqual(indicator_text(-58, summary), '-58 dBm · 3% dropped')
        self.assertEqual(indicator_text(-58, None), '-58 dBm')
        self.assertEqual(indicator_text(None, summary), '3% dropped')
        self.assertEqual(indicator_text(None, None), '-- dBm')

    def test_the_breakdown_says_where_the_frames_went_and_what_helps(self):
        summary = self.summary((0, deck(0), stream(0)),
                               (10, deck(300, link_stalled=30, sent=264), stream(264)))
        html = breakdown_html(summary, -58, True)
        for text in ('Made by the camera deck', 'Skipped on the deck', 'Dropped: Wifi stalled', 'Lost on the way',
                     'Shown', '26.4 fps', 'Move closer to the router', '-58 dBm (good)'):
            self.assertIn(text, html)
        self.assertNotIn('out of memory', html)          # reasons that did not happen are left out

    def test_the_breakdown_of_frames_lost_on_the_way_says_how_many_packets(self):
        summary = self.summary((0, deck(0), stream(0)),
                               (6, deck(186, sent=183), stream(73, lost=67, packets=3000, missing=60)))
        html = breakdown_html(summary, -45, True)
        self.assertIn('2% of the packets do not arrive, and a frame needs all of its 22 packets', html)
        self.assertIn('cable', html)

    def test_the_breakdown_before_and_without_the_stream(self):
        self.assertIn('Start the stream', breakdown_html(None, -50, False))
        self.assertIn('Measuring', breakdown_html(None, -50, True))
        self.assertIn('Network of the camera deck', breakdown_html(None, None, False, own_network=True))

    def test_the_breakdown_of_a_firmware_without_counters(self):
        summary = self.summary((0, None, stream(0)), (10, None, stream(270, lost=30)))
        html = breakdown_html(summary, None, True)
        self.assertIn('does not tell what happens to the frames on the deck', html)
        self.assertNotIn('Made by the camera deck', html)


if __name__ == '__main__':
    unittest.main()
