"""Looking at an archive from a phone or another computer at home."""
import base64
import functools
import hashlib
import hmac
import http.server
import os
import re
import socket

from .library import warn

USER = 'snap'
PORT = 7788


class Handler(http.server.SimpleHTTPRequestHandler):
    """Read-only files, an optional password, and byte ranges, without which
    phones refuse to play or seek in videos."""
    password = None
    remaining = None
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      '.js': 'text/javascript', '.mp4': 'video/mp4', '.m4a': 'audio/mp4',
                      '.webp': 'image/webp', '.avif': 'image/avif', '.mov': 'video/quicktime'}

    def _allowed(self):
        if self.password is None:
            return True
        want = 'Basic ' + base64.b64encode(f'{USER}:{self.password}'.encode()).decode()
        if hmac.compare_digest(self.headers.get('Authorization', '').encode(), want.encode()):
            return True
        self.send_response(401)
        self.send_header('WWW-Authenticate', 'Basic realm="Snapchat archive", charset="UTF-8"')
        self.send_header('Content-Length', '0')
        self.end_headers()
        return False

    def do_GET(self):
        if self._allowed():
            super().do_GET()

    def do_HEAD(self):
        if self._allowed():
            super().do_HEAD()

    def send_head(self):
        self.remaining = None
        path = self.translate_path(self.path)
        root = os.path.realpath(self.directory)
        if os.path.commonpath([root, os.path.realpath(path)]) != root:
            self.send_error(404)
            return None
        m = re.match(r'bytes=(\d*)-(\d*)$', self.headers.get('Range', ''))
        if not m or not any(m.groups()) or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        if m.group(1):
            start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
        else:
            start, end = max(0, size - int(m.group(2))), size - 1
        if start > end:
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{size}')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return None
        fh = open(path, 'rb')
        fh.seek(start)
        self.remaining = end - start + 1
        self.send_response(206)
        self.send_header('Content-Type', self.guess_type(path))
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(self.remaining))
        self.end_headers()
        return fh

    def end_headers(self):
        self.send_header('Accept-Ranges', 'bytes')
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)

    def copyfile(self, source, outputfile):
        left = self.remaining
        try:
            while left is None or left > 0:
                block = source.read(1 << 16 if left is None else min(1 << 16, left))
                if not block:
                    break
                outputfile.write(block)
                left = None if left is None else left - len(block)
        except ConnectionError:
            pass          # the browser stopped the video

    def log_message(self, *args):
        pass


def own_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1', 9))      # picks the outgoing interface, sends nothing
            return s.getsockname()[0]
    except OSError:
        return 'this-computer'


def make_server(archive, port, password, only_here=False):
    handler = type('H', (Handler,), {'password': password})
    return http.server.ThreadingHTTPServer(
        ('127.0.0.1' if only_here else '', port), functools.partial(handler, directory=archive.path))


def serve(archive, port, password, only_here):
    server = make_server(archive, port, password, only_here)
    host = 'localhost' if only_here else own_address()
    print(f'Your archive is at  http://{host}:{port}')
    if password is not None:
        print(f'User name: {USER}, with the password you chose')
    if not only_here:
        warn('Everyone on your network can reach this address. Do not open the port on your router.')
    print('Press Ctrl+C to stop.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nstopped')
    finally:
        server.server_close()


def write_docker(archive, port, password):
    """docker-compose.yml and an nginx config next to the archive's pages."""
    folder = os.path.join(archive.path, 'docker')
    os.makedirs(folder, exist_ok=True)
    auth, mounts = '', ''
    if password is not None:
        salt = os.urandom(8)
        digest = base64.b64encode(hashlib.sha1(password.encode() + salt).digest() + salt).decode()
        path = os.path.join(folder, 'htpasswd')
        with open(path, 'w') as fh:
            fh.write(f'{USER}:{{SSHA}}{digest}\n')
        auth = '    auth_basic "Snapchat archive";\n    auth_basic_user_file /etc/nginx/htpasswd;\n'
        mounts = '      - ./htpasswd:/etc/nginx/htpasswd:ro\n'
    with open(os.path.join(folder, 'nginx.conf'), 'w') as fh:
        fh.write(f'server {{\n    listen 80;\n    root /archive;\n{auth}'
                 '    location /docker/ { return 404; }\n    location /_data/export/ { return 404; }\n}\n')
    with open(os.path.join(folder, 'docker-compose.yml'), 'w') as fh:
        fh.write('services:\n  snapchat-archive:\n    image: nginx:alpine\n    restart: unless-stopped\n'
                 f'    ports:\n      - "{port}:80"\n    volumes:\n      - ..:/archive:ro\n'
                 f'      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro\n{mounts}')
    return os.path.join(folder, 'docker-compose.yml')
