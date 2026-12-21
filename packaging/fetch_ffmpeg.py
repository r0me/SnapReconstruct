#!/usr/bin/env python3
"""Download static ffmpeg + ffprobe builds for the release bundle.

Used by .github/workflows/release.yml. Standard library only so it runs the
same on the Windows, macOS and Linux build machines.

    python packaging/fetch_ffmpeg.py <platform> <dest_dir>

platform: windows-x64 | macos-arm64 | macos-x64 | linux-x64
"""
import io
import os
import shutil
import stat
import sys
import tarfile
import urllib.request
import zipfile

BTBN = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/'
RIEDL = 'https://ffmpeg.martin-riedl.de/redirect/latest/macos/{arch}/release/{tool}.zip'

SOURCES = {
    # one archive holding both tools (+ LICENSE.txt)
    'windows-x64': [BTBN + 'ffmpeg-master-latest-win64-gpl.zip'],
    'linux-x64': [BTBN + 'ffmpeg-master-latest-linux64-gpl.tar.xz'],
    # one signed, notarized zip per tool
    'macos-arm64': [RIEDL.format(arch='arm64', tool=t) for t in ('ffmpeg', 'ffprobe')],
    'macos-x64': [RIEDL.format(arch='amd64', tool=t) for t in ('ffmpeg', 'ffprobe')],
}

NOTICE = """\
ffmpeg and ffprobe in this folder are unmodified third-party builds of FFmpeg
(https://ffmpeg.org), licensed under the GNU GPL v3 or later. They are run as
separate programs by snapreconstruct (MIT licensed) and are included only so
you don't have to install them yourself.

Build used: {url}
FFmpeg source code: https://ffmpeg.org/download.html#get-sources
GPL text: https://www.gnu.org/licenses/gpl-3.0.txt
"""


def download(url):
    print(f'downloading {url}', flush=True)
    req = urllib.request.Request(url, headers={'User-Agent': 'snapreconstruct-build'})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.geturl(), r.read()


def members(blob, url):
    """Yield (basename, fileobj) for every file in a zip or tar.xz archive."""
    if url.endswith('.tar.xz'):
        with tarfile.open(fileobj=io.BytesIO(blob), mode='r:xz') as tf:
            for m in tf.getmembers():
                if m.isfile():
                    yield os.path.basename(m.name), tf.extractfile(m)
    else:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            for name in zf.namelist():
                if not name.endswith('/'):
                    with zf.open(name) as fh:
                        yield os.path.basename(name), fh


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in SOURCES:
        sys.exit(__doc__)
    plat, dest = sys.argv[1], sys.argv[2]
    ext = '.exe' if plat.startswith('windows') else ''
    wanted = {'ffmpeg' + ext, 'ffprobe' + ext}
    os.makedirs(dest, exist_ok=True)
    found, used = set(), []
    for url in SOURCES[plat]:
        final_url, blob = download(url)
        # record the versioned URL a "latest" link redirected to, unless it is
        # a signed CDN link (those carry a query string and expire)
        used.append(final_url if '?' not in final_url else url)
        for base, fh in members(blob, url):
            if base in wanted:
                out = os.path.join(dest, base)
                with open(out, 'wb') as o:
                    shutil.copyfileobj(fh, o)
                os.chmod(out, os.stat(out).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                found.add(base)
            elif base == 'LICENSE.txt':
                with open(os.path.join(dest, 'FFMPEG-LICENSE.txt'), 'wb') as o:
                    shutil.copyfileobj(fh, o)
    missing = wanted - found
    if missing:
        sys.exit(f'not found in downloaded archives: {sorted(missing)}')
    with open(os.path.join(dest, 'FFMPEG-NOTICE.txt'), 'w') as fh:
        fh.write(NOTICE.format(url='\n            '.join(used)))
    print(f'ok: {sorted(found)} -> {dest}')


if __name__ == '__main__':
    main()
