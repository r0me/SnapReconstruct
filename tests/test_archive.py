"""End-to-end tests for snaparchiverecon.py (SnapXO + full-length videos).

Skipped unless requirements-archive.txt is installed. The export contains:
  * a 3-part chat video whose parts are not in alphabetical order, with exact
    copies of all parts because it was sent to a second person as well;
  * an unrelated chat clip from the same burst and a chat photo;
  * a 2-part memory with a different overlay on each part.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import snapreconstruct as sr  # noqa: E402
from tests import synth  # noqa: E402

try:
    import snapxo  # noqa: F401
    HAVE_SNAPXO = True
except ImportError:
    HAVE_SNAPXO = False

CT = '2026-03-14T12:00:00.000000Z'
DAY = '2026-03-14_'
IDS = ['b~c', 'b~a', 'b~b']                 # playback order
COPY_IDS = ['b~z3', 'b~z1', 'b~z2']         # the same three, sent to bob
UUIDS = ['bbbbbbbb-0000-0000-0000-000000000001', 'aaaaaaaa-0000-0000-0000-000000000002']
FULL_S = 3 * synth.SEG_S


def build_export(root):
    from PIL import Image
    chat, memories, js = (os.path.join(root, d) for d in ('chat_media', 'memories', 'json'))
    for d in (chat, memories, js):
        os.makedirs(d)
    synth.make_split_video(chat, [f'{DAY}{i}.mp4' for i in IDS], synth.RAMP_A, CT)
    for original, copy in zip(IDS, COPY_IDS):
        shutil.copy2(os.path.join(chat, f'{DAY}{original}.mp4'),
                     os.path.join(chat, f'{DAY}{copy}.mp4'))
    synth.make_single(chat, f'{DAY}b~x.mp4', synth.TESTSRC, '2026-03-14T12:00:01.000000Z')
    Image.new('RGB', (64, 64), 'red').save(os.path.join(chat, f'{DAY}b~photo.jpg'))

    synth.make_split_video(memories, [f'2026-04-01_{u}-main.mp4' for u in UUIDS],
                           synth.RAMP_B, '2026-04-01T12:00:00.000000Z')
    for uuid, box in zip(UUIDS, [(0, 0, 60, 60), (120, 0, 180, 60)]):
        overlay = Image.new('RGBA', (180, 320), (0, 0, 0, 0))
        overlay.paste((255, 0, 0, 255), box)
        overlay.save(os.path.join(memories, f'2026-04-01_{uuid}-overlay.png'))

    def message(who, ids, minute):
        return {'From': who, 'IsSender': who == 'me', 'Media Type': 'MEDIA', 'Content': '',
                'Created': f'2026-03-14 12:0{minute}:00 UTC', 'Media IDs': ' | '.join(ids),
                'Created(microseconds)': 1773489600000 + minute * 60000}
    data = {
        'account': {'Basic Information': {'Username': 'me'}},
        'chat_history': {'alice': [message('me', IDS, 0), message('alice', ['b~x'], 1)],
                         'bob': [message('me', COPY_IDS, 2)]},
        'memories_history': {'Saved Media': []},
    }
    for name, content in data.items():
        with open(os.path.join(js, name + '.json'), 'w') as fh:
            json.dump(content, fh)


def snapshot(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            with open(os.path.join(d, f), 'rb') as fh:
                out[os.path.relpath(os.path.join(d, f), root)] = hashlib.md5(fh.read()).hexdigest()
    return out


def run(*args, ok=True):
    p = subprocess.run([sys.executable, os.path.join(ROOT, 'snaparchiverecon.py'), *map(str, args)],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env={**os.environ, 'COLUMNS': '200', 'PYTHONIOENCODING': 'utf-8'})
    if ok and p.returncode:
        raise AssertionError(f'{args} failed:\n{p.stdout}\n{p.stderr}')
    return p


def manifest(archive):
    with open(os.path.join(archive, '_meta', 'manifest.json'), encoding='utf-8') as fh:
        return json.load(fh)['files']


def app_chats(archive):
    with open(os.path.join(archive, '_meta', 'app-chats.js'), encoding='utf-8') as fh:
        return fh.read()


def duration(path):
    return float(sr.ffprobe(path)['format']['duration'])


@unittest.skipUnless(HAVE_SNAPXO and synth.have_ffmpeg(), 'needs snapxo and ffmpeg')
class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='snaptest_')
        cls.tmp = cls._tmp.name
        cls.export = os.path.join(cls.tmp, 'export')
        build_export(cls.export)
        cls.before = snapshot(cls.export)
        cls.archive = os.path.join(cls.tmp, 'archive')
        run('organize', cls.export, '-o', cls.archive, '-y')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def videos(self, archive, source):
        return [e for e in manifest(archive) if e['type'] == 'video' and e['source'] == source]

    def assert_full_chat_video(self, archive):
        full = [e for e in self.videos(archive, 'chat') if 'b~a' in e['media_ids']]
        self.assertEqual(len(full), 1)
        self.assertEqual(sorted(full[0]['media_ids']), sorted(IDS + COPY_IDS))
        path = os.path.join(archive, full[0]['rel'])
        self.assertAlmostEqual(duration(path), FULL_S, delta=0.3)
        return full[0]

    def test_chat_video_is_full_length_once(self):
        entry = self.assert_full_chat_video(self.archive)
        self.assertEqual(len(self.videos(self.archive, 'chat')), 2)  # plus the unrelated clip
        streams = sr.ffprobe(os.path.join(self.archive, entry['rel']))['streams']
        self.assertEqual({s['codec_name'] for s in streams}, {'hevc', 'aac'})

    def test_both_chats_play_the_full_video_once(self):
        rel = self.assert_full_chat_video(self.archive)['rel']
        self.assertEqual(app_chats(self.archive).count(f'<video src=\\"{rel}\\"'), 2)

    def test_memory_keeps_each_overlay_on_its_own_part(self):
        entry, = self.videos(self.archive, 'memories') or self.videos(self.archive, 'memory')
        path = os.path.join(self.archive, entry['rel'])
        self.assertAlmostEqual(duration(path), 2 * synth.SEG_S, delta=0.3)

        def red(at, x):
            r, g, b = subprocess.run(
                ['ffmpeg', '-v', 'error', '-ss', str(at), '-i', path, '-frames:v', '1', '-vf',
                 f'crop=2:2:{x}:30,scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                capture_output=True, check=True).stdout
            return r > 180 and g < 90 and b < 90
        self.assertEqual([red(1, 30), red(1, 150), red(3, 30), red(3, 150)],
                         [True, False, False, True])
        self.assertFalse(os.path.exists(os.path.join(self.archive, '_overlays')))

    def test_export_is_untouched(self):
        self.assertEqual(snapshot(self.export), self.before)

    def test_report_lists_segments_in_playback_order(self):
        with open(os.path.join(self.archive, '_meta', 'full_length_videos.json')) as fh:
            report = json.load(fh)
        self.assertEqual(report['errors'], [])
        parts = {v['source']: v['parts'] for v in report['videos']}
        self.assertEqual(parts['chat'], [f'{DAY}{i}.mp4' for i in IDS])
        self.assertEqual(parts['memories'], [f'2026-04-01_{u}-main.mp4' for u in UUIDS])

    def test_zip_input_gives_the_same_archive(self):
        path = os.path.join(self.tmp, 'mydata.zip')
        with zipfile.ZipFile(path, 'w') as zf:
            for rel in self.before:
                zf.write(os.path.join(self.export, rel), rel)
        archive = os.path.join(self.tmp, 'from_zip')
        run('organize', path, '-o', archive, '-y')
        self.assert_full_chat_video(archive)
        self.assertEqual([e['rel'] for e in manifest(archive)],
                         [e['rel'] for e in manifest(self.archive)])

    def test_stitch_none_leaves_segments_and_export_alone(self):
        archive = os.path.join(self.tmp, 'plain')
        run('organize', self.export, '-o', archive, '-y', '--no-encode', '--stitch', 'none')
        self.assertEqual(len(self.videos(archive, 'chat')), 4)
        self.assertEqual(snapshot(self.export), self.before)

    def test_dry_run_writes_nothing(self):
        archive = os.path.join(self.tmp, 'dry')
        out = run('organize', self.export, '-o', archive, '--dry-run').stdout
        self.assertIn('Would rebuild 1 full-length videos from 3 segments', out)
        self.assertFalse(os.path.exists(archive))
        self.assertEqual(snapshot(self.export), self.before)

    def test_other_commands_keep_full_videos(self):
        archive = os.path.join(self.tmp, 'later')
        shutil.copytree(self.archive, archive)
        run('info', self.export)
        run('verify', archive, '--hash')
        run('rebuild', archive)
        run('html', archive)
        for fmt in ('xlsx', 'ods', 'csv'):
            run('spreadsheet', archive, '--format', fmt)
        run('docker', archive, '--no-auth')
        rel = self.assert_full_chat_video(archive)['rel']
        self.assertEqual(app_chats(archive).count(f'<video src=\\"{rel}\\"'), 2)

    def test_into_and_merge_do_not_duplicate_full_videos(self):
        archive = os.path.join(self.tmp, 'grown')
        shutil.copytree(self.archive, archive)
        run('organize', self.export, '--into', archive, '-y')
        self.assert_full_chat_video(archive)
        self.assertEqual(len(manifest(archive)), len(manifest(self.archive)))
        self.assertTrue(os.path.exists(os.path.join(archive, '_meta', 'full_length_videos.json')))

        merged = os.path.join(self.tmp, 'merged')
        run('merge', self.archive, archive, '-o', merged)
        self.assert_full_chat_video(merged)
        self.assertTrue(os.path.exists(os.path.join(merged, '_meta', 'full_length_videos.json')))


if __name__ == '__main__':
    unittest.main()
