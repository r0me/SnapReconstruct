"""Merging and checking archives."""
import os
import shutil

import snapreconstruct as sr

from . import export
from .chats import unique
from .library import Archive, ArchiveError, Zone, file_hash, warn


def merge(paths, target):
    """Bring several archives together in a new one. The inputs stay as they are."""
    archives = [Archive.open(p) for p in paths]
    if len({a.path for a in archives}) < 2:
        raise ArchiveError('Merging needs at least two archives')
    out = Archive(target)
    if os.path.isdir(out.path) and os.listdir(out.path):
        raise ArchiveError(f'{out.path} is not empty. Pick a new folder for the merged archive.')
    # Oldest first, so single values such as the Snapscore come from the newest.
    archives.sort(key=lambda a: a.exports[-1]['added'] if a.exports else '')
    need = sum(m['size'] for a in archives for m in a.media) * 1.05
    parent = out.path
    while not os.path.isdir(parent):
        parent = os.path.dirname(parent)
    if shutil.disk_usage(parent).free < need:
        raise ArchiveError(f'Not enough space: about {need / 1e9:.1f} GB needed')

    data = {}
    sr.phase('Merging archives')
    progress = sr.Progress('copying', sum(len(a.media) for a in archives))
    out.timezone = archives[-1].timezone
    zone = Zone(out.timezone)
    # The most complete version of a video goes first and covers its parts.
    work = sorted(((a, m) for a in archives for m in a.media), key=lambda x: -len(x[1]['parts']))
    known, same_name = {}, {}
    for a, m in work:
        progress.step(m['file'])
        keys = [(p['hash'], m['source'] + '/' + p['name']) for p in m['parts']]
        old = [known.get(h) or known.get(n) for h, n in keys]
        if all(old):
            old[0]['ids'] += [i for i in m['ids'] if i not in old[0]['ids']]
            continue
        entry = dict(m, ids=list(m['ids']))
        entry.pop('thumb', None)
        folder, name = m['file'].rsplit('/', 1)
        if m['t'] is not None and a.timezone != out.timezone:
            text = zone.text(m['t'])
            entry.update(date=text[:10], time=text[11:])
        taken = same_name.setdefault(folder, set())
        entry['file'] = folder + '/' + unique(name, taken)
        dst = out.file(entry)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            shutil.copy2(a.file(m), dst)
        except OSError as e:
            progress.interrupt(f"  ✗ {m['file']}: {e}")
            out.problems.append({'file': m['file'], 'problem': str(e)})
            continue
        out.media.append(entry)
        for h, n in keys:
            known[h] = known[n] = entry
    progress.close()
    for a in archives:
        data = export.merge_json(data, a.export_json())
        out.exports += [e for e in a.exports if e not in out.exports]
        out.problems += [p for p in a.problems if p not in out.problems]
        loose = os.path.join(a.path, 'media', 'loose_overlays')
        if os.path.isdir(loose):
            shutil.copytree(loose, os.path.join(out.path, 'media', 'loose_overlays'),
                            dirs_exist_ok=True)
    out.sort()
    out.save_export_json(data)
    out.save()
    return out


def verify(archive, full=False, accept=False):
    """Returns the list of problems. full reads every byte."""
    problems = []
    progress = sr.Progress('checking', len(archive.media))
    for m in list(archive.media):
        progress.step(m['file'])
        path = archive.file(m)
        if not os.path.isfile(path):
            problems.append(f"missing: {m['file']}")
            if accept:
                archive.media.remove(m)
            continue
        size = os.path.getsize(path)
        changed = size != m['size'] or (full and file_hash(path) != m['hash'])
        if changed:
            problems.append(f"changed: {m['file']}")
            if accept:
                m.update(size=size, hash=file_hash(path))
    progress.close()
    listed = {m['file'] for m in archive.media}
    root = os.path.join(archive.path, 'media')
    extra = 0
    for folder, _, names in os.walk(root):
        if os.path.basename(folder) == 'loose_overlays':
            continue
        for name in names:
            rel = os.path.relpath(os.path.join(folder, name), archive.path).replace(os.sep, '/')
            extra += rel not in listed
    if extra:
        warn(f'{extra} files in media/ were not put there by this program')
    if accept and problems:
        archive.save()
    return problems
