"""End-to-end tests for snaparchiverecon.py on a small synthetic export.

  * alice was sent a 3-part video (parts not in alphabetical order), bob the
    same video, so every part exists twice;
  * carol's 2-part video has Media IDs that match no file, one message per part;
  * dave's photo has no usable ID either, only the day fits;
  * one photo fits no chat at all; one voice message; status and snap entries;
  * a 2-part memory with a different overlay on each part, and a photo memory
    with an overlay and a place.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import xml.dom.minidom
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import snapreconstruct as sr  # noqa: E402
from snaparchive import chats, exif, export, library, outputs, share, view  # noqa: E402
from tests import synth  # noqa: E402

DAY = '2026-03-14_'
CT = '2026-03-14T12:00:00.000000Z'
IDS = ['b~c', 'b~a', 'b~b']                 # playback order
COPIES = ['b~z3', 'b~z1', 'b~z2']           # the same parts, sent to bob
CAROL = ['b~k2', 'b~k1']
UUIDS = ['bbbbbbbb-0000-0000-0000-000000000001', 'aaaaaaaa-0000-0000-0000-000000000002']
PHOTO_ID = 'cccccccc-0000-0000-0000-000000000003'


def epoch(text):
    return export.parse_time(text)


def picture(path, colour, size='64x64', extra=()):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'color={colour}:s={size}',
                    *extra, '-frames:v', '1', path], check=True)


def overlay(path, x):
    """Transparent 180x320 with a red 60x60 square at the top."""
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=black@0:s=180x320,format=rgba',
                    '-f', 'lavfi', '-i', 'color=red:s=60x60', '-filter_complex', f'[0][1]overlay={x}:0:format=rgb',
                    '-frames:v', '1', path], check=True)


def message(who, when, kind='MEDIA', ids=(), text='', **more):
    return dict({'From': who, 'IsSender': who == 'me', 'Media Type': kind, 'Content': text,
                 'Created': when + ' UTC', 'Created(microseconds)': int(epoch(when) * 1000),
                 'Media IDs': ' | '.join(ids)}, **more)


def build_export(root):
    chat, memories, js = (os.path.join(root, d) for d in ('chat_media', 'memories', 'json'))
    for d in (chat, memories, js):
        os.makedirs(d)
    synth.make_split_video(chat, [f'{DAY}{i}.mp4' for i in IDS], synth.RAMP_A, CT)
    for original, copy in zip(IDS, COPIES):
        shutil.copy2(os.path.join(chat, f'{DAY}{original}.mp4'), os.path.join(chat, f'{DAY}{copy}.mp4'))
    synth.make_split_video(chat, [f'{DAY}{i}.mp4' for i in CAROL], synth.RAMP_B, '2026-03-14T15:00:00.000000Z')
    synth.make_single(chat, f'{DAY}b~x.mp4', synth.TESTSRC, '2026-03-14T12:00:01.000000Z')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'sine=duration=2', '-c:a', 'aac',
                    os.path.join(chat, DAY + 'b~voice.mp4')], check=True)
    picture(os.path.join(chat, DAY + 'b~photo.jpg'), 'red')
    os.rename(os.path.join(chat, DAY + 'b~photo.jpg'), os.path.join(chat, DAY + 'b~photo.unknown'))
    picture(os.path.join(chat, '2026-03-20_b~dave.jpg'), 'blue')
    picture(os.path.join(chat, '2026-05-05_b~nobody.jpg'), 'green')

    synth.make_split_video(memories, [f'2026-04-01_{u}-main.mp4' for u in UUIDS], synth.RAMP_B,
                           '2026-04-01T12:00:00.000000Z')
    for u, x in zip(UUIDS, (0, 120)):
        overlay(os.path.join(memories, f'2026-04-01_{u}-overlay.png'), x)
    picture(os.path.join(memories, f'2026-04-02_{PHOTO_ID}-main.jpg'), 'yellow', '180x320')
    overlay(os.path.join(memories, f'2026-04-02_{PHOTO_ID}-overlay.png'), 60)

    data = {
        'account': {'Basic Information': {'Username': 'me', 'Name': 'Me'}},
        'friends': {'Friends': [
            {'Username': 'alice', 'Display Name': 'Alice A', 'Creation Timestamp': '2025-01-05 10:00:00 UTC'},
            {'Username': 'bob', 'Display Name': 'Bob', 'Creation Timestamp': '2025-02-05 10:00:00 UTC'}]},
        'chat_history': {
            'alice': [
                message('alice', '2026-03-14 12:03:00', 'TEXT', text='wow </script><b>nice</b>'),
                message('me', '2026-03-14 12:00:30', ids=IDS),
                message('me', '2026-03-14 11:59:00', 'TEXT', text='look at this'),
                message('alice', '2026-03-14 12:04:00', ids=['b~x']),
                message('alice', '2026-03-14 12:05:00', 'NOTE', ids=['b~voice']),
                message('alice', '2026-03-14 12:06:00', ids=['b~photo']),
                message('alice', '2026-03-14 12:07:00', 'STATUSCALLMISSEDAUDIO')],
            'bob': [message('me', '2026-03-14 12:00:40', ids=COPIES)],
            'carol': [message('carol', '2026-03-14 15:00:05', ids=['gone1']),
                      message('carol', '2026-03-14 15:00:06', ids=['gone2']),
                      message('carol', '2026-03-14 15:01:00', 'TEXT', text='that was me')],
            'dave': [message('dave', '2026-03-20 09:00:00', ids=['gone3'])]},
        'snap_history': {'alice': [message('alice', '2026-03-15 08:00:00', 'IMAGE')]},
        'memories_history': {'Saved Media': [
            {'Date': '2026-04-02 09:30:00 UTC', 'Media Type': 'Image', 'Download Link': f'https://x/?mid={PHOTO_ID}',
             'Location': 'Latitude, Longitude: 48.2, -16.3'}]},
        'location_history': {'Location History': [['2026-04-02 10:00:00 UTC', '48.21 ± 65.0 meters, -16.31 ± 65.0 meters']]},
        'search_history': {'': [{'Date and time': '2026-01-01 10:00:00 UTC', 'Search Term': 'cats'}]},
    }
    for name, content in data.items():
        with open(os.path.join(js, name + '.json'), 'w', encoding='utf-8') as fh:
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
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                       encoding='utf-8', env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    if ok and p.returncode:
        raise AssertionError(f'{args} failed:\n{p.stdout}')
    return p


def duration(path):
    return float(sr.ffprobe(path)['format']['duration'])


@unittest.skipUnless(synth.have_ffmpeg(), 'ffmpeg/ffprobe not on PATH')
class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='snaptest_')
        cls.tmp = cls._tmp.name
        cls.export = os.path.join(cls.tmp, 'export')
        build_export(cls.export)
        cls.before = snapshot(cls.export)
        cls.path = os.path.join(cls.tmp, 'archive')
        cls.output = run('organize', cls.export, '-o', cls.path, '--timezone', 'UTC').stdout
        cls.archive = library.Archive.open(cls.path)
        cls.main, cls.bodies, cls.more = view.collect(cls.archive)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def item(self, ident, archive=None):
        found = [m for m in (archive or self.archive).media
                 if ident in m['ids'] or any(ident in p['name'] for p in m['parts'])]
        self.assertEqual(len(found), 1, ident)
        return found[0]

    def chat(self, user):
        n = next(n for n, c in enumerate(self.main['chats']) if c['user'] == user)
        return self.bodies[n]

    def files(self, rows):
        return [[self.archive.media[n]['file'] for n in r['m']] for r in rows if r.get('m')]

    # --- videos ---

    def test_split_video_is_stored_once_at_full_length(self):
        m = self.item('b~a')
        self.assertEqual([p['name'] for p in m['parts']], [f'{DAY}{i}.mp4' for i in IDS])
        self.assertEqual(sorted(m['ids']), sorted(IDS + COPIES))
        self.assertAlmostEqual(duration(self.archive.file(m)), 3 * synth.SEG_S, delta=.3)
        self.assertEqual(m['file'], 'media/2026/2026-03-14_12-00-30_me.mp4')
        self.assertEqual(m['codec'], 'h264')       # joined without re-encoding

    def test_memory_keeps_each_overlay_on_its_own_part(self):
        m = self.item(UUIDS[0])
        self.assertEqual(len(m['parts']), 2)
        path = self.archive.file(m)
        self.assertAlmostEqual(duration(path), 2 * synth.SEG_S, delta=.3)
        self.assertEqual([self.red(path, at, x) for at, x in ((1, 30), (1, 150), (3, 30), (3, 150))],
                         [True, False, False, True])

    def red(self, path, at, x):
        r, g, b = subprocess.run(
            ['ffmpeg', '-v', 'error', '-ss', str(at), '-i', path, '-frames:v', '1', '-vf',
             f'crop=2:2:{x}:30,scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
            stdout=subprocess.PIPE, check=True).stdout
        return r > 180 and g < 90 and b < 90

    # --- chats ---

    def test_chat_is_in_order_with_media_in_place(self):
        rows = self.chat('alice')
        self.assertEqual([r['t'][11:16] for r in rows[:-1]],
                         ['11:59', '12:00', '12:03', '12:04', '12:05', '12:06', '12:07'])
        self.assertEqual([bool(r.get('m')) for r in rows],
                         [False, True, False, True, True, True, False, False])
        self.assertEqual(rows[1]['m'], [self.archive.media.index(self.item('b~a'))])
        self.assertEqual(rows[6]['x'], 'Missed call')
        self.assertEqual(rows[7]['k'], 'SNAP IMAGE')
        self.assertEqual(rows[2]['w'], 'Alice A')

    def test_second_person_gets_the_same_video(self):
        self.assertEqual(self.files(self.chat('bob')), [[self.item('b~a')['file']]])

    def test_video_without_matching_id_is_placed_by_time_once(self):
        rows = self.chat('carol')
        self.assertEqual(self.files(rows), [[self.item('b~k1')['file']]])
        self.assertEqual(len(rows), 2)             # the message of the second part is gone
        self.assertEqual(rows[0]['g'], 'time')
        self.assertIn('_carol', self.item('b~k1')['file'])

    def test_photo_placed_by_day_and_the_rest_listed(self):
        rows = self.chat('dave')
        self.assertEqual((self.files(rows), rows[0]['g']), ([[self.item('b~dave')['file']]], 'day'))
        self.assertEqual([self.archive.media[n]['ids'] for n in self.main['unplaced']], [['b~nobody']])

    # --- photos, voice, places ---

    def test_photo_memory_has_overlay_date_and_place(self):
        m = self.item(PHOTO_ID)
        self.assertEqual((m['date'], m['time'], m['place']), ('2026-04-02', '09:30:00', [48.2, -16.3]))
        path = self.archive.file(m)
        self.assertTrue(self.red(path, 0, 90))
        with open(path, 'rb') as fh:
            data = fh.read()
        self.assertIn(b'2026:04:02 09:30:00', data)
        self.assertIn(b'Exif\0\0', data[:40])
        self.assertEqual(os.path.getmtime(path), epoch('2026-04-02 09:30:00'))
        self.assertEqual(len(self.main['places']['trail']), 1)

    def test_voice_message_and_unknown_type(self):
        voice = self.item('b~voice')
        self.assertEqual((voice['type'], voice['file'][-4:]), ('audio', '.m4a'))
        self.assertEqual(self.item('b~photo')['file'][-4:], '.jpg')

    def test_everything_else_is_listed(self):
        self.assertIn('Search history', [t['title'] for t in self.more])
        self.assertIn(['Videos', 4], self.main['stats']['tiles'])

    # --- safety ---

    def test_export_is_untouched_and_nothing_is_left_behind(self):
        self.assertEqual(snapshot(self.export), self.before)
        self.assertEqual([n for n in os.listdir(self.archive.data_dir) if n.startswith('work')], [])
        self.assertEqual(self.archive.problems, [])

    def test_message_text_cannot_break_the_single_page(self):
        copy = self.copy('pages')
        run('pages', copy, '--chats-with', 'alice')
        with open(os.path.join(copy, 'pages', 'chat_Alice_A.html'), encoding='utf-8') as fh:
            html = fh.read()
        self.assertEqual(html.count('</script>'), html.count('<script>'))
        self.assertNotIn('that was me', html)

    def copy(self, name):
        path = os.path.join(self.tmp, name)
        shutil.copytree(self.path, path)
        return path

    # --- adding, merging ---

    def test_adding_the_same_export_again_changes_nothing(self):
        copy = self.copy('again')
        path = os.path.join(self.tmp, 'mydata.zip')
        with zipfile.ZipFile(path, 'w') as zf:
            for rel in self.before:
                zf.write(os.path.join(self.export, rel), 'mydata~1/' + rel)
        out = run('organize', path, '-o', copy).stdout
        self.assertIn('0 videos, 0 photos and 0 voice messages added', out)
        again = library.Archive.open(copy)
        self.assertEqual([m['file'] for m in again.media], [m['file'] for m in self.archive.media])
        self.assertEqual(len(again.export_json()['chat_history']['alice']), 7)

    def test_segments_are_replaced_by_the_full_video_later(self):
        path = os.path.join(self.tmp, 'parts')
        run('organize', self.export, '-o', path, '--no-stitch', '--timezone', 'UTC')
        self.assertEqual(sum(m['type'] == 'video' for m in library.Archive.open(path).media), 8)
        run('organize', self.export, '-o', path)
        later = library.Archive.open(path)
        self.assertEqual(sum(m['type'] == 'video' for m in later.media), 4)
        self.assertAlmostEqual(duration(later.file(self.item('b~a', later))), 6, delta=.3)
        self.assertEqual(run('verify', path, '--full').returncode, 0)

    def test_parts_spread_over_two_zips(self):
        paths = [os.path.join(self.tmp, n) for n in ('mydata~7.zip', 'mydata~7-2.zip')]
        for n, path in enumerate(paths):
            with zipfile.ZipFile(path, 'w') as zf:
                for k, rel in enumerate(sorted(self.before)):
                    if k % 2 == n:
                        zf.write(os.path.join(self.export, rel), rel)
        self.assertIn('mydata~7-2.zip belongs to the same export', run('info', paths[0]).stdout)
        path = os.path.join(self.tmp, 'zips')
        run('organize', *paths, '-o', path)
        self.assertEqual(len(library.Archive.open(path).media), len(self.archive.media))

    def test_merge(self):
        first, second = (os.path.join(self.tmp, n) for n in ('m1', 'm2'))
        run('organize', self.export, '-o', first, '--until', '2026-03-31', '--timezone', 'UTC')
        run('organize', self.export, '-o', second, '--no-stitch', '--timezone', 'UTC')
        target = os.path.join(self.tmp, 'merged')
        run('merge', first, second, '-o', target)
        merged = library.Archive.open(target)
        self.assertEqual(len(self.item('b~a', merged)['parts']), 3)
        self.assertEqual(len(merged.media), len(self.archive.media) + 1)   # memory parts stay apart
        self.assertEqual(run('verify', target, '--full').returncode, 0)

    def test_dry_run_writes_nothing(self):
        path = os.path.join(self.tmp, 'dry')
        out = run('organize', self.export, '-o', path, '--dry-run').stdout
        self.assertIn('3 full-length videos would be rebuilt from 7 parts', out)
        self.assertFalse(os.path.exists(path))

    def test_filters_and_h265(self):
        path = os.path.join(self.tmp, 'h265')
        run('organize', self.export, '-o', path, '--types', 'videos', '--media', 'chat', '--h265')
        media = library.Archive.open(path).media
        self.assertEqual({(m['type'], m['source'], m['codec']) for m in media}, {('video', 'chat', 'hevc')})

    def test_refuses_a_folder_with_other_files(self):
        p = run('organize', self.export, '-o', self.export, ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(snapshot(self.export), self.before)

    def test_verify_finds_damage(self):
        copy = self.copy('damaged')
        a = library.Archive.open(copy)
        os.remove(a.file(a.media[0]))
        with open(a.file(a.media[1]), 'r+b') as fh:
            fh.write(b'XX')
        self.assertIn('missing: ', run('verify', copy, ok=False).stdout)
        self.assertIn('changed: ', run('verify', copy, '--full', ok=False).stdout)
        run('verify', copy, '--accept')
        self.assertEqual(run('verify', copy, '--full').returncode, 0)

    # --- other formats ---

    def test_spreadsheets(self):
        copy = self.copy('sheets')
        for fmt in ('xlsx', 'ods', 'csv'):
            run('spreadsheet', copy, '--format', fmt)
        for name in ('statistics.xlsx', 'statistics.ods'):
            with zipfile.ZipFile(os.path.join(copy, 'spreadsheet', name)) as zf:
                for part in zf.namelist():
                    if part.endswith(('.xml', '.rels')):
                        xml.dom.minidom.parseString(zf.read(part))
        with open(os.path.join(copy, 'spreadsheet', 'csv', 'summary.csv'), encoding='utf-8-sig') as fh:
            self.assertIn('Chats,4', fh.read())

    @unittest.skipUnless(outputs.find_browser(), 'no Chrome-family browser')
    def test_pdf(self):
        copy = self.copy('pdfs')
        run('pdf', copy)
        found = sorted(os.path.relpath(os.path.join(d, f), os.path.join(copy, 'pdf')).replace(os.sep, '/')
                       for d, _, fs in os.walk(os.path.join(copy, 'pdf')) for f in fs)
        self.assertEqual(found, ['chats/Alice_A.pdf', 'chats/Bob.pdf', 'chats/carol.pdf', 'chats/dave.pdf',
                                 'media/2026.pdf', 'pictures/2026.pdf', 'stats.pdf'])

    def test_server_password_and_ranges(self):
        server = share.make_server(self.archive, 0, 'secret', only_here=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_address[1]}/'

        def get(path, **headers):
            return urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=10)
        with self.assertRaises(urllib.error.HTTPError) as e:
            get('index.html')
        self.assertEqual(e.exception.code, 401)
        e.exception.close()
        auth = {'Authorization': 'Basic c25hcDpzZWNyZXQ='}      # snap:secret
        m = self.item('b~a')
        with get(m['file'], Range='bytes=10-19', **auth) as r:
            self.assertEqual((r.status, len(r.read())), (206, 10))
            self.assertEqual(r.headers['Content-Range'], f"bytes 10-19/{m['size']}")
        with get('', **auth) as r:
            self.assertIn(b'app.js', r.read())

    def test_docker_files(self):
        copy = library.Archive.open(self.copy('docker'))
        with open(share.write_docker(copy, 8080, 'secret')) as fh:
            self.assertIn('"8080:80"', fh.read())


class UnitTest(unittest.TestCase):
    def test_places(self):
        self.assertEqual(export.parse_place('Latitude, Longitude: -48.5, 16.25'), (-48.5, 16.25))
        self.assertEqual(export.parse_place('48.2 ± 65.0 meters, 16.3 ± 65.0 meters'), (48.2, 16.3))
        for text in ('', 'nowhere', 'Latitude, Longitude: 0.0, 0.0'):
            self.assertIsNone(export.parse_place(text))

    def test_ids_with_replaced_or_missing_characters(self):
        long_id = 'b~EiASFUJVbUVLSDh0dVhHTlRGb2V'
        index = chats.IdIndex([(long_id + '/x+9==', 1), ('b~short', 2)])
        self.assertEqual(index.get(long_id + '_x_9'), 1)       # / + = cannot be in a file name
        self.assertEqual(index.get(long_id), 1)                # cut off
        self.assertEqual(index.get('b~short'), 2)
        self.assertIsNone(index.get('b~shor'))

    def test_merge_json_keeps_both_sides(self):
        old = {'score': 1, 'list': [{'a': 1}, {'a': 2}], 'gone': {'x': 1}}
        new = {'score': 2, 'list': [{'a': 3}, {'a': 2}]}
        self.assertEqual(export.merge_json(old, new),
                         {'score': 2, 'list': [{'a': 3}, {'a': 2}, {'a': 1}], 'gone': {'x': 1}})

    def test_safe_names(self):
        self.assertEqual(chats.safe_name('../a b:c'), 'a_b_c')
        self.assertEqual(chats.safe_name('con'), '_con')
        self.assertEqual(chats.safe_name('💥'), 'unknown')

    def test_exif_is_readable_and_not_added_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'a.jpg')
            with open(path, 'wb') as fh:
                fh.write(b'\xff\xd8\xff\xd9')
            self.assertTrue(exif.add_to_jpeg(path, '2026:04:02 09:30:00', (48.2, -16.3)))
            self.assertFalse(exif.add_to_jpeg(path, '2026:04:02 09:30:00', None))

    def test_page_has_no_outside_addresses(self):
        for name in ('index.html', 'app.css', 'app.js'):
            with open(os.path.join(ROOT, 'snaparchive', name), encoding='utf-8') as fh:
                hosts = set(re.findall(r'https?://([\w.{}-]+)', fh.read()))
            self.assertLessEqual(hosts, {'www.w3.org', 'tile.openstreetmap.org'})

    def test_local_zone_follows_daylight_saving(self):
        try:
            zone = library.Zone('Europe/Oslo')
        except library.ArchiveError:
            self.skipTest('no timezone data here')
        t = datetime.datetime(2026, 7, 1, 12, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(zone.text(t), '2026-07-01 14:00:00')


if __name__ == '__main__':
    unittest.main()
