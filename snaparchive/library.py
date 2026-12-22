"""The archive on disk, and adding an export to it.

    archive/
      index.html            open this
      media/2026/...        every photo, video and voice message
      _data/catalog.json    what each file is and where it came from
      _data/export/*.json   the raw data from Snapchat, merged over all exports
      _data/view/, thumbs/  what index.html loads

Adding is repeatable: files already in the archive are recognised by content
and by name, so running the same export again, or a newer one that overlaps,
only adds what is new. That is also how an interrupted run continues.
"""
import concurrent.futures
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

import snapreconstruct as sr

from . import chats as chats_mod
from . import exif, export

VERSION = 1
SAVE_EVERY_S = 15
THUMB_PX = 360
SAME_PLACE_DEG = 0.002      # about 200 m
H265_ENCODERS = [           # hardware first, each one is tried before it is used
    ('hevc_videotoolbox', ['-q:v', '60']),
    ('hevc_nvenc', ['-cq', '26']),
    ('hevc_qsv', ['-global_quality', '25']),
    ('hevc_amf', ['-qp_i', '24', '-qp_p', '26']),
    ('libx265', ['-crf', '24', '-x265-params', 'log-level=error']),
]


class ArchiveError(Exception):
    pass


# --- small helpers ----------------------------------------------------------

def warn(message):
    print(f'  ! {message}', flush=True)


def file_hash(path):
    h = hashlib.blake2b(digest_size=16)
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, data, **kwargs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, **kwargs)
    os.replace(tmp, path)


def run_ffmpeg(args):
    """Returns an error text or None."""
    try:
        p = subprocess.run([sr.FFMPEG, '-y', '-v', 'error', *args],
                           capture_output=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        return str(e)
    if p.returncode:
        return (p.stderr.decode(errors='replace').strip().splitlines() or ['ffmpeg failed'])[-1]
    return None


class Zone:
    """'local' (this computer's timezone), 'UTC', or a name like Europe/Oslo."""

    def __init__(self, name='local'):
        self.name = name or 'local'
        self.tz = None
        if self.name == 'UTC':
            self.tz = datetime.timezone.utc
        elif self.name != 'local':
            try:
                import zoneinfo
                self.tz = zoneinfo.ZoneInfo(self.name)
            except ImportError:
                raise ArchiveError('Named timezones need Python 3.9 or newer. '
                                   'Use --timezone local or UTC.') from None
            except (KeyError, ValueError, OSError):
                raise ArchiveError(f'Unknown timezone {self.name}. Try one like Europe/Oslo, '
                                   'or local.') from None

    def at(self, t):
        utc = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) \
            + datetime.timedelta(seconds=t)
        return utc.astimezone(self.tz)

    def text(self, t):
        return self.at(t).strftime('%Y-%m-%d %H:%M:%S') if t is not None else ''


# --- the archive ------------------------------------------------------------

