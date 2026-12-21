"""Fast tests of the pure-Python helpers (no ffmpeg needed)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import snapreconstruct as sr  # noqa: E402


def row(f, ts):
    return dict(f=f, ts=ts)


class ClusterTest(unittest.TestCase):
    def names(self, clusters):
        return [[r['f'] for r in c] for c in clusters]

    def test_groups_within_gap(self):
        rows = [row('2026-03-14_b.mp4', 1000), row('2026-03-14_a.mp4', 1003),
                row('2026-03-14_c.mp4', 1000 + 3 + sr.CLUSTER_GAP_S)]
        self.assertEqual(self.names(sr.cluster(rows)),
                         [['2026-03-14_b.mp4', '2026-03-14_a.mp4',
                           '2026-03-14_c.mp4']])

    def test_splits_on_gap_larger_than_threshold(self):
        rows = [row('2026-03-14_a.mp4', 1000),
                row('2026-03-14_b.mp4', 1000 + sr.CLUSTER_GAP_S + 0.5)]
        self.assertEqual(len(sr.cluster(rows)), 2)

    def test_gap_is_measured_from_previous_member(self):
        # chained 4s steps stay together even though first-to-last is 12s
        rows = [row(f'2026-03-14_{i}.mp4', 1000 + 4 * i) for i in range(4)]
        self.assertEqual(len(sr.cluster(rows)), 1)

    def test_different_date_prefix_never_clusters(self):
        rows = [row('2026-03-14_a.mp4', 1000), row('2026-03-15_a.mp4', 1001)]
        self.assertEqual(len(sr.cluster(rows)), 2)

    def test_missing_creation_time_stays_alone(self):
        rows = [row('2026-03-14_a.mp4', 0), row('2026-03-14_b.mp4', 0)]
        self.assertEqual(len(sr.cluster(rows)), 2)

    def test_same_timestamp_sorted_by_name(self):
        rows = [row('2026-03-14_b.mp4', 1000), row('2026-03-14_a.mp4', 1000)]
        self.assertEqual(self.names(sr.cluster(rows)),
                         [['2026-03-14_a.mp4', '2026-03-14_b.mp4']])


class FrameDistTest(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(sr.frame_dist(b'\x10' * 16, b'\x10' * 16), 0)

    def test_mean_abs_diff(self):
        self.assertEqual(sr.frame_dist(bytes([0, 10, 20, 30]),
                                       bytes([10, 10, 0, 30])), 7.5)

    def test_missing_or_mismatched_is_max(self):
        self.assertEqual(sr.frame_dist(b'', b'\x00'), 255.0)
        self.assertEqual(sr.frame_dist(b'\x00\x00', b'\x00'), 255.0)


class SenderTest(unittest.TestCase):
    def test_nearest_event_within_window(self):
        events = [(1000.0, 'alice'), (5000.0, 'bob')]
        self.assertEqual(sr.sender_for(1030, events), 'alice')
        self.assertEqual(sr.sender_for(4990, events), 'bob')

    def test_outside_window_is_unknown(self):
        events = [(1000.0, 'alice')]
        self.assertEqual(
            sr.sender_for(1000 + sr.SENDER_MATCH_MAX_S + 1, events), 'unknown')
        self.assertEqual(sr.sender_for(1000, []), 'unknown')

    def test_load_sender_events_filters_media_types(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'json'))
            with open(os.path.join(d, 'json', 'snap_history.json'), 'w') as fh:
                json.dump({'x': [
                    {'From': 'alice', 'Media Type': 'VIDEO',
                     'Created(microseconds)': 2_000_000},
                    {'From': 'bob', 'Media Type': 'IMAGE',
                     'Created(microseconds)': 1_000_000}]}, fh)
            with open(os.path.join(d, 'json', 'chat_history.json'), 'w') as fh:
                json.dump({'y': [
                    {'From': 'carol', 'Media Type': 'MEDIA',
                     'Created(microseconds)': 1_000_000}]}, fh)
            self.assertEqual(sr.load_sender_events(d),
                             [(1000.0, 'carol'), (2000.0, 'alice')])


class PathTest(unittest.TestCase):
    def test_name_allocator_suffixes_within_a_run(self):
        names = sr.NameAllocator()
        self.assertEqual(names.take('v.mp4'), 'v.mp4')
        self.assertEqual(names.take('v.mp4'), 'v_2.mp4')
        self.assertEqual(names.take('V.mp4'), 'V_3.mp4')  # case-insensitive FS
        self.assertEqual(names.take('w.mp4'), 'w.mp4')

    def test_name_allocator_ignores_files_from_earlier_runs(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, 'v.mp4'), 'w').close()
            # a rerun reuses the same name instead of making v_2.mp4
            self.assertEqual(sr.NameAllocator().take('v.mp4'), 'v.mp4')

    def test_resolve_export_dir(self):
        with tempfile.TemporaryDirectory() as d:
            export = os.path.join(d, 'mydata')
            os.makedirs(os.path.join(export, 'chat_media'))
            self.assertEqual(sr.resolve_export_dir(export), export)
            self.assertEqual(
                sr.resolve_export_dir(os.path.join(export, 'chat_media')), export)
            self.assertEqual(sr.resolve_export_dir(d), export)
            self.assertIsNone(
                sr.resolve_export_dir(os.path.join(export, 'chat_media', 'x')))


if __name__ == '__main__':
    unittest.main()
