"""Local folder browsing; mount only folders explicitly selected by the operator."""
from __future__ import annotations
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
from urllib.request import urlopen, url2pathname
from urllib.parse import urlsplit


def compose_args(root):
    args = ['docker', 'compose', '--env-file', str(root / '.env'), '-f', str(root / 'compose.yaml')]
    override = root / '.host' / 'mounts.json'
    if override.exists():
        args += ['-f', str(override)]
    return args


def folder_path(value):
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Choose a folder or paste its Windows path first.')
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        value = value[1:-1].strip()
    if value.lower().startswith('file:'):
        parsed = urlsplit(value)
        value = url2pathname(('//' + parsed.netloc if parsed.netloc and parsed.netloc != 'localhost' else '') + parsed.path)
    elif '://' in value:
        raise ValueError('Use a folder path such as D:\\Photos\\School, rather than a website link.')
    path = Path(os.path.expandvars(value)).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError('Choose a folder, rather than a file.')
    return path


class FolderHost:
    def __init__(self, root, app_port=8787):
        self.root, self.app_port = Path(root).resolve(), app_port
        self.lock = threading.Lock()
        self.allowed_origins = {f'http://127.0.0.1:{app_port}', f'http://localhost:{app_port}'}

    def state(self):
        with urlopen(f'http://127.0.0.1:{self.app_port}/api/state', timeout=5) as response:
            return json.load(response)

    def mount(self, folder):
        path = folder_path(folder)
        if not path.is_dir() or (self.root.parent).is_relative_to(path):
            raise ValueError('Choose a school photo folder that does not contain the application workspace.')
        directory = self.root / '.host'
        directory.mkdir(exist_ok=True)
        registry_path = directory / 'folders.json'
        folders = json.loads(registry_path.read_text(encoding='utf-8')) if registry_path.exists() else {}
        key = next((key for key, value in folders.items() if value == str(path)), None)
        if key:
            return {'dataset': key, 'path': str(path)}
        if any(j['status'] in ('running', 'queued') for j in self.state()['jobs']):
            raise ValueError('Finish or pause school processing before choosing another folder.')
        key = secrets.token_hex(8)
        folders[key] = str(path)
        override = {'services': {'photo-desk': {'volumes': [
            {'type': 'bind', 'source': value, 'target': '/input/' + key, 'read_only': True} for key, value in folders.items()]}}}
        (directory / 'mounts.json').write_text(json.dumps(override), encoding='utf-8')
        try:
            subprocess.run([*compose_args(self.root), 'up', '-d', '--no-build'], cwd=self.root, check=True,
                           capture_output=True, timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            for _ in range(60):
                try:
                    self.state()
                    break
                except OSError:
                    time.sleep(.5)
            else:
                raise ValueError('The local app did not restart after selecting the folder.')
        except Exception:
            folders.pop(key)
            if folders:
                previous = {'services': {'photo-desk': {'volumes': [{'type': 'bind', 'source': value, 'target': '/input/' + name, 'read_only': True} for name, value in folders.items()]}}}
                (directory / 'mounts.json').write_text(json.dumps(previous), encoding='utf-8')
            else:
                (directory / 'mounts.json').unlink(missing_ok=True)
            raise ValueError('Docker could not open this folder. Check Docker Desktop file sharing and try again.')
        registry_path.write_text(json.dumps(folders), encoding='utf-8')
        return {'dataset': key, 'path': str(path)}

    def browse(self, value=None):
        if not value:
            drives = os.listdrives() if hasattr(os, 'listdrives') else ([f'{letter}:\\' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'] if os.name == 'nt' else ['/'])
            available = []
            for drive in drives:
                try:
                    if Path(drive).is_dir():
                        available.append({'name': drive, 'path': drive})
                except OSError:
                    continue
            return {'path': '', 'parent': None, 'folders': available}
        path = folder_path(value)
        folders = []
        try:
            for child in path.iterdir():
                try:
                    if child.is_dir() and not child.is_symlink() and not (hasattr(child, 'is_junction') and child.is_junction()):
                        folders.append({'name': child.name, 'path': str(child)})
                except OSError:
                    continue
        except PermissionError:
            raise ValueError('Windows does not allow access to this folder. Choose another folder.')
        return {'path': str(path), 'parent': str(path.parent) if path.parent != path else '',
                'folders': sorted(folders, key=lambda row: row['name'].casefold())}


def handler_for(host):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, value, status=200):
            data = json.dumps(value).encode()
            self.send_response(status)
            origin = self.headers.get('Origin')
            if origin in host.allowed_origins:
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'X-Workflow-Token, Content-Type')
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_json({}, 200 if self.headers.get('Origin') in host.allowed_origins else 403)

        def do_GET(self):
            self.send_json({'available': True, 'version': 2, 'app_port': host.app_port} if self.path == '/health' else {'error': 'Not found'}, 200 if self.path == '/health' else 404)

        def do_POST(self):
            try:
                if self.headers.get('Origin') not in host.allowed_origins or self.headers.get('Host', '').split(':')[0] not in ('127.0.0.1', 'localhost'):
                    raise ValueError('Open the folder picker from the local Photo Desk app.')
                if self.path not in ('/choose-folder', '/browse-folders') or not secrets.compare_digest(self.headers.get('X-Workflow-Token', ''), host.state()['token']):
                    raise ValueError('Reload Photo Desk before choosing a folder.')
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length < 8192:
                    raise ValueError('Invalid folder request.')
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError('Invalid folder request.')
                if self.path == '/browse-folders':
                    return self.send_json(host.browse(payload.get('path')))
                if not host.lock.acquire(blocking=False):
                    raise ValueError('A folder is currently being attached. Please wait a moment and try again.')
                try:
                    if any(j['status'] in ('running', 'queued') for j in host.state()['jobs']):
                        raise ValueError('Finish or pause school processing before selecting folders.')
                    result = host.mount(payload.get('path'))
                finally:
                    host.lock.release()
                self.send_json(result)
            except Exception as error:
                self.send_json({'error': str(error)}, 400)
    return Handler


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=str(Path(__file__).parent))
    parser.add_argument('--app-port', type=int, default=8787)
    args = parser.parse_args()
    ThreadingHTTPServer(('127.0.0.1', 8786), handler_for(FolderHost(args.root, args.app_port))).serve_forever()
