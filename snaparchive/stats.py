"""Numbers and tables behind the Stats tab, the spreadsheets and the overview."""
import collections
import re

from . import export

WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
TOP = 15


def _dicts(data, name, key):
    block = data.get(name)
    rows = block.get(key) if isinstance(block, dict) else None
    return [r for r in rows or [] if isinstance(r, dict)] if isinstance(rows, list) else []


def is_status(m):
    return m['kind'].startswith('STATUS')


def _months(first, last):
    y, m = map(int, first.split('-'))
    out = []
    while f'{y:04d}-{m:02d}' <= last:
        out.append(f'{y:04d}-{m:02d}')
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def _table(ident, title, chart, first, labels, series):
    """chart is 'line', 'columns', 'bars' (long names) or None."""
    if chart == 'line' and len(labels) == 1:
        chart = 'columns'       # one month makes no line
    return {'id': ident, 'title': title, 'chart': chart, 'first': first, 'labels': labels,
            'series': [{'name': n, 'values': v} for n, v in series]}


def build(data, chats, media, zone):
    texts, snaps, by_chat = [], [], collections.Counter()
    senders = collections.Counter()
    kinds = collections.Counter()
    for conv, messages in chats.chats.items():
        for m in messages:
            if is_status(m):
                continue
            when = zone.at(m['t']) if m['t'] else None
            (snaps if m['kind'].startswith('SNAP ') else texts).append((when, m['me']))
            by_chat[conv] += 1
            if not m['me'] and m['from']:
                senders[m['from']] += 1
            kinds[KIND_NAMES.get(m['kind'], m['kind'].capitalize() or 'Other')] += 1

    stories = [export.parse_time(e.get('Story Date'))
               for e in _dicts(data, 'story_history', 'Your Story Views')]
    stories = [zone.at(t) for t in stories if t]
    tables = []

    def month_table(ident, title, series):
        months = {w.strftime('%Y-%m') for _, whens in series for w in whens}
        if not months:
            return
        labels = _months(min(months), max(months))
        counted = []
        for name, whens in series:
            c = collections.Counter(w.strftime('%Y-%m') for w in whens)
            counted.append((name, [c[x] for x in labels]))
        tables.append(_table(ident, title, 'line', 'Month', labels, counted))

    def split(rows):
        return [('Sent', [w for w, me in rows if w and me]),
                ('Received', [w for w, me in rows if w and not me])]

    month_table('messages', 'Chat messages per month', split(texts))
    month_table('snaps', 'Snaps per month', split(snaps))
    month_table('stories', 'Story views per month', [('Story views', stories)])

    dated = [m for m in media if re.match(r'\d{4}-\d{2}', m['date'] or '')]
    if dated:
        labels = _months(min(m['date'][:7] for m in dated), max(m['date'][:7] for m in dated))
        series = []
        for source, name in (('memory', 'Memories'), ('chat', 'Chat media')):
            c = collections.Counter(m['date'][:7] for m in dated if m['source'] == source)
            series.append((name, [c[x] for x in labels]))
        tables.append(_table('media', 'Photos and videos per month', 'line', 'Month', labels, series))

    whens = [w for w, _ in texts + snaps if w]
    if whens:
        hours = collections.Counter(w.hour for w in whens)
        days = collections.Counter(w.weekday() for w in whens)
        tables.append(_table('hours', 'Messages and snaps by hour of the day', 'columns', 'Hour',
                             [f'{h:02d}' for h in range(24)],
                             [('Messages and snaps', [hours[h] for h in range(24)])]))
        tables.append(_table('weekdays', 'Messages and snaps by weekday', 'columns', 'Weekday',
                             WEEKDAYS, [('Messages and snaps', [days[d] for d in range(7)])]))
    if by_chat:
        top = by_chat.most_common(TOP)
        tables.append(_table('chats', 'Busiest chats', 'bars', 'Chat',
                             [chats.title(c) for c, _ in top],
                             [('Messages and snaps', [n for _, n in top])]))
    if senders:
        top = senders.most_common(TOP)
        tables.append(_table('senders', 'Who writes you most', 'bars', 'Person',
                             [chats.name(p) for p, _ in top],
                             [('Messages and snaps', [n for _, n in top])]))
    if kinds:
        top = kinds.most_common()
        tables.append(_table('kinds', 'What gets sent', 'bars', 'Kind', [k for k, _ in top],
                             [('Count', [n for _, n in top])]))
    friends = _friend_growth(data, zone)
    if friends:
        tables.append(_table('friends', 'Friends over time', 'line', 'Month', *friends))
    return {'tiles': _tiles(data, chats, media, texts, snaps), 'tables': tables}


KIND_NAMES = {
    'TEXT': 'Text', 'MEDIA': 'Photo or video in chat', 'NOTE': 'Voice message',
    'STICKER': 'Sticker', 'SHARE': 'Shared link or story', 'LOCATION': 'Location',
    'SNAP IMAGE': 'Photo snap', 'SNAP VIDEO': 'Video snap',
}


