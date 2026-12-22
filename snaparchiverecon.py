#!/usr/bin/env python3
"""Turn a Snapchat data export into an archive you can browse: chats with their
photos and full-length videos in place, memories, statistics and a map.

Usage:
    python3 snaparchiverecon.py organize mydata.zip -o my-archive
    python3 snaparchiverecon.py                 (asks what to do)

Needs Python 3.8+ and ffmpeg/ffprobe, nothing else. Everything runs on your
computer and the export is never modified.
"""
import argparse
import datetime
import getpass
import os
import shutil
import sys
import webbrowser
from pathlib import Path

import snapreconstruct as sr
from snaparchive import export, library, manage, outputs, share, stats, view
from snaparchive.library import Archive, ArchiveError

PDF_PARTS = ('stats', 'media', 'pictures', 'chats')


def many(allowed):
    def parse(text):
        picked = [t.strip().lower() for t in text.split(',') if t.strip()]
        bad = [p for p in picked if p not in allowed]
        if bad or not picked:
            raise argparse.ArgumentTypeError(f'pick from: {", ".join(allowed)}')
        return picked
    return parse


def day(text):
    try:
        return datetime.datetime.strptime(text, '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        raise argparse.ArgumentTypeError('must look like 2026-07-20') from None


def names(text):
    return {n.strip().lower() for n in text.split(',') if n.strip()}


def plural(n, word, more=None):
    return f'{n:,} {word if n == 1 else more or word + "s"}'


# --- commands ---------------------------------------------------------------

def cmd_organize(a):
    sr.check_tools()
    archive = Archive(a.output)
    if archive.exists:
        archive.load()
        if a.timezone and a.timezone != archive.timezone:
            raise ArchiveError(f'This archive uses the timezone "{archive.timezone}". To change it, run: '
                               f'rebuild "{archive.path}" --timezone {a.timezone}')
        print(f'Adding to the archive in {archive.path}')
    else:
        if os.path.isdir(archive.path) and os.listdir(archive.path):
            raise ArchiveError(f'{archive.path} already has other files in it. Pick a new folder.')
        archive.timezone = a.timezone or 'local'
    for src in export.find_sources(a.export):
        inside = os.path.commonpath([src, archive.path]) == src if os.path.isdir(src) and \
            os.path.splitdrive(src)[0] == os.path.splitdrive(archive.path)[0] else False
        if inside:
            raise ArchiveError('Save the archive somewhere outside the export folder')
    o = library.Options()
    o.kinds = tuple({'memories': 'memories', 'chat': 'chat_media'}[m] for m in a.media)
    o.types, o.since, o.until = a.types, a.since or '', a.until or ''
    o.stitch, o.overlays, o.h265 = not a.no_stitch, not a.no_overlays, a.h265
    o.by_month, o.dry_run = a.layout == 'month', a.dry_run
    counts = library.Adder(archive, o).run(a.export)
    if not a.dry_run:
        view.write(archive)

    print('\n' + '─' * 56)
    would = 'would be ' if a.dry_run else ''
    print(f"✔ {plural(counts['video'], 'video')}, {plural(counts['image'], 'photo')} and "
          f"{plural(counts['audio'], 'voice message')} {would}added")
    if counts['full']:
        print(f"✔ {plural(counts['full'], 'full-length video')} {would}rebuilt from "
              f"{counts['segments']} parts")
    if counts['known']:
        print(f"• {plural(counts['known'], 'file was', 'files were')} already in the archive")
    if counts['copies']:
        print(f"• {plural(counts['copies'], 'exact copy', 'exact copies')} kept only once")
    if counts['failed']:
        print(f"✗ {plural(counts['failed'], 'file')} had a problem, listed on the Overview page")
    if not a.dry_run:
        page = os.path.join(archive.path, 'index.html')
        print(f'→ {page}')
        if a.open:
            webbrowser.open(Path(page).as_uri())


def cmd_info(a):
    sources = export.find_sources(a.export)
    for path in sources:
        print(path)
    for path in export.missing_parts(sources):
        library.warn(f'{os.path.basename(path)} belongs to the same export but was not included')
    count, total = {}, 0
    for kind, name, size in export.list_media(sources):
        ext = os.path.splitext(name)[1].lower()
        what = 'overlays' if library.Adder._role(kind, name) == 'overlay' else \
            'photos' if ext in export.IMAGE_EXTS else 'videos' if ext in export.VIDEO_EXTS else 'other files'
        count[kind, what] = count.get((kind, what), 0) + 1
        total += size
    for (kind, what), n in sorted(count.items()):
        print(f'  {kind + ":":<12}{n:>8,} {what}')
    print(f'  {"size:":<12}{total / 1e9:>8.2f} GB')
    data = export.load_json(sources, library.warn)
    from snaparchive.chats import Conversations
    chats = Conversations(data)
    tiles = stats.build(data, chats, [], library.Zone('UTC'))['tiles']
    for name, value in tiles:
        print(f'  {name.lower() + ":":<12}{value:>8}')
    print(f'  data files: {", ".join(sorted(data)) or "none"}')


def cmd_rebuild(a):
    sr.check_tools()
    archive = Archive.open(a.archive)
    if a.timezone:
        zone = library.Zone(a.timezone)
        archive.timezone = a.timezone
        for m in archive.media:
            if m['t'] is not None:
                text = zone.text(m['t'])
                m.update(date=text[:10], time=text[11:])
        archive.sort()
    view.write(archive)
    print(f"→ {os.path.join(archive.path, 'index.html')}")


def cmd_pages(a):
    archive = Archive.open(a.archive)
    written = view.write_single_pages(archive, a.chats_with)
    if not written:
        raise ArchiveError('No chat has that name')
    print(f'✔ {plural(len(written), "page")} written\n→ {os.path.dirname(written[0])}')


def cmd_pdf(a):
    sr.check_tools()
    archive = Archive.open(a.archive)
    main = view.write(archive)        # the PDFs are printed from the pages
    parts = a.only or (['chats'] if a.chats_with else PDF_PARTS)
    folder, failed = outputs.write_pdfs(archive, main, parts, a.chats_with, a.output)
    print(f'→ {folder}')
    if failed:
        sys.exit(1)


def cmd_spreadsheet(a):
    archive = Archive.open(a.archive)
    numbers = view.collect(archive)[0]['stats']
    folder = os.path.abspath(a.output or os.path.join(archive.path, 'spreadsheet'))
    if a.format == 'csv':
        path = outputs.write_csv(numbers, os.path.join(folder, 'csv'))
    else:
        write = outputs.write_xlsx if a.format == 'xlsx' else outputs.write_ods
        path = write(numbers, os.path.join(folder, 'statistics.' + a.format))
    print(f'→ {path}')


def cmd_merge(a):
    sr.check_tools()
    archive = manage.merge(a.archives, a.output)
    view.write(archive)
    print(f"→ {os.path.join(archive.path, 'index.html')}")


def cmd_verify(a):
    bad = 0
    for path in a.archives:
        archive = Archive.open(path)
        print(archive.path)
        problems = manage.verify(archive, a.full or a.accept, a.accept)
        for p in problems[:50]:
            print(f'  ✗ {p}')
        if len(problems) > 50:
            print(f'  ... and {len(problems) - 50} more')
        if not problems:
            print(f'  ✔ all {plural(len(archive.media), "file")} are there'
                  + (' and unchanged' if a.full else ''))
        elif a.accept:
            print('  ✔ the archive now matches what is on the disk')
        bad += bool(problems) and not a.accept
    if bad:
        sys.exit(1)


def ask_password(a):
    if a.no_password:
        return None
    if os.environ.get('SNAPARCHIVE_PASSWORD'):      # set by the window
        return os.environ['SNAPARCHIVE_PASSWORD']
    if not sys.stdin.isatty():
        raise ArchiveError('Pass --no-password, or run this in a terminal to choose a password')
    first = getpass.getpass('Choose a password for the archive: ')
    if not first or first != getpass.getpass('Again: '):
        raise ArchiveError('The passwords were empty or not the same')
    return first


def cmd_serve(a):
    archive = Archive.open(a.archive)
    password = None if a.only_here else ask_password(a)
    try:
        share.serve(archive, a.port, password, a.only_here)
    except OSError as e:
        raise ArchiveError(f'could not use port {a.port}: {e}. Try another one with --port.') from None


def cmd_docker(a):
    archive = Archive.open(a.archive)
    path = share.write_docker(archive, a.port, ask_password(a))
    print(f'→ {path}\nStart it with:  docker compose -f "{path}" up -d\n'
          f'Then open:      http://{share.own_address()}:{a.port}')


def cmd_doctor(_):
    ok = True
    for tool, path in (('ffmpeg', sr.FFMPEG), ('ffprobe', sr.FFPROBE)):
        found = shutil.which(path)
        ok = ok and bool(found)
        print(f'  {"✔" if found else "✗"} {tool}: {found or "missing, see https://ffmpeg.org/download.html"}')
    if ok:
        print(f'  ✔ H.265 encoder (only for --h265): {library.pick_h265_encoder()[0]}')
    browser = outputs.find_browser()
    print(f'  {"✔" if browser else "•"} browser (only for PDFs): {browser or "no Chrome, Edge, Chromium or Brave found"}')
    print(f'  ✔ free space here: {shutil.disk_usage(".").free / 1e9:.0f} GB')
    if not ok:
        sys.exit(1)


# --- without arguments ------------------------------------------------------

def ask():
    """Questions instead of flags; returns the arguments to run."""
    choices = [('organize', 'Make an archive from a Snapchat export, or add an export to one'),
               ('info', 'Look at what an export contains'), ('pdf', 'Make PDFs from an archive'),
               ('spreadsheet', 'Make a spreadsheet from an archive'),
               ('merge', 'Merge two archives'), ('verify', 'Check an archive for missing or changed files'),
               ('serve', 'Open an archive on your phone')]
    print('What would you like to do?')
    for n, (_, text) in enumerate(choices, 1):
        print(f'  {n}  {text}')
    answer = input('Number [1]: ').strip() or '1'
    if not answer.isdigit() or not 1 <= int(answer) <= len(choices):
        sys.exit('cancelled')
    command = choices[int(answer) - 1][0]

    def path(question):
        text = input(question + ': ').strip().strip('"\'')
        if not text:
            sys.exit('cancelled')
        return os.path.expanduser(text)
    if command in ('organize', 'info'):
        args = [command, path('Snapchat ZIP, or the unzipped folder')]
        if command == 'organize':
            args += ['-o', path('Folder for the archive'), '--open']
    elif command == 'merge':
        args = [command, path('First archive'), path('Second archive'), '-o', path('Folder for the merged archive')]
    else:
        args = [command, path('Archive folder')]
    return args


def build_parser():
    ap = argparse.ArgumentParser(prog='snaparchiverecon', description=__doc__.split('\n\n')[0])
    ap.add_argument('--version', action='version', version=f'snaparchiverecon {sr.__version__}')
    sub = ap.add_subparsers(dest='command', metavar='COMMAND')

    def command(name, func, text):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(func=func)
        return p

    p = command('organize', cmd_organize, 'make an archive from an export, or add an export to an archive')
    p.add_argument('export', nargs='+', help='ZIP files from Snapchat, an unzipped export, or a folder with them')
    p.add_argument('-o', '--output', '--into', required=True, metavar='ARCHIVE',
                   help='archive folder; if it already is an archive, only what is new gets added')
    p.add_argument('--media', type=many(('memories', 'chat')), default=['memories', 'chat'],
                   help='memories, chat (default: both)')
    p.add_argument('--types', type=many(('photos', 'videos', 'voice')), default=['photos', 'videos', 'voice'],
                   help='photos, videos, voice (default: all)')
    p.add_argument('--since', type=day, metavar='YYYY-MM-DD', help='only files from this day on')
    p.add_argument('--until', type=day, metavar='YYYY-MM-DD', help='only files up to this day')
    p.add_argument('--timezone', metavar='ZONE', help="local (default), UTC, or a name like Europe/Oslo")
    p.add_argument('--layout', choices=('year', 'month'), default='year', help='one folder per year or per month')
    p.add_argument('--h265', action='store_true',
                   help='re-encode videos to H.265: smaller files, but slow and slightly lossy')
    p.add_argument('--no-stitch', action='store_true', help='keep split videos in parts')
    p.add_argument('--no-overlays', action='store_true', help="don't draw text and stickers on memories")
    p.add_argument('--dry-run', action='store_true', help='only say what would be added')
    p.add_argument('--open', action='store_true', help='open the archive when done')

    p = command('info', cmd_info, 'show what an export contains')
    p.add_argument('export', nargs='+')

    p = command('rebuild', cmd_rebuild, 'write the pages of an archive again, e.g. after an update')
    p.add_argument('archive')
    p.add_argument('--timezone', metavar='ZONE', help='show all times in this timezone from now on')

    p = command('pages', cmd_pages, 'write one separate page per topic and per chat')
    p.add_argument('archive')
    p.add_argument('--chats-with', type=names, metavar='NAME,NAME', help='only these chats')

    p = command('pdf', cmd_pdf, 'make PDFs of the statistics, photos and chats')
    p.add_argument('archive')
    p.add_argument('--only', type=many(PDF_PARTS),
                   help='stats, media (with details), pictures (dates only), chats')
    p.add_argument('--chats-with', type=names, metavar='NAME,NAME', help='only these chats')
    p.add_argument('-o', '--output', help='folder for the PDFs (default: pdf/ in the archive)')

    p = command('spreadsheet', cmd_spreadsheet, 'write the statistics as a spreadsheet')
    p.add_argument('archive')
    p.add_argument('--format', choices=('xlsx', 'ods', 'csv'), default='xlsx')
    p.add_argument('-o', '--output', help='folder for it (default: spreadsheet/ in the archive)')

    p = command('merge', cmd_merge, 'merge archives into a new one')
    p.add_argument('archives', nargs='+')
    p.add_argument('-o', '--output', required=True)

    p = command('verify', cmd_verify, 'check that no file is missing or changed')
    p.add_argument('archives', nargs='+')
    p.add_argument('--full', action='store_true', help='read every file, which also finds silent damage')
    p.add_argument('--accept', action='store_true', help='accept what is on the disk as correct')

    p = command('serve', cmd_serve, 'open an archive from your phone or another computer at home')
    p.add_argument('archive')
    p.add_argument('--port', type=int, default=share.PORT)
    p.add_argument('--no-password', action='store_true')
    p.add_argument('--only-here', action='store_true', help='only reachable from this computer')

    p = command('docker', cmd_docker, 'write a docker compose file that serves an archive')
    p.add_argument('archive')
    p.add_argument('--port', type=int, default=share.PORT)
    p.add_argument('--no-password', action='store_true')

    command('doctor', cmd_doctor, 'check that everything needed is installed')
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    if argv in ([], ['-i']) and sys.stdin and sys.stdin.isatty():
        argv = ask()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return
    try:
        args.func(args)
    except (ArchiveError, export.ExportError) as e:
        sys.exit(f'Error: {e}')
    except KeyboardInterrupt:
        sys.exit('\nStopped. Run the same command again to continue where it left off.')


if __name__ == '__main__':
    main()
