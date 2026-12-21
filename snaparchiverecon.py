#!/usr/bin/env python3
"""SnapXO's full archive (chats, stats, map, PDFs, ...) with full-length videos.

SnapXO (https://github.com/posch-dev/snapxo) turns a Snapchat export into an
archive you can browse, but it files every ~10s segment of a long video as a
video of its own. This program runs SnapXO and puts the detection and stitching
from snapreconstruct.py in front of it, so the archive holds each video once,
at its full length, and the chats play that video.

Usage:
    python3 snaparchiverecon.py organize mydata.zip -o my-archive -y
    python3 snaparchiverecon.py --help

Every SnapXO command and flag works unchanged. `organize` gains one flag,
--stitch, which picks where split videos are rebuilt (default: everywhere).

SnapXO is GPL-3.0 and is installed separately (requirements-archive.txt); none
of its code is copied here. SnapXO has no plugin interface, so this file
replaces a few of its functions at run time, which is why the version is pinned.
"""
import contextlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import snapreconstruct as sr

SNAPXO_VERSION = '2.1.0'

try:
    import click
    import snapxo
    from snapxo import cli, pipeline
    from snapxo.archive import into, merge
    from snapxo.filenames import extract_media_id
    from snapxo.formats import pdfgen
    from snapxo.media.dedup import remove_duplicates
    from snapxo.pages import conversations
    from snapxo.parts import messages
    from snapxo.read import inspector
    from snapxo.read.fixtypes import fix_unknown_files
    from snapxo.read.scanner import scan_export
    from snapxo.tools import ffmpeg as snapxo_ffmpeg
    from snapxo.tools.deps import require_ffmpeg
except ImportError as e:
    sys.exit(f'SnapXO is not installed correctly ({e}).\n'
             '  Needs Python 3.10 or newer, then run:\n'
             '  python3 -m pip install -r requirements-archive.txt')

if snapxo.__version__ != SNAPXO_VERSION:
    sys.exit(f'This needs SnapXO {SNAPXO_VERSION}, but {snapxo.__version__} is installed.\n'
             '  Run: python3 -m pip install -r requirements-archive.txt')

console = pipeline.console

REPORT_NAME = 'full_length_videos.json'
MEDIA_DIRS = {'chat': 'chat_media', 'memories': 'memories'}
STITCH_CHOICES = ('all', 'chat', 'memories', 'none')
# SnapXO gives one encode 10 minutes, plenty for a 10s segment but not for a
# long rebuilt video on a slow machine.
ENCODE_TIMEOUT_S = 6 * 3600

_snapxo_run_pipeline = pipeline.run_pipeline
_snapxo_merge_outputs = merge.merge_outputs
_snapxo_resolve_media = messages.resolve_media
_snapxo_media_id_map = pipeline.build_media_id_map
_snapxo_fingerprint = pipeline.config_fingerprint
_snapxo_ffmpeg_run = snapxo_ffmpeg._run


# --- preparing the export ---------------------------------------------------

def link_or_copy(src, dst):
    for make in (os.symlink, os.link):
        try:
            make(src, dst)
            return
        except (OSError, NotImplementedError):
            continue
    shutil.copy2(src, dst)


