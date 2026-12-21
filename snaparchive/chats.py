"""Conversations: who said what, and which message each media file belongs to."""
import bisect
import collections
import os

from .export import entry_time

FRIEND_LISTS = ('Friends', 'Friend Requests Sent', 'Blocked Users', 'Deleted Friends',
                'Pending Requests', 'Ignored Snapchatters')
MATCH_S = 120         # a video without a Media ID belongs to a message this close
SAME_VIDEO_S = 600    # segments of one video can be separate messages in a row
SEGMENT_S = 15        # ... sent this close together
MEDIA_KINDS = {'MEDIA'}
VIDEO_KINDS = {'VIDEO', 'SNAP VIDEO'}
IMAGE_KINDS = {'IMAGE', 'SNAP IMAGE'} | VIDEO_KINDS


def own_username(data):
    account = data.get('account')
    basic = account.get('Basic Information') if isinstance(account, dict) else None
    return str(basic.get('Username') or '') if isinstance(basic, dict) else ''


def display_names(data):
    names = {}
    friends = data.get('friends')
    for section in FRIEND_LISTS:
        for f in (friends.get(section) or []) if isinstance(friends, dict) else []:
            if isinstance(f, dict) and f.get('Username') and f.get('Display Name'):
                names.setdefault(f['Username'], str(f['Display Name']))
    return names


def media_ids(message):
    return [i.strip() for i in str(message.get('Media IDs') or '').split('|') if i.strip()]


