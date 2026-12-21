"""Write the date and place into a JPEG without re-encoding it."""
import struct


def _ascii(text):
    return text.encode('ascii', 'replace') + b'\0'


def _dms(value):
    value = abs(value)
    deg = int(value)
    minutes = int((value - deg) * 60)
    sec = round(((value - deg) * 60 - minutes) * 60 * 10000)
    return struct.pack('>6I', deg, 1, minutes, 1, sec, 10000)


def _ifd(entries, start):
    """entries: (tag, type, count, bytes). Values over 4 bytes follow the table."""
    table, extra = b'', b''
    data_at = start + 2 + 12 * len(entries) + 4
    for tag, kind, count, value in sorted(entries):
        if len(value) <= 4:
            field = value.ljust(4, b'\0')
        else:
            field = struct.pack('>I', data_at + len(extra))
            extra += value + (b'\0' if len(value) % 2 else b'')
        table += struct.pack('>HHI', tag, kind, count) + field
    return struct.pack('>H', len(entries)) + table + b'\0' * 4 + extra


def build(when, place):
    """EXIF block for a local 'YYYY:MM:DD HH:MM:SS' (or None) and (lat, lon) (or None)."""
    def pointer(n):
        return struct.pack('>I', n)

    def root(exif_at, gps_at):
        entries = []
        if when:
            entries += [(0x0132, 2, len(when) + 1, _ascii(when)), (0x8769, 4, 1, pointer(exif_at))]
        if place:
            entries.append((0x8825, 4, 1, pointer(gps_at)))
        return _ifd(entries, 8)

    exif_at = 8 + len(root(0, 0))
    exif = _ifd([(0x9003, 2, len(when) + 1, _ascii(when)),
                 (0x9004, 2, len(when) + 1, _ascii(when))], exif_at) if when else b''
    gps_at = exif_at + len(exif)
    gps = b''
    if place:
        lat, lon = place
        gps = _ifd([(0, 1, 4, b'\x02\x03\0\0'),
                    (1, 2, 2, b'S\0' if lat < 0 else b'N\0'), (2, 5, 3, _dms(lat)),
                    (3, 2, 2, b'W\0' if lon < 0 else b'E\0'), (4, 5, 3, _dms(lon))], gps_at)
    return b'Exif\0\0MM\0*' + struct.pack('>I', 8) + root(exif_at, gps_at) + exif + gps


def add_to_jpeg(path, when, place):
    """Insert EXIF after the JPEG header. Leaves files that already have some."""
    with open(path, 'rb') as fh:
        data = fh.read()
    if data[:2] != b'\xff\xd8' or b'Exif\0\0' in data[:65536] or not (when or place):
        return False
    pos = 2
    if data[2:4] == b'\xff\xe0':        # keep the JFIF header first
        pos += 2 + struct.unpack('>H', data[4:6])[0]
    block = build(when, place)
    with open(path, 'wb') as fh:
        fh.write(data[:pos] + b'\xff\xe1' + struct.pack('>H', len(block) + 2) + block + data[pos:])
    return True