class FullLength:
    """Rebuilds the split videos of one export before SnapXO sorts it.

    SnapXO deletes duplicates and renames files inside the folder it is given,
    so an unzipped export is never handed over directly: it works on a
    temporary folder of links, and the export itself stays as it was."""

    def __init__(self, config, stitch='all'):
        self.config = config
        self.sources = [s for s in MEDIA_DIRS
                        if stitch in ('all', s) and config.selection.wants_source(s)]
        if not config.selection.wants_type('videos'):
            self.sources = []
        self.stage = None
        self.owns_stage = False
        self.dup_result = (0, 0, {})
        self.videos = []        # report entries, one per rebuilt video
        self.errors = []
        self.head_of = {}       # segment file name -> name the full video goes by

    # Called by SnapXO instead of its scan_export, up to three times per run.
    def scan(self, export_dir):
        if self.stage is None:
            self._prepare(Path(export_dir))
        return scan_export(self.stage)

    # Called by SnapXO instead of its remove_duplicates. The work is already
    # done: duplicate segments have to go before stitching, or a video sent to
    # two people could be chained to its own copy.
    def duplicates(self, *_args, **_kwargs):
        return self.dup_result

    def _prepare(self, export_dir):
        self._make_stage(export_dir)
        fix_unknown_files(scan_export(self.stage).unknown_files, verbose=self.config.verbose)
        if self.config.should_dedup():
            media = [mf.path for mf in scan_export(self.stage).all_media]
            self.dup_result = remove_duplicates(media, verbose=self.config.verbose)
        for source in self.sources:
            media_dir = self.stage / MEDIA_DIRS[source]
            if media_dir.is_dir():
                self._stitch(source, media_dir)

    def _make_stage(self, export_dir):
        unpacked_by_snapxo = (export_dir.name.startswith('snapexport_')
                              and export_dir not in self.config.inputs)
        if unpacked_by_snapxo:
            self.stage = export_dir
            return
        self.stage = Path(tempfile.mkdtemp(prefix='snaparchiverecon_'))
        self.owns_stage = True
        for name in MEDIA_DIRS.values():
            if not (export_dir / name).is_dir():
                continue
            (self.stage / name).mkdir()
            for f in (export_dir / name).iterdir():
                if f.is_file():
                    link_or_copy(f.resolve(), self.stage / name / f.name)

    def cleanup(self):
        if self.owns_stage:
            shutil.rmtree(self.stage, ignore_errors=True)

    # --- stitching ----------------------------------------------------------

    def _stitch(self, source, media_dir):
        if sum(f.suffix.lower() == '.mp4' for f in media_dir.iterdir()) < 2:
            return
        ff = snapxo_ffmpeg.FFmpeg(self.config.ffmpeg_path, self.config.ffprobe_path,
                                  software_encoding=True, crf=self.config.crf)
        require_ffmpeg(ff)
        sr.FFMPEG, sr.FFPROBE = ff.ffmpeg, ff.ffprobe

        console.rule(f'[bold yellow]Full-length videos: {media_dir.name}[/bold yellow]')
        with tempfile.TemporaryDirectory(prefix='.stitch_', dir=self.stage) as tmp:
            rows = [r for r in sr.probe_videos(str(media_dir))
                    if 'overlay' not in r['f'].lower()]
            clusters = [c for c in sr.cluster(rows) if len(c) > 1]
            frames = os.path.join(tmp, 'frames')
            os.makedirs(frames)
            chains, _ = sr.build_chains(clusters, str(media_dir), frames)
            overlays = self._overlays() if source == 'memories' else {}
            progress = sr.Progress('stitching', len(chains))
            for chain in chains:
                progress.step(chain[0]['f'])
                error = self._replace_with_full(source, media_dir, chain, overlays, ff, tmp)
                if error:
                    self.errors.append({'parts': [x['f'] for x in chain], 'error': error})
                    progress.interrupt(f"  ! kept as separate parts: {chain[0]['f']}: {error}")
            progress.close()

        done = [v for v in self.videos if v['source'] == source]
        verb = 'Would rebuild' if self.config.dry_run else 'Rebuilt'
        console.print(f"{verb} {len(done)} full-length videos from "
                      f"{sum(len(v['parts']) for v in done)} segments")

    def _overlays(self):
        if not self.config.should_overlay():
            return {}
        scan = scan_export(self.stage)
        matched, _ = pipeline.match_overlays(scan.memories, scan.overlays)
        return {main.original_name: overlay.path for main, overlay in matched}

    def _replace_with_full(self, source, media_dir, chain, overlays, ff, tmp):
        """Put the full video where the first segment was and drop the rest.
        The first segment's name carries the date and the Media ID the chats
        refer to, so the video keeps it. Returns an error string or None."""
        names = [x['f'] for x in chain]
        used_overlays = [overlays[n] for n in names if n in overlays]
        if not self.config.dry_run:
            full = os.path.join(tmp, 'full.mp4')
            work_dir, parts = str(media_dir), chain
            if used_overlays:
                # Each segment has its own overlay, which SnapXO could no
                # longer match up afterwards.
                work_dir = tempfile.mkdtemp(dir=tmp)
                parts = self._burn(media_dir, chain, overlays, ff, work_dir)
                if parts is None:
                    return 'could not burn an overlay'
            error = sr.merge_chain(parts, work_dir, full, chain[0]['ct'],
                                   chain[0]['mtime'], tmp)
            if error:
                return error
            # Unlink first: these can be links to the original export.
            os.unlink(media_dir / names[0])
            os.replace(full, media_dir / names[0])
        for path in [media_dir / n for n in names[1:]] + used_overlays:
            os.unlink(path)
        self.head_of.update(dict.fromkeys(names, names[0]))
        self.videos.append({'source': source, 'original_name': names[0],
                            'duration': round(sum(x['dur'] for x in chain), 2),
                            'parts': names})
        return None

    @staticmethod
    def _burn(media_dir, chain, overlays, ff, work_dir):
        parts = []
        for x in chain:
            src, dst = media_dir / x['f'], Path(work_dir) / x['f']
            if x['f'] not in overlays:
                link_or_copy(src.resolve(), dst)
                parts.append(x)
                continue
            if not ff.burn_overlay_video_h265(src, overlays[x['f']], dst):
                return None
            codec = ff.get_video_codec(dst)
            parts.append({**x, 'vcodec': codec, 'acodec': 'aac' if x['audio'] else None})
        return parts

    # --- after sorting ------------------------------------------------------

    def media_id_map(self, file_index, dup_alias=None):
        """Point the Media ID of every segment, and of every removed copy of a
        segment, at the full video. SnapXO stores this in the manifest, so
        rebuild, merge and pdf get it right without this program's help."""
        parts_of = {v['original_name']: v['parts'] for v in self.videos if v['source'] == 'chat'}
        for entry in file_index:
            parts = parts_of.get(entry.get('original_name'))
            if parts and entry.get('source') == 'chat':
                ids = [extract_media_id(name) for name in parts]
                entry['media_ids'] = [i for i in ids if i]
        alias = {removed: self.head_of.get(Path(kept).name, Path(kept).name)
                 for removed, kept in (dup_alias or {}).items()}
        return _snapxo_media_id_map(file_index, alias)

    def report(self):
        return {'videos': self.videos, 'errors': self.errors}