class Conversations:
    def __init__(self, data):
        self.me = own_username(data)
        self.names = display_names(data)
        self.chats = {}         # id -> list of messages, oldest first
        for source in ('chat_history', 'snap_history'):
            history = data.get(source)
            for conv, entries in history.items() if isinstance(history, dict) else ():
                for e in entries if isinstance(entries, list) else ():
                    if isinstance(e, dict):
                        self.chats.setdefault(conv, []).append(self._message(e, source))
        for messages in self.chats.values():
            messages.sort(key=lambda m: m['t'] or 0)

    def _message(self, e, source):
        kind = str(e.get('Media Type') or '').upper()
        return {
            't': entry_time(e),
            'from': str(e.get('From') or ''),
            'me': bool(e.get('IsSender')) or bool(self.me and e.get('From') == self.me),
            'kind': 'SNAP ' + kind if source == 'snap_history' else kind,
            'text': str(e.get('Content') or ''),
            'title': str(e.get('Conversation Title') or ''),
            'saved': bool(e.get('IsSaved')),
            'ids': media_ids(e),
            'media': [],
        }

    def name(self, user):
        return self.names.get(user, user)

    def title(self, conv):
        messages = self.chats.get(conv, [])
        for m in reversed(messages):
            if m['title']:
                return m['title']
        if conv in self.names:
            return self.names[conv]
        people = collections.Counter(m['from'] for m in messages if m['from'] and not m['me'])
        others = [self.name(p) for p, _ in people.most_common()]
        if len(others) > 1 or (others and len(conv) == 36 and conv.count('-') == 4):
            more = f' and {len(others) - 3} more' if len(others) > 3 else ''
            return ', '.join(others[:3]) + more
        return conv

    def is_group(self, conv):
        messages = self.chats.get(conv, [])
        return (any(m['title'] for m in messages)
                or len({m['from'] for m in messages if not m['me']}) > 1)

    def index(self):
        """Media ID -> (conversation, message), first message wins."""
        return IdIndex((i, (conv, m)) for conv, messages in self.chats.items()
                       for m in messages for i in m['ids'])

    def media_events(self, images=False):
        """(time, conversation, message) of everything that carried media."""
        kinds = MEDIA_KINDS | (IMAGE_KINDS if images else VIDEO_KINDS)
        return sorted(((m['t'], conv, m) for conv, messages in self.chats.items()
                       for m in messages if m['t'] and m['kind'] in kinds),
                      key=lambda e: e[0])

    def attach(self, media, day_of):
        """Put each archived file on the message it was sent with. By Media ID
        where that works, then videos by their recording time, then what is
        left by day. Returns the files that fit nowhere."""
        by_id = IdIndex((i, n) for n, item in enumerate(media) for i in item['ids'])
        placed = set()
        for messages in self.chats.values():
            shown = {}   # file -> when this conversation last showed it
            for m in messages:
                m.update(media=[], repeat=False, guess='')
                for i in m['ids']:
                    n = by_id.get(i)
                    if n is None or n in m['media']:
                        continue
                    placed.add(n)
                    key, now = (n, m['from']), m['t'] or 0
                    if key in shown and now - shown[key] < SAME_VIDEO_S:
                        m['repeat'] = True     # another segment of the video just shown
                    else:
                        m['media'].append(n)
                    shown[key] = now

        def is_open(m):
            return not m['media'] and not m['repeat']

        rest = [n for n, i in enumerate(media) if i['source'] == 'chat' and n not in placed]
        placed |= self._attach_by_time(media, [n for n in rest if media[n]['exact']], is_open)
        placed |= self._attach_by_day(media, [n for n in rest if n not in placed], is_open, day_of)
        return [n for n in rest if n not in placed]

    def _attach_by_time(self, media, rest, is_open):
        events = [e for e in self.media_events() if is_open(e[2])]
        times = [e[0] for e in events]
        pairs = []
        for n in rest:
            t = media[n]['t']
            for k in range(bisect.bisect_left(times, t - MATCH_S),
                           bisect.bisect_right(times, t + MATCH_S)):
                pairs.append((abs(times[k] - t), n, k))
        used, homes = set(), {}
        for _, n, k in sorted(pairs):          # closest pairs first
            t, conv, m = events[k]
            parts = len(media[n]['parts'])
            sent_to = max(1, len(media[n]['ids']) // parts)     # copies found in the export
            if k in used or conv in homes.get(n, ()) or len(homes.get(n, ())) >= sent_to:
                continue
            homes.setdefault(n, set()).add(conv)
            used.add(k)
            m['media'].append(n)
            m['guess'] = 'time'
            # Each segment of a split video can be a message of its own.
            around = [j for j in range(bisect.bisect_left(times, t - SEGMENT_S),
                                       bisect.bisect_right(times, t + SEGMENT_S))
                      if j not in used and events[j][1] == conv and events[j][2]['from'] == m['from']]
            for j in sorted(around, key=lambda j: abs(times[j] - t))[:parts - 1]:
                events[j][2]['repeat'] = True
                used.add(j)
        placed = set(homes)
        return placed

    def _attach_by_day(self, media, rest, is_open, day_of):
        """A photo only carries the day it was sent. If one conversation alone
        is missing media that day, the photo belongs there."""
        open_on = {}
        for t, conv, m in self.media_events(images=True):
            if is_open(m):
                open_on.setdefault(day_of(t), {}).setdefault(conv, []).append(m)
        placed = set()
        for n in rest:
            candidates = open_on.get(media[n]['date'], {})
            if len(candidates) != 1:
                continue
            slots, = candidates.values()
            slot = next((m for m in slots if is_open(m)), slots[-1])
            slot['media'].append(n)
            slot['guess'] = 'day'
            placed.add(n)
        return placed


class IdIndex:
    """Looks up Media IDs. File names are not always the exact ID: characters
    a file name cannot hold are replaced, and long IDs can be cut off."""
    MIN_PREFIX = 24

    def __init__(self, pairs):
        self.exact = {}
        for ident, value in pairs:
            key = self._key(ident)
            if key:
                self.exact.setdefault(key, value)
        self.keys = sorted(self.exact)

    @staticmethod
    def _key(ident):
        return ''.join(c for c in ident if c.isalnum())

    def get(self, ident):
        key = self._key(ident)
        if not key:
            return None
        if key in self.exact:
            return self.exact[key]
        if len(key) < self.MIN_PREFIX:
            return None
        at = bisect.bisect_left(self.keys, key)
        longer = [k for k in self.keys[at:at + 2] if k.startswith(key)]
        if len(longer) == 1:
            return self.exact[longer[0]]
        if at and len(self.keys[at - 1]) >= self.MIN_PREFIX and key.startswith(self.keys[at - 1]):
            return self.exact[self.keys[at - 1]]
        return None


def closest_event(events, t):
    if not events or t is None:
        return None
    best = min(events, key=lambda e: abs(e[0] - t))
    return best if abs(best[0] - t) <= MATCH_S else None


def safe_name(text, fallback='unknown'):
    """A file name part that is legal on every system."""
    cleaned = ''.join(c if c.isalnum() or c in '-_.' else '_' for c in text).strip('._')[:60]
    if cleaned.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', 'COM1', 'LPT1'}:
        cleaned = '_' + cleaned
    return cleaned or fallback


def unique(name, taken):
    base, ext = os.path.splitext(name)
    cand, n = name, 2
    while cand.lower() in taken:
        cand = f'{base}_{n}{ext}'
        n += 1
    taken.add(cand.lower())
    return cand