def _friend_growth(data, zone):
    change = collections.Counter()

    def count(rows, key, step):
        for r in rows:
            t = export.parse_time(r.get(key))
            if t:
                change[zone.at(t).strftime('%Y-%m')] += step
    friends, gone = (_dicts(data, 'friends', k) for k in ('Friends', 'Deleted Friends'))
    count(friends + gone, 'Creation Timestamp', 1)
    count(gone, 'Last Modified Timestamp', -1)
    if not change:
        return None
    labels, total, values = _months(min(change), max(change)), 0, []
    for month in labels:
        total += change[month]
        values.append(max(total, 0))
    return labels, [('Friends', values)]


def _tiles(data, chats, media, texts, snaps):
    video = [m for m in media if m['type'] == 'video']
    seconds = sum(m.get('dur', 0) for m in video)
    tiles = [
        ('Chats', len(chats.chats)), ('Messages', len(texts)), ('Snaps', len(snaps)),
        ('Photos', sum(m['type'] == 'image' for m in media)), ('Videos', len(video)),
        ('Minutes of video', round(seconds / 60)),
        ('Videos put back together', sum(len(m['parts']) > 1 for m in media)),
        ('Voice messages', sum(m['type'] == 'audio' for m in media)),
        ('Friends', len(_dicts(data, 'friends', 'Friends'))),
    ]
    talk = data.get('talk_history')
    if isinstance(talk, dict):
        calls = sum(len(v) for k, v in talk.items() if k in (
            'Outgoing Calls', 'Incoming Calls', 'Completed Calls') and isinstance(v, list))
        tiles.append(('Calls', calls))
    ranking = data.get('ranking')
    score = ranking.get('Statistics') if isinstance(ranking, dict) else None
    if isinstance(score, dict) and str(score.get('Snapscore') or '').strip():
        tiles.append(('Snapscore', str(score['Snapscore'])))
    return [[name, value] for name, value in tiles if value]


def places(data, media, zone):
    """Points for the map: saved memories and the location history."""
    memories = []
    for n, m in enumerate(media):
        if m.get('place'):
            memories.append([*m['place'], m['date'], n])
    used = {(round(p[0], 5), round(p[1], 5)) for p in memories}
    for e in _dicts(data, 'memories_history', 'Saved Media'):
        p = export.parse_place(e.get('Location') or '')
        if p and (round(p[0], 5), round(p[1], 5)) not in used:
            t = export.parse_time(e.get('Date'))
            memories.append([*p, zone.text(t)[:10], None])
    trail = []
    block = data.get('location_history')
    for e in (block.get('Location History') or []) if isinstance(block, dict) else []:
        if isinstance(e, list) and len(e) == 2:
            t, p = export.parse_time(e[0]), export.parse_place(e[1])
        elif isinstance(e, dict):
            values = [str(v) for v in e.values()]
            t = next(filter(None, map(export.parse_time, values)), None)
            p = next(filter(None, map(export.parse_place, values)), None)
        else:
            continue
        if t and p:
            trail.append([*p, zone.text(t)])
    return {'memories': sorted(memories, key=lambda p: p[2]), 'trail': sorted(trail, key=lambda p: p[2])}


SHOWN_ELSEWHERE = {'chat_history', 'snap_history', 'memories_history', 'location_history'}


def more(data, zone):
    """Everything else in the export as plain tables, whatever it is."""
    out = []

    def cell(v):
        if isinstance(v, (dict, list)):
            return '; '.join(f'{k}: {cell(x)}' for k, x in v.items()) if isinstance(v, dict) \
                else ', '.join(cell(x) for x in v)
        text = '' if v is None else str(v)
        t = export.parse_time(text) if text.endswith(' UTC') else None
        return zone.text(t) if t else text

    def walk(title, value):
        if isinstance(value, dict):
            plain = [[k, cell(v)] for k, v in value.items()
                     if not isinstance(v, (dict, list)) and v not in ('', None)]
            if plain:
                out.append({'title': title, 'head': ['', ''], 'rows': plain})
            for k, v in value.items():
                if isinstance(v, (dict, list)) and v:
                    walk(f'{title}: {k}' if k else title, v)
        elif isinstance(value, list) and all(isinstance(r, dict) for r in value):
            head = list(dict.fromkeys(k for r in value for k in r))
            out.append({'title': title, 'head': head,
                        'rows': [[cell(r.get(k)) for k in head] for r in value]})
        elif isinstance(value, list):
            out.append({'title': title, 'head': [''],
                        'rows': [r if isinstance(r, list) and all(isinstance(c, str) for c in r)
                                 else [cell(r)] for r in value]})
    for name in sorted(data):
        if name not in SHOWN_ELSEWHERE:
            walk(name.replace('_', ' ').capitalize(), data[name])
    return out
