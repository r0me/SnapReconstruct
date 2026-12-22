"""Reading a Snapchat export: ZIPs or unzipped folders, media and JSON."""
import datetime
import json
import os
import re
import shutil
import zipfile

MEDIA_DIRS = ('chat_media', 'memories')
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.avif', '.heic', '.gif'}
VIDEO_EXTS = {'.mp4', '.mov'}
AUDIO_EXTS = {'.mp3', '.m4a', '.aac', '.wav', '.ogg', '.opus'}

UUID_RE = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
NAME_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_(.+?)(\.[^.]*)?$')
NUMBER = r'(-?\d+(?:\.\d+)?)'
PLACE_RE = re.compile(NUMBER + r'[^,]*,\s*' + NUMBER)


class ExportError(Exception):
    """Something about the input that the user has to fix."""


# --- finding the inputs -----------------------------------------------------

def _looks_like_export(folder):
    return any(os.path.isdir(os.path.join(folder, d)) for d in MEDIA_DIRS + ('json',))


def _zip_places(names):
    """Map each useful member of an export ZIP to (kind, base name). Works with
    and without a folder around the export."""
    for name in names:
        parts = name.replace('\\', '/').split('/')
        base = parts[-1]
        if not base or len(parts) < 2 or parts[0] == '__MACOSX':
            continue
        folder = parts[-2]
        if folder in MEDIA_DIRS or (folder == 'json' and base.endswith('.json')):
            yield name, folder, base


def is_export_zip(path):
    try:
        with zipfile.ZipFile(path) as zf:
            return any(True for _ in _zip_places(zf.namelist()))
    except (zipfile.BadZipFile, OSError):
        return False


def find_sources(paths):
    """Turn what the user pointed at into a list of ZIPs and export folders.
    Large exports come as several ZIPs, so a folder can hold many."""
    found = []

    def add(p):
        p = os.path.abspath(p)
        if p not in found:
            found.append(p)

    for path in paths:
        path = os.path.abspath(os.path.expanduser(path))
        if os.path.isfile(path):
            if not is_export_zip(path):
                raise ExportError(f'{path} is not a Snapchat export ZIP')
            add(path)
        elif os.path.isdir(path):
            if os.path.basename(path) in MEDIA_DIRS + ('json',):
                add(os.path.dirname(path))
                continue
            if _looks_like_export(path):
                add(path)
                continue
            before = len(found)
            for name in sorted(os.listdir(path)):
                sub = os.path.join(path, name)
                if os.path.isdir(sub) and _looks_like_export(sub):
                    add(sub)
                elif name.lower().endswith('.zip') and is_export_zip(sub):
                    add(sub)
            if len(found) == before:
                raise ExportError(f'No Snapchat export found in {path}\n'
                                  '  Pick the ZIP from Snapchat, or the unzipped folder that '
                                  'has "chat_media", "memories" or "json" inside.')
        else:
            raise ExportError(f'{path} does not exist')
    return found


def missing_parts(sources):
    """Snapchat names split downloads mydata~1.zip, mydata~1-2.zip, ...
    Return the siblings of the given ZIPs that were not passed in."""
    missing = []
    for src in sources:
        m = re.match(r'(mydata~\d+)(-\d+)?\.zip$', os.path.basename(src))
        if not m:
            continue
        folder = os.path.dirname(src)
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if (re.match(re.escape(m.group(1)) + r'(-\d+)?\.zip$', name)
                    and path not in sources and path not in missing):
                missing.append(path)
    return missing


def list_media(sources):
    """(kind, name, size) for every media file, without extracting anything."""
    for src in sources:
        if os.path.isfile(src):
            with zipfile.ZipFile(src) as zf:
                for member, kind, base in _zip_places(zf.namelist()):
                    if kind != 'json':
                        yield kind, base, zf.getinfo(member).file_size
        else:
            for kind in MEDIA_DIRS:
                folder = os.path.join(src, kind)
                if os.path.isdir(folder):
                    for e in os.scandir(folder):
                        if e.is_file() and not e.name.startswith('.'):
                            yield kind, e.name, e.stat().st_size


# --- JSON -------------------------------------------------------------------

def _parse(raw, name, warn):
    try:
        return json.loads(raw.decode('utf-8-sig'))
    except ValueError as e:
        warn(f'could not read {name}: {e}')
        return None


def load_json(sources, warn):
    data = {}
    for src in sources:
        one = {}
        if os.path.isfile(src):
            with zipfile.ZipFile(src) as zf:
                for member, kind, base in _zip_places(zf.namelist()):
                    if kind == 'json':
                        one[base[:-5]] = _parse(zf.read(member), base, warn)
        else:
            folder = os.path.join(src, 'json')
            if os.path.isdir(folder):
                for name in sorted(os.listdir(folder)):
                    if name.endswith('.json'):
                        with open(os.path.join(folder, name), 'rb') as fh:
                            one[name[:-5]] = _parse(fh.read(), name, warn)
        data = merge_json(data, {k: v for k, v in one.items() if v is not None})
    return data


