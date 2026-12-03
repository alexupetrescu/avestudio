"""Local browser app. No website connections, imports, scans or matching on startup."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import mimetypes
import os
import re
from pathlib import Path
import secrets
import tempfile
import threading
import zipfile
from urllib.parse import parse_qs, urlsplit

from .bundles import MAX_ARCHIVE, MAX_MEMBER, read_bundle
from .service import Workflow, within
from .recognition import MODEL

STATIC = Path(__file__).parent / 'static'


def handler_for(workflow):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = 'AVEPhotoDesk/1'

        def log_message(self, format, *args):
            # Do not log filenames, child identities or reference URLs.
            pass

        def send_headers(self, status=200, content_type='application/json', length=None):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self' http://127.0.0.1:8786; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if length is not None:
                self.send_header('Content-Length', str(length))
            self.end_headers()

        def json(self, value, status=200):
            content = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            self.send_headers(status, length=len(content))
            self.wfile.write(content)

        def allowed(self, mutation=False):
            host = self.headers.get('Host', '')
            if urlsplit('http://' + host).hostname not in ('localhost', '127.0.0.1', '::1'):
                raise PermissionError('Open the app through localhost or 127.0.0.1.')
            origin = self.headers.get('Origin')
            if origin and origin not in ('http://' + host, 'https://' + host):
                raise PermissionError('Cross-site requests are not allowed.')
            if mutation and not secrets.compare_digest(self.headers.get('X-Workflow-Token', ''), token):
                raise PermissionError('Reload the app before making changes.')

        def body(self, maximum=2 * 1024 * 1024):
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= maximum:
                raise ValueError('Request is empty or exceeds the supported size.')
            content = self.rfile.read(length)
            if len(content) != length:
                raise ValueError('Upload was interrupted.')
            return json.loads(content)

        def do_GET(self):
            try:
                self.allowed()
                url = urlsplit(self.path)
                parts = url.path.strip('/').split('/')
                if url.path == '/api/state':
                    return self.json({'token': token, 'jobs': workflow.store.list(),
                                      'input': str(workflow.source), 'output': str(workflow.output),
                                      'database': str(workflow.store.database),
                                      'engine': {'model': MODEL, 'name': 'YuNet + SFace', 'fees': 'none', 'processing': 'local CPU'},
                                      'device': workflow.engine.device if workflow.engine else 'Not loaded'})
                if len(parts) == 3 and parts[:2] == ['api', 'jobs']:
                    return self.json(workflow.job(parts[2]))
                if len(parts) == 4 and parts[:2] == ['api', 'jobs'] and parts[3] == 'print-plan':
                    job = workflow.store.get(parts[2])
                    assets = workflow.store.assets(parts[2])
                    plan, issues = workflow.print_plan(job, assets)
                    from .print_choices import choices
                    return self.json({'plan': plan, 'issues': issues, 'choices': choices(job, assets)})
                if len(parts) == 5 and parts[:2] == ['api', 'jobs'] and parts[3] in ('preview', 'reference'):
                    job = workflow.store.get(parts[2])
                    if parts[3] == 'preview':
                        asset = workflow.store.asset(parts[2], parts[4])
                        source = workflow.source_path(job, asset)
                        cache_key = asset['sha256']
                    else:
                        reference = next((r for r in workflow.effective_references(job) if r['id'] == parts[4]), None)
                        if not reference or not reference.get('image'):
                            raise ValueError('This reference has a vector only.')
                        source = workflow.reference_path(job, reference)
                        cache_key = reference['sha256']
                    # Preview derivatives live only in private workspace, never in input/output.
                    thumbnail = workflow.store.root / 'previews' / (cache_key + '.jpg')
                    if not thumbnail.exists():
                        from PIL import Image, ImageOps
                        thumbnail.parent.mkdir(parents=True, exist_ok=True)
                        with Image.open(source) as image:
                            preview = ImageOps.exif_transpose(image).convert('RGB')
                            preview.thumbnail((900, 900))
                            buffer = BytesIO()
                            preview.save(buffer, format='JPEG', quality=85)
                        content = buffer.getvalue()
                        temporary = thumbnail.with_name(thumbnail.name + '.' + secrets.token_hex(4))
                        temporary.write_bytes(content)
                        os.replace(temporary, thumbnail)
                    return self.file(thumbnail, 'image/jpeg')
                if url.path == '/api/folders':
                    relative = parse_qs(url.query).get('path', ['.'])[0]
                    directory = within(workflow.source, relative)
                    if not directory.is_dir():
                        raise ValueError('Input folder is unavailable.')
                    folders = []
                    for path in sorted(directory.iterdir()):
                        if path.is_dir() and not path.is_symlink() and not (hasattr(path, 'is_junction') and path.is_junction()):
                            folders.append({'name': path.name, 'path': path.relative_to(workflow.source).as_posix()})
                    return self.json({'path': relative, 'folders': folders})
                if url.path in ('/', '/app.js', '/style.css', '/references.css', '/library.css', '/schools.js', '/schools.css', '/resync.js', '/website.js', '/assignments.js', '/assignment-board.js', '/assignment-board.css', '/print-choices.js', '/print-choices.css'):
                    name = 'index.html' if url.path == '/' else url.path[1:]
                    return self.file(STATIC / name, mimetypes.guess_type(name)[0] or 'application/octet-stream')
                if url.path == '/ave-theme.css':
                    return self.file(STATIC.parent.parent / 'static' / 'admin' / 'css' / 'ave-theme.css', 'text/css')
                if url.path == '/brand.css':
                    return self.file(STATIC / 'brand.css', 'text/css')
                if url.path == '/fonts.css':
                    return self.file(STATIC / 'fonts.css', 'text/css')
                if re.fullmatch(r'/fonts/[a-f0-9]{16}\.woff2', url.path):
                    return self.file(STATIC / url.path.lstrip('/'), 'font/woff2')
                self.json({'error': 'Not found.'}, 404)
            except PermissionError as error:
                self.json({'error': str(error)}, 403)
            except (ValueError, KeyError, OSError, json.JSONDecodeError) as error:
                self.json({'error': str(error)}, 400)

        def file(self, path, content_type):
            self.send_headers(content_type=content_type, length=path.stat().st_size)
            with path.open('rb') as source:
                while content := source.read(1024 * 1024):
                    self.wfile.write(content)

        def do_POST(self):
            try:
                self.allowed(mutation=True)
                url = urlsplit(self.path)
                parts = url.path.strip('/').split('/')
                if parts == ['api', 'website', 'catalog']:
                    from . import website
                    return self.json(website.catalog(self.body()))
                if parts == ['api', 'website', 'export']:
                    from . import website
                    payload = self.body()
                    with tempfile.TemporaryFile() as stream:
                        size = website.download(payload, stream)
                        with zipfile.ZipFile(stream) as archive:
                            read_bundle(archive)
                        stream.seek(0)
                        self.send_headers(content_type='application/zip', length=size)
                        while block := stream.read(1024 * 1024):
                            self.wfile.write(block)
                    return
                if parts == ['api', 'process-schools']:
                    workflow.store.enqueue_many(self.body().get('ids', []), 'process')
                    return self.json({'ok': True})
                if parts in (['api', 'import'], ['api', 'inspect']) or (len(parts) == 4 and parts[:2] == ['api', 'jobs'] and parts[3] in ('import', 'resync-preview', 'resync')):
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= MAX_ARCHIVE:
                        raise ValueError('Choose a website ZIP export smaller than 1 GiB.')
                    with tempfile.TemporaryFile() as stream:
                        remaining = length
                        while remaining:
                            block = self.rfile.read(min(1024 * 1024, remaining))
                            if not block:
                                raise ValueError('Import upload was interrupted.')
                            stream.write(block)
                            remaining -= len(block)
                        stream.seek(0)
                        if len(parts) == 4 and parts[3] in ('resync-preview', 'resync'):
                            from .resync import resync_bundle
                            return self.json(resync_bundle(workflow, parts[2], stream, apply=parts[3] == 'resync',
                                expected=parse_qs(url.query).get('expected', [None])[0]))
                        if parts == ['api', 'inspect']:
                            with zipfile.ZipFile(stream) as archive:
                                document = read_bundle(archive)
                            return self.json({'classes': [{**{k: c.get(k, '') for k in ('id', 'name', 'school', 'school_id', 'session')},
                                'children': sum(child['class_id'] == c['id'] for child in document['children'])} for c in document['classes']]})
                        identifier = workflow.import_bundle(stream, parts[2] if len(parts) == 4 else None, parse_qs(url.query).get('school', [None])[0])
                    return self.json({'id': identifier})
                if len(parts) >= 4 and parts[:2] == ['api', 'jobs']:
                    identifier, action = parts[2:4]
                    if action == 'configure':
                        workflow.configure(identifier, self.body())
                    elif action == 'print-choices':
                        from .print_choices import apply_choices
                        return self.json(apply_choices(workflow, identifier, self.body()))
                    elif action == 'approve-scope':
                        from .classroom_review import approve_scope
                        approve_scope(workflow, identifier, self.body())
                    elif action == 'add-to-child':
                        from .classroom_review import add_to_child
                        return self.json({'added': add_to_child(workflow, identifier, self.body())})
                    elif action == 'remove-child' and len(parts) == 5:
                        from .classroom_review import remove_child
                        remove_child(workflow, identifier, parts[4], self.body())
                    elif action in ('scan', 'match', 'pilot', 'export', 'check_references', 'process', 'recheck_designs'):
                        workflow.start(identifier, action)
                    elif action == 'reference' and len(parts) == 5:
                        if self.headers.get('Content-Type', '').startswith('application/json'):
                            payload = self.body()
                            workflow.replace_reference(identifier, parts[4], asset_id=payload.get('asset_id'), skipped=payload.get('skipped'))
                        else:
                            length = int(self.headers.get('Content-Length', '0'))
                            if not 0 < length <= MAX_MEMBER:
                                raise ValueError('Choose a portrait no larger than 64 MB.')
                            content = self.rfile.read(length)
                            if len(content) != length:
                                raise ValueError('Portrait upload was interrupted.')
                            workflow.replace_reference(identifier, parts[4], content=content)
                    elif action == 'pause':
                        workflow.store.update(identifier, pause=1)
                    elif action == 'review' and len(parts) == 5:
                        workflow.review(identifier, parts[4], self.body())
                    else:
                        raise ValueError('Unknown operation.')
                    return self.json({'ok': True})
                self.json({'error': 'Not found.'}, 404)
            except PermissionError as error:
                self.json({'error': str(error)}, 403)
            except (ValueError, KeyError, OSError, json.JSONDecodeError, zipfile.BadZipFile) as error:
                self.json({'error': str(error)}, 400)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default=os.environ.get('WORKFLOW_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('WORKFLOW_PORT', '8787')))
    parser.add_argument('--data', default=os.environ.get('WORKFLOW_DATA', str(Path(__file__).parent / 'data')))
    parser.add_argument('--input', default=os.environ.get('WORKFLOW_INPUT', str(Path(__file__).parent / 'input')))
    parser.add_argument('--output', default=os.environ.get('WORKFLOW_OUTPUT', str(Path(__file__).parent / 'output')))
    args = parser.parse_args()
    workflow = Workflow(args.data, args.input, args.output)
    # Bind first: a second app cannot pause jobs belonging to the first instance.
    server = ThreadingHTTPServer((args.host, args.port), handler_for(workflow))
    workflow.store.recover()
    thread = threading.Thread(target=workflow.worker, daemon=True)
    thread.start()
    print(f'AVE Photo Desk: http://127.0.0.1:{args.port}', flush=True)
    print('Workspace is ready. Import and processing start only through your manual actions.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