# --- report -----------------------------------------------------------------

def read_report(archive):
    try:
        with open(Path(archive) / '_meta' / REPORT_NAME, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {'videos': [], 'errors': []}


def write_report(archive, reports):
    merged = {'videos': [], 'errors': []}
    for report in reports:
        for key, entries in merged.items():
            entries.extend(e for e in report.get(key, []) if e not in entries)
    meta = Path(archive) / '_meta'
    if not (merged['videos'] or merged['errors']) or not meta.is_dir():
        return
    with open(meta / REPORT_NAME, 'w', encoding='utf-8') as fh:
        json.dump(merged, fh, ensure_ascii=False, indent=1)


# --- hooking into SnapXO ----------------------------------------------------

_stitch_choice = 'all'


def _ffmpeg_run(cmd, **kwargs):
    if kwargs.get('timeout', 0) >= 600:
        kwargs['timeout'] = ENCODE_TIMEOUT_S
    return _snapxo_ffmpeg_run(cmd, **kwargs)


@contextlib.contextmanager
def _patched(module, **replacements):
    before = {name: getattr(module, name) for name in replacements}
    for name, value in replacements.items():
        setattr(module, name, value)
    try:
        yield
    finally:
        for name, value in before.items():
            setattr(module, name, value)


def _find_export(path):
    """Accept what snapreconstruct accepts: also chat_media itself, or a folder
    holding one unzipped export."""
    path = Path(path)
    if path.is_dir() and not any(path.glob('*.zip')) and not any(
            (path / d).is_dir() for d in ('json', 'memories', 'chat_media')):
        found = sr.resolve_export_dir(str(path.resolve()))
        return Path(found) if found else path
    return path


def run_pipeline(config):
    config.inputs = [_find_export(p) for p in config.inputs]
    if config.info:
        return _snapxo_run_pipeline(config)

    choice = _stitch_choice
    # A copy of ffmpeg next to the program wins, as it does in snapreconstruct.
    for field, name in (('ffmpeg_path', 'ffmpeg'), ('ffprobe_path', 'ffprobe')):
        if getattr(config, field) == name:
            setattr(config, field, sr.find_tool(name) or name)

    job = FullLength(config, choice)
    try:
        with _patched(
                pipeline,
                scan_export=job.scan,
                remove_duplicates=job.duplicates,
                build_media_id_map=job.media_id_map,
                # An interrupted run may only be resumed with the same choice.
                config_fingerprint=lambda c: f'{_snapxo_fingerprint(c)}-stitch-{choice}',
        ), _patched(snapxo_ffmpeg, _run=_ffmpeg_run):
            _snapxo_run_pipeline(config)
    finally:
        job.cleanup()
    if config.output and not config.dry_run:
        write_report(config.output, [job.report()])


def merge_outputs(inputs, output, *args, **kwargs):
    # Read first, --delete-sources may remove the inputs. An input can also be
    # a folder that holds several archives.
    reports = [read_report(d) for p in map(Path, inputs)
               for d in [p, *(c for c in sorted(p.iterdir()) if c.is_dir())]]
    result = _snapxo_merge_outputs(inputs, output, *args, **kwargs)
    if output and not kwargs.get('dry_run'):
        write_report(output, reports)
    return result


def resolve_media(msg, media_map):
    """One message can list every segment of a video; show the video once."""
    seen, out = set(), []
    for entry in _snapxo_resolve_media(msg, media_map):
        key = (entry.get('subfolder'), entry.get('new_name'))
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return out


def _add_stitch_option(command):
    original = command.callback

    def callback(*args, stitch, **kwargs):
        global _stitch_choice
        _stitch_choice = stitch
        return original(*args, **kwargs)

    command.callback = callback
    command.params.append(click.Option(
        ['--stitch'], type=click.Choice(STITCH_CHOICES), default='all', show_default=True,
        help='Where split videos are rebuilt to full length; none behaves like plain SnapXO'))


def install():
    for module in (cli, into):
        module.run_pipeline = run_pipeline
        module.merge_outputs = merge_outputs
    for module in (messages, conversations, pdfgen):
        module.resolve_media = resolve_media
    # Sits in _meta beside the export's JSON without being part of it.
    inspector.OWN_JSON_FILES.add(REPORT_NAME)
    _add_stitch_option(cli.main.commands['organize'])


install()


def main():
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors='replace')
    cli.main(prog_name='snaparchiverecon')


if __name__ == '__main__':
    main()