class Archive:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.data_dir = os.path.join(self.path, '_data')
        self.catalog_path = os.path.join(self.data_dir, 'catalog.json')
        self.timezone = 'local'
        self.exports = []
        self.problems = []
        self.media = []

    @property
    def exists(self):
        return os.path.isfile(self.catalog_path)

    @classmethod
    def open(cls, path):
        path = os.path.abspath(os.path.expanduser(path))
        if os.path.basename(path) == '_data' or os.path.isfile(path):
            path = os.path.dirname(path)
        archive = cls(path)
        if not archive.exists:
            raise ArchiveError(f'{path} is not an archive made by this program')
        archive.load()
        return archive

    def load(self):
        try:
            with open(self.catalog_path, encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, ValueError) as e:
            raise ArchiveError(f'could not read {self.catalog_path}: {e}') from None
        if data.get('version', 0) > VERSION:
            raise ArchiveError('This archive was made by a newer version of the program')
        self.timezone = data['timezone']
        self.exports = data['exports']
        self.problems = data['problems']
        self.media = data['media']

    def save(self):
        write_json(self.catalog_path, {
            'version': VERSION, 'timezone': self.timezone, 'exports': self.exports,
            'problems': self.problems, 'media': self.media}, indent=0)

    def file(self, item):
        return os.path.join(self.path, *item['file'].split('/'))

    def export_json(self):
        data = {}
        folder = os.path.join(self.data_dir, 'export')
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            if name.endswith('.json'):
                with open(os.path.join(folder, name), encoding='utf-8') as fh:
                    data[name[:-5]] = json.load(fh)
        return data

    def save_export_json(self, data):
        for name, content in data.items():
            write_json(os.path.join(self.data_dir, 'export', name + '.json'), content)

    def sort(self):
        self.media.sort(key=lambda m: (m['date'] or '9999', m['time'], m['file']))

    # --- recognising what is already here ---

    def known(self):
        """Every source file the archive already covers -> its entry."""
        out = {}
        for item in self.media:
            for part in item['parts']:
                out[part['hash']] = item
                out[item['source'] + '/' + part['name']] = item
        return out

    def drop(self, item):
        self.media.remove(item)
        paths = [self.file(item)]
        if item.get('thumb'):
            paths.append(os.path.join(self.path, *item['thumb'].split('/')))
        for path in paths:
            if os.path.exists(path):
                os.remove(path)

    def taken_names(self, folder):
        path = os.path.join(self.path, *folder.split('/'))
        return {n.lower() for n in os.listdir(path)} if os.path.isdir(path) else set()


# --- adding an export -------------------------------------------------------

class Options:
    """Defaults for add_exports; the command line and the window set these."""
    timezone = None             # None = what the archive has, or local
    kinds = export.MEDIA_DIRS
    types = ('photos', 'videos', 'voice')
    since = until = ''
    stitch = True
    overlays = True
    h265 = False
    by_month = False
    dry_run = False


TYPE_OPTION = {'image': 'photos', 'video': 'videos', 'audio': 'voice'}


