"""Writes index.html and the data it loads. The page works straight from the
disk, so data comes as small scripts rather than being fetched."""
import datetime
import json
import os
import shutil

import snapreconstruct as sr

from . import chats as chats_mod
from . import stats
from .library import Zone, make_thumbs

HERE = os.path.dirname(os.path.abspath(__file__))

STATUS_TEXT = {
    'STATUSCALLMISSEDAUDIO': 'Missed call', 'STATUSCALLMISSEDVIDEO': 'Missed video call',
    'STATUSCALLENDEDAUDIO': 'Call ended', 'STATUSCALLENDEDVIDEO': 'Video call ended',
    'STATUSERASEDMESSAGE': 'Deleted a message',
    'STATUSSAVETOCAMERAROLL': 'Saved something to the camera roll',
}


def script(call, value):
    """JSON is valid JavaScript once these two characters are escaped."""
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return f'{call}({text});\n'.replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def message_row(m, chats, zone):
    kind = m['kind']
    if kind.startswith('STATUS'):
        text = STATUS_TEXT.get(kind) or kind[6:].replace('_', ' ').strip().capitalize() or 'Status'
        kind, m = 'STATUS', dict(m, text=text)
    row = {'t': zone.text(m['t']), 'w': chats.name(m['from']), 'k': kind}
    for key, value in (('me', m['me']), ('x', m['text']), ('m', m['media']), ('g', m['guess']),
                       ('s', m['saved'])):
        if value:
            row[key] = value
    return row


def media_row(item):
    keep = ('file', 'type', 'source', 'date', 'time', 'from', 'thumb', 'dur', 'w', 'h',
            'size', 'codec', 'note')
    row = {k: item[k] for k in keep if item.get(k)}
    if len(item['parts']) > 1:
        row['parts'] = len(item['parts'])
    return row


def collect(archive):
    """Everything the page, the PDFs and the spreadsheets show."""
    zone = Zone(archive.timezone)
    data = archive.export_json()
    chats = chats_mod.Conversations(data)
    unplaced = chats.attach(archive.media, lambda t: zone.text(t)[:10])
    order = sorted(chats.chats, key=lambda c: max((m['t'] or 0 for m in chats.chats[c]), default=0),
                   reverse=True)
    index, bodies, where = [], [], {}
    for number, conv in enumerate(order):
        rows = [message_row(m, chats, zone) for m in chats.chats[conv]
                if m['text'] or not m['repeat']]
        for at, row in enumerate(rows):
            for n in row.get('m', ()):
                where.setdefault(n, [number, at])
        bodies.append(rows)
        last = rows[-1] if rows else {}
        index.append({'title': chats.title(conv), 'user': conv, 'group': chats.is_group(conv),
                      'n': len(rows), 'last': last.get('t', ''),
                      'files': sum(len(r.get('m', ())) for r in rows)})
    media = []
    for n, item in enumerate(archive.media):
        row = media_row(item)
        if row.get('from'):
            row['from'] = chats.name(row['from'])
        if n in where:
            row['chat'] = where[n]
        media.append(row)
    return {
        'me': chats.me, 'name': chats.name(chats.me), 'timezone': archive.timezone,
        'made': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'exports': archive.exports, 'problems': archive.problems,
        'chats': index, 'media': media, 'unplaced': unplaced,
        'stats': stats.build(data, chats, archive.media, zone),
        'places': stats.places(data, archive.media, zone),
    }, bodies, stats.more(data, zone)


def write(archive):
    make_thumbs(archive)
    archive.save()
    sr.phase('Writing the pages')
    main, bodies, more = collect(archive)
    view = os.path.join(archive.data_dir, 'view')
    fresh = view + '.new'
    shutil.rmtree(fresh, ignore_errors=True)
    os.makedirs(fresh)

    def put(name, text):
        with open(os.path.join(fresh, name), 'w', encoding='utf-8') as fh:
            fh.write(text)
    put('archive.js', script('SA.main', main))
    put('more.js', script('SA.more', more))
    for number, rows in enumerate(bodies):
        put(f'chat{number}.js', script('SA.chat', [number, rows]))
    for name in ('app.js', 'app.css'):
        shutil.copyfile(os.path.join(HERE, name), os.path.join(fresh, name))
    shutil.copytree(os.path.join(HERE, 'leaflet'), os.path.join(fresh, 'leaflet'))
    shutil.rmtree(view, ignore_errors=True)
    os.replace(fresh, view)
    shutil.copyfile(os.path.join(HERE, 'index.html'), os.path.join(archive.path, 'index.html'))
    print(f'  {len(main["chats"])} chats, {len(main["media"])} files')
    return main


def _read(name):
    with open(os.path.join(HERE, name), encoding='utf-8') as fh:
        return fh.read()


def write_single_pages(archive, only=None):
    """One self-contained page per topic and per chat, to pass on by itself.
    Photos and videos are still loaded from the archive next to it."""
    main, bodies, more = collect(archive)
    folder = os.path.join(archive.path, 'pages')
    os.makedirs(folder, exist_ok=True)
    template, css, js = _read('index.html'), _read('app.css'), _read('app.js')
    written, taken = [], set()

    def put(name, data, chat, page):
        inline = script('SA.main', data) + (script('SA.chat', chat) if chat else '')
        inline = inline.replace('</', '<\\/')
        html = template.replace('<link rel="stylesheet" href="_data/view/app.css">',
                                f'<style>{css}</style>')
        html = html.replace('<script src="_data/view/app.js"></script>', f'<script>{js}</script>')
        html = html.replace('<script src="_data/view/archive.js"></script>',
                            f'<script>SA.only={json.dumps(page)};SA.base="../";\n{inline}</script>')
        path = os.path.join(folder, chats_mod.unique(name + '.html', taken))
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(html)
        written.append(path)

    bare = dict(main, chats=[], places={'memories': [], 'trail': []}, problems=[], unplaced=[])
    if not only:
        put('stats', dict(bare, media=[]), None, 'stats')
        put('media', dict(bare, media=[{k: v for k, v in m.items() if k != 'chat'}
                                       for m in main['media']]), None, 'media')
    empty = {'tiles': [], 'tables': []}
    for number, chat in enumerate(main['chats']):
        if only and not {chat['user'].lower(), chat['title'].lower()} & only:
            continue
        # Only this chat's files go into its page.
        numbers, rows = {}, []
        for row in bodies[number]:
            if row.get('m'):
                row = dict(row, m=[numbers.setdefault(n, len(numbers)) for n in row['m']])
            rows.append(row)
        media = [{k: v for k, v in main['media'][n].items() if k != 'chat'} for n in numbers]
        put('chat_' + chats_mod.safe_name(chat['title']),
            dict(bare, chats=[chat], media=media, stats=empty), [0, rows], 'chats')
    return written