def merge_json(old, new):
    """Union of two exports. Lists keep every distinct entry, single values
    come from the newer one, and nothing that only the older one has is lost."""
    if isinstance(old, dict) and isinstance(new, dict):
        out = dict(old)
        for key, value in new.items():
            out[key] = merge_json(old[key], value) if key in old else value
        return out
    if isinstance(old, list) and isinstance(new, list):
        seen, out = set(), []
        for item in new + old:
            key = json.dumps(item, sort_keys=True)
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out
    return new


# --- media files ------------------------------------------------------------

def sniff_ext(path):
    """Extension from the first bytes, for files Snapchat calls .unknown."""
    with open(path, 'rb') as fh:
        head = fh.read(16)
    if head[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if head[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return '.webp'
    if head[:4] == b'GIF8':
        return '.gif'
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        if brand in (b'avif', b'avis'):
            return '.avif'
        if brand in (b'heic', b'heix', b'mif1', b'msf1'):
            return '.heic'
        return '.mov' if brand == b'qt  ' else '.mp4'
    return None


def link_or_copy(src, dst):
    for make in (os.symlink, os.link):
        try:
            make(src, dst)
            return
        except (OSError, NotImplementedError):
            pass
    shutil.copy2(src, dst)


def _free_name(folder, name):
    base, ext = os.path.splitext(name)
    cand, n = name, 2
    while os.path.lexists(os.path.join(folder, cand)):
        cand = f'{base}_{n}{ext}'
        n += 1
    return cand


def gather_media(sources, kinds, work, progress, warn):
    """Bring the media of all sources together in work/chat_media and
    work/memories. ZIP members are extracted, files in folders only linked, so
    the export itself is never touched. Segments of one video can be spread
    over two ZIPs, which is why everything has to sit in one place."""
    for kind in kinds:
        os.makedirs(os.path.join(work, kind), exist_ok=True)

    def place(kind, name, write):
        folder = os.path.join(work, kind)
        path = os.path.join(folder, _free_name(folder, name))
        write(path)
        if os.path.splitext(name)[1].lower() not in IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS:
            ext = sniff_ext(path)
            if ext:
                stem = name[:-8] if name.lower().endswith('.unknown') else os.path.splitext(name)[0]
                os.rename(path, os.path.join(folder, _free_name(folder, stem + ext)))

    for src in sources:
        if os.path.isfile(src):
            with zipfile.ZipFile(src) as zf:
                for member, kind, base in _zip_places(zf.namelist()):
                    if kind not in kinds:
                        continue
                    info = zf.getinfo(member)

                    def extract(path, info=info):
                        with zf.open(info) as fin, open(path, 'wb') as fout:
                            shutil.copyfileobj(fin, fout, 1 << 20)
                        stamp = datetime.datetime(*info.date_time).timestamp()
                        os.utime(path, (stamp, stamp))
                    progress.step(base)
                    try:
                        # Only the base name is used, so no member can escape.
                        place(kind, re.sub(r'[<>:"|?*\x00-\x1f]', '_', base), extract)
                    except (zipfile.BadZipFile, OSError, ValueError, EOFError) as e:
                        warn(f'{base} is damaged inside {os.path.basename(src)}: {e}')
        else:
            for kind in kinds:
                folder = os.path.join(src, kind)
                if not os.path.isdir(folder):
                    continue
                for e in sorted(os.scandir(folder), key=lambda e: e.name):
                    if e.is_file() and not e.name.startswith('.'):
                        progress.step(e.name)
                        place(kind, e.name,
                              lambda path, real=os.path.realpath(e.path): link_or_copy(real, path))


def split_name(name):
    """'2026-05-01_b~abc.mp4' -> ('2026-05-01', 'b~abc')."""
    m = NAME_RE.match(name)
    return (m.group(1), m.group(2)) if m else ('', os.path.splitext(name)[0])


def parse_place(text):
    """(lat, lon) from 'Latitude, Longitude: 48.2, 16.3' or
    '48.2 ± 65.0 meters, 16.3 ± 65.0 meters'; None if there is none."""
    m = PLACE_RE.search(str(text).split(':')[-1])
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if (lat == 0 and lon == 0) or abs(lat) > 90 or abs(lon) > 180:
        return None
    return lat, lon


def parse_time(text):
    """Epoch seconds from '2026-05-01 12:00:00 UTC', or None."""
    try:
        t = datetime.datetime.strptime(str(text)[:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    return t.replace(tzinfo=datetime.timezone.utc).timestamp()


def entry_time(entry):
    """When a message or snap was sent. 'Created(microseconds)' really holds
    milliseconds."""
    ms = entry.get('Created(microseconds)')
    if isinstance(ms, (int, float)) and ms > 0:
        return ms / 1000
    return parse_time(entry.get('Created', ''))
