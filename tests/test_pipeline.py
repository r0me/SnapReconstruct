"""End-to-end tests on a synthetic export generated with ffmpeg.

The export contains:
  * a 3-part split video (h264) sent in the same burst as two unrelated
    single clips, with file names whose alphabetical order is NOT the
    playback order;
  * a 2-part split video whose first part is h264 and second part HEVC;
  * a clip 20s after the burst (must not join it) and a lone clip on
    another day.
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import snapreconstruct as sr  # noqa: E402
from tests import synth  # noqa: E402

BURST_CT = '2026-03-14T12:00:00.000000Z'
MIXED_CT = '2026-03-14T15:30:00.000000Z'

# playback order; alphabetical order is a, b, c
SPLIT = ['2026-03-14_c.mp4', '2026-03-14_a.mp4', '2026-03-14_b.mp4']
BURST_SINGLES = ['2026-03-14_x1.mp4', '2026-03-14_x2.mp4']
MIXED = ['2026-03-14_m2.mp4', '2026-03-14_m1.mp4']  # h264 then hevc
LATE = '2026-03-14_late.mp4'
LONE = '2026-03-15_lone.mp4'


def epoch(ct):
    return datetime.datetime.fromisoformat(ct.replace('Z', '+00:00')).timestamp()


@unittest.skipUnless(synth.have_ffmpeg(), 'ffmpeg/ffprobe not on PATH')
class SyntheticExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='snaptest_')
        cls.export = os.path.join(cls._tmp.name, 'export')
        cls.media = os.path.join(cls.export, 'chat_media')
        os.makedirs(cls.media)
        synth.make_split_video(cls.media, SPLIT, synth.RAMP_A, BURST_CT)
        synth.make_single(cls.media, BURST_SINGLES[0], synth.TESTSRC,
                          '2026-03-14T12:00:01.000000Z')
        synth.make_single(cls.media, BURST_SINGLES[1], synth.BARS,
                          '2026-03-14T12:00:02.000000Z')
        synth.make_split_video(cls.media, MIXED, synth.RAMP_B, MIXED_CT,
                               codecs=['h264', 'hevc'])
        synth.make_single(cls.media, LATE, synth.TESTSRC,
                          '2026-03-14T12:00:20.000000Z')
        synth.make_single(cls.media, LONE, synth.BARS,
                          '2026-03-15T09:00:00.000000Z')
        synth.write_history(cls.export, [(epoch(BURST_CT) + 1, 'alice'),
                                         (epoch(MIXED_CT), 'bob')])
        cls.rows = sr.probe_videos(cls.media)
        cls.by_name = {r['f']: r for r in cls.rows}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def chains(self):
        cache = tempfile.mkdtemp(dir=self._tmp.name)
        multi = [c for c in sr.cluster(self.rows) if len(c) > 1]
        return sr.build_chains(multi, self.media, cache)

    # --- probing ---------------------------------------------------------

    def test_probe_reads_metadata(self):
        self.assertEqual(len(self.rows), 9)
        r = self.by_name[SPLIT[0]]
        self.assertEqual(r['res'], synth.SIZE)
        self.assertEqual(r['vcodec'], 'h264')
        self.assertTrue(r['audio'])
        self.assertAlmostEqual(r['dur'], synth.SEG_S, delta=0.1)
        self.assertEqual(r['ts'], epoch(BURST_CT))
        self.assertEqual(self.by_name[MIXED[1]]['vcodec'], 'hevc')

    # --- clustering ------------------------------------------------------

    def test_clustering(self):
        clusters = sorted(sorted(r['f'] for r in c)
                          for c in sr.cluster(self.rows))
        self.assertEqual(clusters, sorted([
            sorted(SPLIT + BURST_SINGLES), sorted(MIXED), [LATE], [LONE]]))

    # --- frame matching --------------------------------------------------

    def test_boundary_frames_match_only_true_neighbours(self):
        cache = tempfile.mkdtemp(dir=self._tmp.name)
        fr = {f: sr.boundary_frames(self.media, f, cache)
              for f in SPLIT + BURST_SINGLES}
        for a, b in zip(SPLIT, SPLIT[1:]):
            self.assertLess(sr.frame_dist(fr[a][1], fr[b][0]),
                            sr.FRAME_MATCH_MAX, f'{a} -> {b}')
        for a in SPLIT + BURST_SINGLES:
            for b in SPLIT + BURST_SINGLES:
                if a == b or (a in SPLIT and b in SPLIT
                              and SPLIT.index(b) == SPLIT.index(a) + 1):
                    continue
                self.assertGreater(sr.frame_dist(fr[a][1], fr[b][0]),
                                   sr.FRAME_MATCH_MAX, f'{a} -> {b}')

    def test_chains_follow_playback_order_not_names(self):
        chains, _ = self.chains()
        got = sorted([x['f'] for x in ch] for ch in chains)
        self.assertEqual(got, sorted([SPLIT, MIXED]))

    def test_burst_members_kept_separate(self):
        _, standalone = self.chains()
        self.assertEqual(sorted(standalone), BURST_SINGLES)

    # --- merging ---------------------------------------------------------

    def merge(self, names):
        chain = [self.by_name[n] for n in names]
        out = os.path.join(tempfile.mkdtemp(dir=self._tmp.name), 'out.mp4')
        work = tempfile.mkdtemp(dir=self._tmp.name)
        err = sr.merge_chain(chain, self.media, out, chain[0]['ct'],
                             chain[0]['mtime'], work)
        self.assertIsNone(err)
        return sr.ffprobe(out)

    def streams(self, probe, kind):
        return [s for s in probe['streams'] if s['codec_type'] == kind]

    def test_merge_same_codec_is_stream_copy(self):
        d = self.merge(SPLIT)
        self.assertAlmostEqual(float(d['format']['duration']),
                               len(SPLIT) * synth.SEG_S, delta=0.3)
        self.assertEqual(self.streams(d, 'video')[0]['codec_name'], 'h264')
        self.assertEqual(len(self.streams(d, 'audio')), 1)
        self.assertTrue(d['format']['tags']['creation_time']
                        .startswith('2026-03-14T12:00:00'))

    def test_merge_mixed_h264_hevc_reencodes(self):
        d = self.merge(MIXED)
        self.assertAlmostEqual(float(d['format']['duration']),
                               len(MIXED) * synth.SEG_S, delta=0.3)
        self.assertEqual(self.streams(d, 'video')[0]['codec_name'], 'h264')
        self.assertEqual(len(self.streams(d, 'audio')), 1)

    def merge_partial_audio(self, codecs):
        media = tempfile.mkdtemp(dir=self._tmp.name)
        names = [f'p{i}.mp4' for i in range(len(codecs))]
        audios = [i != 0 for i in range(len(codecs))]  # first part is silent
        synth.make_split_video(media, names, synth.RAMP_A, BURST_CT,
                               codecs=codecs, audios=audios)
        rows = {r['f']: r for r in sr.probe_videos(media)}
        chain = [rows[n] for n in names]
        out = os.path.join(media, 'out.mp4')
        err = sr.merge_chain(chain, media, out, chain[0]['ct'],
                             chain[0]['mtime'], tempfile.mkdtemp(dir=self._tmp.name))
        self.assertIsNone(err)
        d = sr.ffprobe(out)
        self.assertAlmostEqual(float(d['format']['duration']),
                               len(names) * synth.SEG_S, delta=0.3)
        audio = self.streams(d, 'audio')
        self.assertEqual(len(audio), 1)
        self.assertAlmostEqual(float(audio[0]['duration']),
                               len(names) * synth.SEG_S, delta=0.3)

    def test_merge_keeps_audio_when_a_part_is_silent(self):
        self.merge_partial_audio(['h264', 'h264', 'h264'])

    def test_merge_mixed_codec_keeps_audio_when_a_part_is_silent(self):
        self.merge_partial_audio(['h264', 'hevc'])

    def test_merge_failure_returns_error_and_writes_nothing(self):
        chain = [self.by_name[n] for n in SPLIT]
        out = os.path.join(tempfile.mkdtemp(dir=self._tmp.name), 'out.mp4')
        err = sr.merge_chain(chain, os.path.join(self._tmp.name, 'missing'), out,
                             chain[0]['ct'], chain[0]['mtime'],
                             tempfile.mkdtemp(dir=self._tmp.name))
        self.assertTrue(err)
        self.assertFalse(os.path.exists(out))

    # --- whole CLI -------------------------------------------------------

    def test_cli_rerun_does_not_duplicate(self):
        out = os.path.join(self._tmp.name, 'rerun_out')
        for _ in range(2):
            p = subprocess.run(
                [sys.executable, os.path.join(ROOT, 'snapreconstruct.py'),
                 self.export, '-o', out],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
                timeout=300)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with open(os.path.join(out, 'merge_report.json')) as fh:
            report = json.load(fh)
        expected = {r['output'] for r in report['merged'] + report['singles']}
        expected.add('merge_report.json')
        self.assertEqual(set(os.listdir(out)), expected)

    def test_cli_end_to_end(self):
        out = os.path.join(self._tmp.name, 'cli_out')
        p = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'snapreconstruct.py'),
             self.export, '-o', out],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with open(os.path.join(out, 'merge_report.json')) as fh:
            report = json.load(fh)
        self.assertEqual(report['errors'], [])
        merged = {r['output']: r for r in report['merged']}
        self.assertEqual(sorted(merged), [
            '2026-03-14_12-00-00_alice_3parts.mp4',
            '2026-03-14_15-30-00_bob_2parts.mp4'])
        self.assertEqual(merged['2026-03-14_12-00-00_alice_3parts.mp4']['parts'],
                         SPLIT)
        self.assertEqual(merged['2026-03-14_15-30-00_bob_2parts.mp4']['parts'],
                         MIXED)
        self.assertEqual(sorted(report['standalone_in_bursts']), BURST_SINGLES)
        singles = sorted(p for r in report['singles'] for p in r['parts'])
        self.assertEqual(singles, sorted(BURST_SINGLES + [LATE, LONE]))
        for r in report['merged'] + report['singles']:
            self.assertTrue(os.path.exists(os.path.join(out, r['output'])),
                            r['output'])


if __name__ == '__main__':
    unittest.main()