class Adder:
    def __init__(self, archive, options):
        self.archive = archive
        self.o = options
        self.zone = Zone(archive.timezone)
        self.work = None
        self.taken = {}
        self.counts = {'video': 0, 'image': 0, 'audio': 0, 'full': 0, 'segments': 0,
                       'known': 0, 'copies': 0, 'failed': 0}
        self.last_save = 0
        self.encoder = None

    def run(self, inputs):
        sources = export.find_sources(inputs)
        for path in export.missing_parts(sources):
            warn(f'{os.path.basename(path)} belongs to the same export but was not included')
        listing = list(export.list_media(sources))
        self._check_space(sources, listing)

        sr.phase('Reading your export')
        self.data = export.load_json(sources, warn)
        if self.archive.exists:
            self.data = export.merge_json(self.archive.export_json(), self.data)
        self.chats = chats_mod.Conversations(self.data)
        self.message_of = self.chats.index()
        self.events = self.chats.media_events()
        if not self.data:
            warn('no json folder found, so there will be no chats, names or statistics')

        base = None if self.o.dry_run else self.archive.data_dir
        if base:
            os.makedirs(base, exist_ok=True)
            for name in os.listdir(base):       # left behind by an interrupted run
                if name.startswith('work_'):
                    shutil.rmtree(os.path.join(base, name), ignore_errors=True)
        self.work = tempfile.mkdtemp(prefix='work_', dir=base)
        try:
            if not self.o.dry_run:
                self.archive.save_export_json(self.data)
                self.archive.save()
            self._gather(sources, len(listing))
            items = self._plan()
            if self.o.dry_run:
                return self._count_only(items)
            self._store_all(items)
            self.archive.exports.append({
                'files': [os.path.basename(s) for s in sources],
                'added': datetime.datetime.now().strftime('%Y-%m-%d %H:%M')})
            self.archive.sort()
            self.archive.save()
        finally:
            if not self.o.dry_run and self.archive.media:
                self.archive.save()
            shutil.rmtree(self.work, ignore_errors=True)
        return self.counts

    def _check_space(self, sources, listing):
        zipped = any(os.path.isfile(s) for s in sources)
        need = sum(size for kind, _, size in listing if kind in self.o.kinds) * (2.1 if zipped else 1.1)
        target = tempfile.gettempdir() if self.o.dry_run else self.archive.path
        if self.o.dry_run and not zipped:
            return
        while not os.path.isdir(target):
            target = os.path.dirname(target)
        free = shutil.disk_usage(target).free
        if free < need:
            raise ArchiveError(f'Not enough space on the disk with {target}: about '
                               f'{need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free')

    # --- which files make up which item ---

    def _gather(self, sources, total):
        progress = sr.Progress('collecting files', total)
        export.gather_media(sources, self.o.kinds, self.work, progress, warn)
        progress.close()

    def _plan(self):
        """Work out the items to add: [{'source', 'names', 'copies', ...}]."""
        known = self.archive.known()
        items, self.overlay_of, self.extras = [], {}, []
        files, hashes, self.copies = [], {}, {}
        for kind in self.o.kinds:
            files += [(kind, n) for n in sorted(os.listdir(os.path.join(self.work, kind)))]

        sr.phase('Looking for duplicates')
        progress = sr.Progress('comparing files', len(files))
        first = {}
        by_kind = {kind: [] for kind in self.o.kinds}
        for kind, name in files:
            progress.step(name)
            role = self._role(kind, name)
            if role != 'media':
                self.extras.append((kind, name, role))
                continue
            h = file_hash(os.path.join(self.work, kind, name))
            hashes[kind, name] = h
            if h in first:
                # The same file sent to several people is kept once. It has to
                # go before stitching, or a video could be joined to its copy.
                self.copies.setdefault(first[h], []).append((kind, name))
                self.counts['copies'] += 1
                os.unlink(os.path.join(self.work, kind, name))
                continue
            first[h] = kind, name
            by_kind[kind].append(name)
        progress.close()
        self.hashes = hashes
        self._match_overlays()

        def is_known(kind, name):
            source = SOURCES[kind]
            return known.get(hashes[kind, name]) or known.get(source + '/' + name)

        for kind, names in by_kind.items():
            folder = os.path.join(self.work, kind)
            clips, others = [], []
            for name in names:
                ext = os.path.splitext(name)[1].lower()
                (clips if ext == '.mp4' else others).append(name)
            rows = {}
            if clips and set(self.o.types) & {'videos', 'voice'}:
                sr.phase(f'Reading videos in {kind}')
                rows = {r['f']: r for r in sr.probe_videos(folder)}
            chained = set()
            if self.o.stitch and 'videos' in self.o.types and len(rows) > 1:
                # A cluster that is completely in the archive needs no second look.
                clusters = [c for c in sr.cluster(list(rows.values())) if len(c) > 1
                            and not self._covered([is_known(kind, r['f']) for r in c], len(c))]
                sr.phase(f'Finding split videos in {kind}')
                frames = os.path.join(self.work, 'frames_' + kind)
                os.makedirs(frames)
                chains, _ = sr.build_chains(clusters, folder, frames)
                shutil.rmtree(frames)
                for chain in chains:
                    items.append(self._item(kind, [r['f'] for r in chain], chain))
                    chained.update(r['f'] for r in chain)
            for name in clips + others:
                if name not in chained:
                    items.append(self._item(kind, [name], [rows[name]] if name in rows else None))

        wanted = []
        for item in items:
            if TYPE_OPTION[item['type']] not in self.o.types:
                continue
            day = item['date']
            if day and ((self.o.since and day < self.o.since) or (self.o.until and day > self.o.until)):
                continue
            old = [is_known(item['kind'], n) for n in item['names']]
            if all(old) and (len(set(map(id, old))) == 1 or len(old) == 1):
                self._add_ids(old[0], item)
                self.counts['known'] += 1
                continue
            # Earlier the parts were stored separately (or as a shorter video).
            names = {self.hashes[item['kind'], n] for n in item['names']}
            item['replaces'] = [o for o in {id(o): o for o in old if o}.values()
                                if {p['hash'] for p in o['parts']} <= names]
            wanted.append(item)
        return wanted

    @staticmethod
    def _covered(entries, size):
        """All in the archive already, and not as loose segments."""
        return all(entries) and len({id(e) for e in entries}) < size

    @staticmethod
    def _role(kind, name):
        _, ident = export.split_name(name)
        ident = ident.lower()
        for role in ('overlay', 'thumbnail', 'metadata'):
            if ident.startswith(role + '~') or (kind == 'memories' and ident.endswith('-' + role)):
                return role
        ext = os.path.splitext(name)[1].lower()
        ok = ext in export.IMAGE_EXTS | export.VIDEO_EXTS | export.AUDIO_EXTS
        return 'media' if ok else 'unknown'

    def _match_overlays(self):
        """An overlay (text, stickers, drawings) shares its id with its photo or
        video: <id>-main / <id>-overlay, or media~<id> / overlay~<id>."""
        def key(name):
            day, ident = export.split_name(name)
            for word in ('-main', '-overlay', '-media'):
                if ident.lower().endswith(word):
                    return day, ident[:-len(word)].lower()
            for word in ('media~', 'overlay~'):
                if ident.lower().startswith(word):
                    return day, ident[len(word):].lower()
            return day, None
        overlays = {}
        for kind, name, role in self.extras:
            if role == 'overlay' and key(name)[1]:
                overlays[(kind, *key(name))] = name
        for kind, name in self.hashes:
            found = overlays.get((kind, *key(name)))
            if found:
                self.overlay_of[kind, name] = os.path.join(self.work, kind, found)
        used = {os.path.basename(p) for p in self.overlay_of.values()}
        self.loose_overlays = [(k, n) for k, n, role in self.extras
                               if role == 'overlay' and n not in used]

    def _item(self, kind, names, rows):
        path = os.path.join(self.work, kind, names[0])
        ext = os.path.splitext(names[0])[1].lower()
        kind_of = 'video' if rows else 'image' if ext in export.IMAGE_EXTS else 'audio'
        if not rows and ext in export.VIDEO_EXTS:
            kind_of = self._probe_type(path)
        item = {'kind': kind, 'source': SOURCES[kind], 'names': names, 'rows': rows,
                'type': kind_of, 'ids': [], 'replaces': []}
        for name in names:
            for k, n in [(kind, name)] + self.copies.get((kind, name), []):
                if k == 'chat_media':
                    item['ids'].append(export.split_name(n)[1])
        self._date(item)
        return item

    @staticmethod
    def _probe_type(path):
        streams = (sr.ffprobe(path) or {}).get('streams') or []
        kinds = {s.get('codec_type') for s in streams}
        return 'audio' if 'audio' in kinds and 'video' not in kinds else 'video'

    def _date(self, item):
        """When it was taken, and who sent it. Best source first: the message
        that refers to the file, the video's own timestamp, the file name."""
        t, sender, exact = None, '', False
        message = next(filter(None, map(self.message_of.get, item['ids'])), None)
        if message:
            t, sender = message[1]['t'], message[1]['from']
        if t is None and item['rows'] and item['rows'][0]['ts']:
            t, exact = item['rows'][0]['ts'], True
            if item['source'] == 'chat':
                near = chats_mod.closest_event(self.events, t)
                sender = near[2]['from'] if near else ''
        day = export.split_name(item['names'][0])[0]
        saved = self._saved_memory(item, t, day) if item['source'] == 'memory' else None
        if saved:
            t = t if t is not None else saved['t']
            item['place'] = saved['place']
        text = self.zone.text(t)
        item.update(t=t, exact=exact, sender=sender,
                    date=text[:10] or day, time=text[11:])

    def _saved_memory(self, item, t, day):
        """The memories_history entry of a file: by id when the entry has one,
        else by time. For the rest only the place is filled in, and only when
        everything saved that day was in one spot."""
        if not hasattr(self, 'saved'):
            self.saved = []
            history = self.data.get('memories_history')
            entries = history.get('Saved Media') if isinstance(history, dict) else None
            for e in entries or []:
                if isinstance(e, dict):
                    self.saved.append({
                        't': export.parse_time(e.get('Date')), 'day': str(e.get('Date'))[:10],
                        'place': export.parse_place(e.get('Location') or ''),
                        'ids': {u.lower() for u in export.UUID_RE.findall(json.dumps(e))}})
            self.saved_by_id = {i: e for e in self.saved for i in e['ids']}
            seen = {}
            for e in self.saved:      # an id shared by many entries identifies nothing
                for i in e['ids']:
                    seen[i] = seen.get(i, 0) + 1
            self.saved_by_id = {i: e for i, e in self.saved_by_id.items() if seen[i] == 1}
        for u in export.UUID_RE.findall(item['names'][0]):
            if u.lower() in self.saved_by_id:
                return self.saved_by_id[u.lower()]
        if t is not None:
            near = [e for e in self.saved if e['t'] is not None and abs(e['t'] - t) <= 5]
            if near:
                return min(near, key=lambda e: abs(e['t'] - t))
        places = [e['place'] for e in self.saved if e['day'] == day]
        if places and all(places) and all(
                max(p[i] for p in places) - min(p[i] for p in places) <= SAME_PLACE_DEG
                for i in (0, 1)):
            return {'t': None, 'place': places[0]}
        return None

    @staticmethod
    def _add_ids(entry, item):
        entry['ids'] += [i for i in item['ids'] if i not in entry['ids']]

    def _count_only(self, items):
        for item in items:
            self.counts[item['type']] += 1
            if len(item['names']) > 1:
                self.counts['full'] += 1
                self.counts['segments'] += len(item['names'])
        return self.counts

    # --- writing ---

    def _store_all(self, items):
        if self.o.h265 and any(i['type'] == 'video' for i in items):
            self.encoder = pick_h265_encoder()
            print(f'  encoding videos with {self.encoder[0]}')
        sr.phase('Saving photos and videos')
        progress = sr.Progress('saving', len(items))
        queue = list(items)
        while queue:
            item = queue.pop(0)
            if len(item['names']) == 1 or not item.get('retry'):
                progress.step(item['names'][0]) if not item.get('retry') else None
            error = self._store(item)
            if error and len(item['names']) > 1:
                # Never lose footage: keep the segments as separate videos.
                self._problem(progress, item, f'could not be joined, kept as separate parts: {error}')
                for name, row in zip(item['names'], item['rows']):
                    part = self._item(item['kind'], [name], [row])
                    queue.insert(0, dict(part, retry=True))
            elif error:
                self._problem(progress, item, error)
            self._save_sometimes()
        progress.close()
        self._store_loose_overlays()

    def _problem(self, progress, item, text):
        self.counts['failed'] += 1
        self.archive.problems.append({'file': item['names'][0], 'problem': text})
        progress.interrupt(f"  ✗ {item['names'][0]}: {text}")

    def _save_sometimes(self):
        now = datetime.datetime.now().timestamp()
        if now - self.last_save > SAVE_EVERY_S:
            self.archive.save()
            self.last_save = now

    def _store(self, item):
        folder = os.path.join(self.work, item['kind'])
        out = os.path.join(self.work, 'out')
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        names, rows = item['names'], item['rows']
        overlays = [self.overlay_of.get((item['kind'], n)) if self.o.overlays else None
                    for n in names]
        path = os.path.join(folder, names[0])
        ext = os.path.splitext(names[0])[1].lower()
        note = None

        if item['type'] == 'video' and any(overlays):
            burned = os.path.join(out, 'burned')
            os.makedirs(burned)
            new_rows = []
            for name, row, overlay in zip(names, rows or [None], overlays):
                target = os.path.join(burned, name)
                error = burn_video(os.path.join(folder, name), overlay, target)
                if error:
                    note = f'its text and stickers could not be added: {error}'
                    break
                if row:
                    acodec = 'aac' if row['audio'] else None
                    new_rows.append(dict(row, vcodec='h264', acodec=acodec))
            else:
                folder, rows, path = burned, new_rows or rows, os.path.join(burned, names[0])

        if len(names) > 1:
            full = os.path.join(out, 'full.mp4')
            error = sr.merge_chain(rows, folder, full, rows[0]['ct'], rows[0]['mtime'], out)
            if error:
                return error
            path = full
        elif item['type'] == 'image' and overlays[0]:
            target = os.path.join(out, 'image.jpg')
            error = run_ffmpeg(['-i', path, '-i', overlays[0], '-filter_complex',
                                '[1][0]scale2ref=w=iw:h=ih[o][b];[b][o]overlay=0:0',
                                '-frames:v', '1', '-q:v', '2', target])
            if error:
                note = f'its text and stickers could not be added: {error}'
            else:
                path, ext = target, '.jpg'
        elif item['type'] == 'audio' and ext in export.VIDEO_EXTS:
            target = os.path.join(out, 'voice.m4a')
            if run_ffmpeg(['-i', path, '-vn', '-c:a', 'copy', target]):
                error = run_ffmpeg(['-i', path, '-vn', '-c:a', 'aac', '-b:a', '128k', target])
                if error:
                    return f'voice message could not be read: {error}'
            path, ext = target, '.m4a'

        info = media_info(path) if item['type'] != 'image' else {}
        if item['type'] == 'video' and not info:
            note = 'damaged, it may not play'
        elif item['type'] == 'video':
            path = self._finish_video(item, path, info, out)
        if len(names) > 1 or item['type'] == 'video' and path.startswith(out):
            ext = '.mp4'

        try:
            entry = self._file_away(item, path, ext, info)
        except OSError as e:
            return str(e)
        if note:
            self.archive.problems.append({'file': entry['file'], 'problem': note})
            entry['note'] = note
        return None

    def _finish_video(self, item, path, info, out):
        """Optional H.265, and the place where it was taken."""
        tags = []
        if item.get('place'):
            tags += ['-metadata', 'location=%+.5f%+.5f/' % tuple(item['place'])]
        encode = self.encoder and info.get('codec') != 'hevc'
        if not tags and not encode:
            return path
        target = os.path.join(out, 'final.mp4')
        codec = ['-c', 'copy']
        if encode:
            codec = ['-c:v', self.encoder[0], *self.encoder[1], '-pix_fmt', 'yuv420p',
                     '-tag:v', 'hvc1', '-c:a', 'copy']
        if item['t'] is not None:
            tags += ['-metadata', 'creation_time=' + datetime.datetime.fromtimestamp(
                item['t'], datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')]
        if run_ffmpeg(['-i', path, '-map', '0:v:0', '-map', '0:a:0?', *codec, *tags,
                       '-movflags', '+faststart', target]):
            return path                   # keep the video as it is
        done = media_info(target)
        if abs(done.get('dur', 0) - info.get('dur', 0)) > 0.5:
            return path
        info.update(done)
        return target

    def _file_away(self, item, path, ext, info):
        day = item['date']
        folder = 'media/' + ((day[:7] if self.o.by_month else day[:4]) or 'undated')
        who = 'memory' if item['source'] == 'memory' else chats_mod.safe_name(
            self.chats.name(item['sender']) if item['sender'] else 'unknown')
        name = '_'.join(filter(None, [day or 'undated', item['time'].replace(':', '-'), who])) + ext
        if folder not in self.taken:
            self.taken[folder] = self.archive.taken_names(folder)
        for old in item['replaces']:
            self.archive.drop(old)
        rel = folder + '/' + chats_mod.unique(name, self.taken[folder])
        target = os.path.join(self.archive.path, *rel.split('/'))
        os.makedirs(os.path.dirname(target), exist_ok=True)

        stamp = item['t'] if item['t'] is not None else os.path.getmtime(path)
        ready = os.path.join(self.work, 'ready' + ext)
        if path.startswith(os.path.join(self.work, 'out')):
            os.replace(path, ready)
        else:
            shutil.copyfile(path, ready)
        if ext in ('.jpg', '.jpeg'):
            when = f'{day.replace("-", ":")} {item["time"]}' if item['time'] else None
            exif.add_to_jpeg(ready, when, item.get('place'))
        entry = {
            'file': rel, 'type': item['type'], 'source': item['source'],
            'date': day, 'time': item['time'], 't': item['t'], 'exact': item['exact'],
            'from': item['sender'], 'ids': item['ids'], 'place': item.get('place'),
            'size': os.path.getsize(ready), 'hash': file_hash(ready),
            'parts': [{'name': n, 'hash': self.hashes[item['kind'], n]} for n in item['names']],
        }
        entry.update(info)
        os.utime(ready, (stamp, stamp))
        os.replace(ready, target)
        for old in item['replaces']:
            self._add_ids(entry, old)
        self.archive.media.append(entry)
        self.counts[item['type']] += 1
        if len(item['names']) > 1:
            self.counts['full'] += 1
            self.counts['segments'] += len(item['names'])
        return entry

    def _store_loose_overlays(self):
        if not self.loose_overlays:
            return
        folder = os.path.join(self.archive.path, 'media', 'loose_overlays')
        os.makedirs(folder, exist_ok=True)
        for kind, name in self.loose_overlays:
            shutil.copyfile(os.path.join(self.work, kind, name), os.path.join(folder, name))


SOURCES = {'chat_media': 'chat', 'memories': 'memory'}


# --- ffmpeg jobs ------------------------------------------------------------

def media_info(path):
    d = sr.ffprobe(path) or {}
    streams = d.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    main = video or next((s for s in streams if s.get('codec_type') == 'audio'), None)
    if not main:
        return {}
    info = {'codec': main.get('codec_name') or ''}
    try:
        info['dur'] = round(float(d['format']['duration']), 2)
    except (KeyError, ValueError):
        pass
    if video:
        w, h = video.get('width') or 0, video.get('height') or 0
        turn = [s.get('rotation', 0) for s in video.get('side_data_list') or []]
        if any(abs(int(r)) % 180 == 90 for r in turn):
            w, h = h, w
        info.update(w=w, h=h)
    return info


def burn_video(path, overlay, target):
    """Draw the overlay on the video. Without one only re-encode, so that all
    parts of a split video match."""
    args = ['-i', path]
    if overlay:
        args += ['-i', overlay, '-filter_complex',
                 '[1:v][0:v]scale2ref=w=iw:h=ih[o][b];[b][o]overlay=0:0,format=yuv420p[v]',
                 '-map', '[v]']
    else:
        args += ['-map', '0:v:0', '-pix_fmt', 'yuv420p']
    return run_ffmpeg(args + ['-map', '0:a:0?', '-c:v', 'libx264', '-crf', '18',
                              '-preset', 'medium', '-c:a', 'aac', '-b:a', '160k', target])


def pick_h265_encoder():
    for name, quality in H265_ENCODERS:
        if not run_ffmpeg(['-f', 'lavfi', '-i', 'color=black:s=640x480:d=0.2', '-pix_fmt', 'yuv420p',
                           '-c:v', name, *quality, '-f', 'null', '-']):
            return name, quality
    raise ArchiveError('This ffmpeg cannot encode H.265')


def make_thumbs(archive):
    """Small previews for the pages. Only missing ones are made."""
    folder = os.path.join(archive.data_dir, 'thumbs')
    os.makedirs(folder, exist_ok=True)
    todo = []
    for item in archive.media:
        if item['type'] == 'audio':
            continue
        rel = f"_data/thumbs/{item['hash']}.jpg"
        if os.path.isfile(os.path.join(archive.path, *rel.split('/'))):
            item['thumb'] = rel
        else:
            todo.append((item, rel))
    if not todo:
        return
    sr.phase('Making previews')
    progress = sr.Progress('previews', len(todo))
    scale = f"scale='min({THUMB_PX},iw)':-2"

    def make(job):
        item, rel = job
        target = os.path.join(archive.path, *rel.split('/'))
        # A second in, because many videos open on a black frame.
        seek = ['-ss', '1'] if item['type'] == 'video' and item.get('dur', 0) > 2 else []
        error = run_ffmpeg([*seek, '-i', archive.file(item), '-frames:v', '1', '-vf', scale,
                            '-q:v', '5', target])
        if error or not os.path.isfile(target):
            item.pop('thumb', None)
        else:
            item['thumb'] = rel
        return item

    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for item in pool.map(make, todo):
            progress.step(os.path.basename(item['file']))
    progress.close()
