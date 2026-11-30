from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid
import zipfile

from .bundles import MODEL, RETURN_FORMAT, canonical, read_bundle, safe_label, sha256
from .store import Store, now

ROLES = ('photo', 'calendar', 'card_1', 'card_3', 'retro', 'keyring', 'magnet', 'puzzle', 'other', 'excluded')


class OperationPaused(Exception):
    pass


DEFAULT_RECIPES = {
    'A': [{'product': 'calendar_20x30', 'role': 'calendar', 'copies': 1},
          {'product': 'photo_15x20', 'role': 'photo', 'copies': 2},
          {'product': 'retro_10x12', 'role': 'retro', 'copies': 1}],
    'B': [{'product': 'calendar_20x30', 'role': 'calendar', 'copies': 1},
          {'product': 'card_15x21', 'role': 'card_1', 'copies': 1},
          {'product': 'card_21x15', 'role': 'card_3', 'copies': 1},
          {'product': 'photo_20x30', 'role': 'photo', 'copies': 1},
          {'product': 'photo_15x20', 'role': 'photo', 'copies': 2},
          {'product': 'retro_10x12', 'role': 'retro', 'copies': 2}],
    'C': [{'product': 'keyring', 'role': 'keyring', 'copies': 1}],
    'D': [{'product': 'magnet', 'role': 'magnet', 'copies': 1}],
    'E': [{'product': 'puzzle', 'role': 'puzzle', 'copies': 1}],
}


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def within(root, relative):
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError('File is outside the selected folder.')
    # Reject symlink/junction traversal, including links that point back into root.
    current = root
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise ValueError('Linked folders are not supported.')
    return target


def infer_role(path):
    pieces = {part.casefold().replace(' ', '_') for part in path.parts}
    stem = path.stem.casefold()
    if 'card_2' in pieces or '__card_2__' in stem:
        return 'excluded'
    for name in ('card_1', 'card_3', 'calendar', 'retro', 'keyring', 'magnet', 'puzzle'):
        if name in pieces or name + 's' in pieces or f'__{name}__' in stem:
            return name
    return 'photo' if any(p.startswith('photos') for p in pieces) else 'other'


class Workflow:
    def __init__(self, data, source, output):
        self.store = Store(data)
        self.source = Path(source).resolve()
        self.output = Path(output).resolve()
        self.lock = threading.RLock()
        self.engine = None
        self.active = None

    def import_bundle(self, stream):
        with zipfile.ZipFile(stream) as archive:
            document = read_bundle(archive)
            identifier = uuid.uuid4().hex
            folder = self.store.root / 'imports' / identifier
            folder.mkdir(parents=True)
            try:
                for name in {r['image'] for r in document['references'] if r.get('image')}:
                    destination = within(folder, name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(archive.read(name))
                job_id = self.store.create(document, {
                    'import_folder': identifier, 'dataset': '.', 'device': 'auto',
                    'threshold': 0.9, 'margin': 0.15, 'class_ids': [c['id'] for c in document['classes']],
                    'recipes': DEFAULT_RECIPES, 'print_selections': {}, 'last_export': None,
                })
            except Exception:
                shutil.rmtree(folder)
                raise
        return job_id

    def job(self, identifier):
        job = self.store.get(identifier)
        job['assets'] = self.store.assets(identifier)
        # Embeddings belong in the worker, not the browser's JSON state.
        job['document']['references'] = [{k: v for k, v in r.items() if k != 'embedding'}
                                          for r in job['document']['references']]
        return job

    def configure(self, identifier, payload):
        with self.lock:
            job = self.store.get(identifier)
            if job['status'] in ('running', 'queued'):
                raise ValueError('Pause the current operation before changing settings.')
            config = job['config']
            for key in ('dataset', 'device', 'threshold', 'margin', 'class_ids', 'recipes', 'print_selections'):
                if key in payload:
                    config[key] = payload[key]
            if not isinstance(config['dataset'], str) or config['device'] not in ('auto', 'cpu', 'cuda'):
                raise ValueError('Invalid folder or device.')
            if not isinstance(config['class_ids'], list) or set(config['class_ids']) - {c['id'] for c in job['document']['classes']}:
                raise ValueError('Invalid class selection.')
            if not 0.1 <= float(config['threshold']) <= 2 or not 0 <= float(config['margin']) <= 1:
                raise ValueError('Invalid matching threshold or margin.')
            within(self.source, config['dataset'])
            self.validate_recipes(config['recipes'])
            if not isinstance(config['print_selections'], dict):
                raise ValueError('Invalid print selections.')
            self.store.update(identifier, config=config)

    @staticmethod
    def validate_recipes(recipes):
        if not isinstance(recipes, dict) or len(recipes) > 256:
            raise ValueError('Invalid package recipes.')
        for code, rows in recipes.items():
            if not isinstance(code, str) or not isinstance(rows, list) or len(rows) > 50:
                raise ValueError('Invalid package recipe.')
            for row in rows:
                if (not isinstance(row, dict) or not isinstance(row.get('product'), str) or not row['product']
                        or row.get('role') not in ROLES or row['role'] == 'excluded'
                        or type(row.get('copies')) is not int or not 1 <= row['copies'] <= 99):
                    raise ValueError('Each product needs a name, file type and copy count (1–99).')

    def review(self, identifier, asset_id, payload):
        with self.lock:
            job = self.store.get(identifier)
            if job['status'] in ('running', 'queued'):
                raise ValueError('Pause processing before reviewing files.')
            asset = self.store.asset(identifier, asset_id)
            if asset.get('blocked'):
                raise ValueError('Card 2 is excluded from this workflow.')
            children = payload.get('child_ids', [])
            if not isinstance(children, list) or set(children) - {c['id'] for c in job['document']['children']}:
                raise ValueError('Choose children from this website export.')
            decision = payload.get('decision')
            if decision not in ('approved', 'rejected', 'pending') or (decision == 'approved' and not children):
                raise ValueError('Choose at least one child before approving.')
            role = payload.get('role', asset['role'])
            if role not in ROLES or role == 'excluded':
                raise ValueError('Invalid file type.')
            asset.update(assigned=sorted(set(children)), review=decision, role=role, reviewed_at=now(), manual=True)
            self.store.put_asset(identifier, asset)

    def start(self, identifier, operation):
        if operation not in ('scan', 'match', 'export'):
            raise ValueError('Unknown operation.')
        with self.lock:
            job = self.store.get(identifier)
            if operation != 'scan' and not self.store.assets(identifier):
                raise ValueError('Scan a JPEG folder first.')
            if operation == 'match' and not job['document']['references']:
                raise ValueError('This export has no reference portraits or vectors yet.')
            self.store.enqueue(identifier, operation)

    def worker(self):
        while True:
            identifier = self.store.pending()
            if identifier:
                try:
                    self.active = identifier
                    self.store.update(identifier, status='running', message='Starting')
                    operation = self.store.get(identifier)['operation']
                    getattr(self, operation)(identifier)
                    job = self.store.get(identifier)
                    if job['status'] == 'running':
                        self.store.update(identifier, status='ready')
                except OperationPaused as error:
                    self.store.update(identifier, status='paused', message=str(error))
                except Exception as error:
                    self.store.update(identifier, status='failed', message=str(error)[:1000])
                finally:
                    self.active = None
            time.sleep(0.5)

    def paused(self, identifier):
        if self.store.get(identifier)['pause']:
            self.store.update(identifier, status='paused', message='Paused. Choose an operation to continue.')
            return True
        return False

    def source_path(self, job, asset):
        return within(self.source, str(Path(job['config']['dataset']) / asset['path']))

    def scan(self, identifier):
        from PIL import Image
        job = self.store.get(identifier)
        folder = within(self.source, job['config']['dataset'])
        if not folder.is_dir():
            raise ValueError('The selected folder is not available. Check the input mount.')
        if self.output.is_relative_to(folder) or self.store.root.is_relative_to(folder):
            raise ValueError('Input must not contain the output or workspace folder.')
        paths = sorted(p for p in folder.rglob('*') if p.is_file() and p.suffix.casefold() in ('.jpg', '.jpeg'))
        self.store.update(identifier, total=len(paths))
        previous = {a['id']: a for a in self.store.assets(identifier)}
        present = set()
        metadata = {}
        manifest = folder / 'photo-manifest.json'
        if manifest.is_file() and manifest.stat().st_size < 16 * 1024 * 1024:
            for record in json.loads(manifest.read_text(encoding='utf-8-sig')):
                # Windows paths in manifests stay useful inside a Linux container.
                value = str(record.get('path', '')).replace('\\', '/')
                for candidate in paths:
                    relative = candidate.relative_to(folder).as_posix()
                    if value.casefold().endswith('/' + relative.casefold()):
                        metadata[relative] = {'groups': record.get('groups', []), 'source_id': record.get('id')}
                        break
        for index, path in enumerate(paths):
            if self.paused(identifier):
                return
            relative = path.relative_to(folder).as_posix()
            path = within(folder, relative)
            key = sha256(relative.encode())[:20]
            present.add(key)
            digest = checksum(path)
            old = previous.get(key)
            if old and old['sha256'] == digest and old.get('dataset') == job['config']['dataset'] and not old.get('error'):
                asset = old
            else:
                asset = {'id': key, 'path': relative, 'dataset': job['config']['dataset'], 'name': path.name,
                         'sha256': digest, 'role': infer_role(Path(relative)), 'assigned': [], 'suggested': [],
                         'faces': [], 'review': 'pending', 'manual': False, 'error': '', **metadata.get(relative, {})}
                asset['blocked'] = asset['role'] == 'excluded'
                try:
                    with Image.open(path) as image:
                        if image.format != 'JPEG':
                            raise ValueError('File extension says JPEG but content is another format.')
                        asset.update(width=image.width, height=image.height, dpi=list(image.info.get('dpi', (0, 0))),
                                     bytes=path.stat().st_size)
                        image.verify()
                except Exception as error:
                    asset['error'] = str(error)
                self.store.put_asset(identifier, asset)
            self.store.update(identifier, progress=index + 1, message=f'Indexed {index + 1} of {len(paths)} JPEGs')
        self.store.remove_missing(identifier, present)

    def match(self, identifier):
        from .recognition import FaceEngine, suggestions
        job = self.store.get(identifier)
        self.store.update(identifier, message='Loading the face model. First use may download model weights.')
        desired_device = job['config']['device']
        if self.engine is None or getattr(self, 'engine_setting', None) != desired_device:
            self.engine = FaceEngine(desired_device)
            self.engine_setting = desired_device
        references = defaultdict(list)
        allowed = {c['id'] for c in job['document']['children'] if c['class_id'] in job['config']['class_ids']}
        warnings = []
        for reference in job['document']['references']:
            if self.paused(identifier):
                return
            if reference['child_id'] not in allowed:
                continue
            vector = reference.get('embedding')
            if vector is None:
                cache_key = f"ref:{MODEL}:{reference['sha256']}"
                cached = self.store.cache_get(cache_key)
                if cached is None:
                    source = within(self.store.root / 'imports' / job['config']['import_folder'], reference['image'])
                    try:
                        faces = self.engine.faces(source)
                        # Never choose the largest person from a multi-person reference.
                        cached = {'embedding': faces[0]['embedding'] if len(faces) == 1 else None}
                    except Exception as error:
                        cached = {'embedding': None, 'error': str(error)}
                    self.store.cache_set(cache_key, cached)
                vector = cached['embedding']
            if vector:
                references[reference['child_id']].append(vector)
            else:
                warnings.append(reference['child_id'])
        if not references:
            raise ValueError('No usable single-person references in the selected classes. Add or correct references on the website, then export again.')
        assets = [a for a in self.store.assets(identifier) if not a.get('blocked') and not a.get('error')]
        self.store.update(identifier, total=len(assets))
        for index, asset in enumerate(assets):
            if self.paused(identifier):
                return
            try:
                path = self.source_path(job, asset)
                if checksum(path) != asset['sha256']:
                    raise ValueError('Source changed since scanning. Scan the folder again.')
                cache_key = f"faces:{MODEL}:{asset['sha256']}"
                faces = self.store.cache_get(cache_key)
                if faces is None:
                    faces = self.engine.faces(path)
                    self.store.cache_set(cache_key, faces)
                suggested, details = suggestions(faces, references, float(job['config']['threshold']), float(job['config']['margin']))
                asset.update(suggested=suggested, faces=details, error='')
                if not asset.get('manual'):
                    asset['assigned'] = suggested
            except Exception as error:
                asset['error'] = str(error)
            self.store.put_asset(identifier, asset)
            self.store.update(identifier, progress=index + 1,
                              message=f'Matched {index + 1} of {len(assets)} JPEGs · {self.engine.device.upper()}')
        if warnings:
            self.store.update(identifier, message=f'Matching finished; {len(set(warnings))} children have unusable references. Review the results.')

    def print_plan(self, job, assets):
        by_child = defaultdict(list)
        for asset in assets:
            if asset['review'] == 'approved' and not asset.get('error') and not asset.get('blocked'):
                for child in asset['assigned']:
                    by_child[child].append(asset)
        result, issues = [], []
        for child in job['document']['children']:
            for order in child['orders']:
                recipe = job['config']['recipes'].get(order['code'])
                if recipe is None:
                    issues.append({'child_id': child['id'], 'message': f"Package {order['code']} needs a recipe."})
                    continue
                for product in recipe:
                    selection_key = child['id'] + ':' + product['product']
                    selected = job['config']['print_selections'].get(selection_key)
                    options = [a for a in by_child[child['id']] if a['role'] == product['role']]
                    chosen = next((a for a in by_child[child['id']] if a['id'] == selected), None) if selected else (options[0] if len(options) == 1 else None)
                    if chosen is None:
                        issues.append({'child_id': child['id'], 'product': product['product'],
                                       'message': f"Select a JPEG for {product['product']} ({len(options)} matching files)."})
                        continue
                    dimensions = re.search(r'(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)', product['product'])
                    if dimensions:
                        required = sorted(round(float(cm) / 2.54 * 300) for cm in dimensions.groups())
                        actual = sorted((chosen.get('width', 0), chosen.get('height', 0)))
                        if any(have < need for have, need in zip(actual, required)):
                            issues.append({'child_id': child['id'], 'product': product['product'],
                                           'message': f"{product['product']} needs at least {required[0]} × {required[1]} pixels at 300 ppi. Choose a larger existing JPEG."})
                            continue
                    result.append({'child_id': child['id'], 'product': product['product'], 'asset_id': chosen['id'],
                                   'copies': product['copies'] * order['quantity']})
        return result, issues

    def export(self, identifier):
        job = self.store.get(identifier)
        assets = self.store.assets(identifier)
        approved = [a for a in assets if a['review'] == 'approved' and not a.get('blocked') and not a.get('error')]
        if not approved:
            raise ValueError('Approve at least one photo or layout first.')
        plan, issues = self.print_plan(job, assets)
        classes = {c['id']: c for c in job['document']['classes']}
        children = {c['id']: c for c in job['document']['children']}
        asset_map = {a['id']: a for a in assets}
        batch_id = uuid.uuid4().hex
        # Short folders also work in Windows lab software with legacy path limits.
        # Full identifiers and session information remain in the manifests.
        batch = self.output / identifier[:8] / batch_id[:12]
        batch.mkdir(parents=True, exist_ok=False)
        (batch / 'INCOMPLETE.txt').write_text('This batch is being copied. Do not deliver it until this marker disappears and output-manifest.json says completed.', encoding='utf-8')
        (batch / ('Print_INCOMPLETE' if issues else 'Print')).mkdir()
        records, return_entries = [], {}
        self.store.update(identifier, total=len(approved) + len(plan))

        def child_folder(child_id):
            child = children[child_id]
            school_class = classes[child['class_id']]
            return Path(safe_label(school_class['school'], 18) + '__' + school_class['school_id'][:4],
                        safe_label(school_class['name'], 12) + '__' + school_class['id'][:4],
                        safe_label(child['name'], 24) + '__' + child['id'][:8])

        def copy(asset, relative, child_id, kind):
            source = self.source_path(job, asset)
            if checksum(source) != asset['sha256']:
                raise ValueError('An approved source changed. Scan and approve it again.')
            target = within(batch, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            if checksum(target) != asset['sha256']:
                raise ValueError('Copy verification failed.')
            records.append({'path': relative.as_posix(), 'asset_id': asset['id'], 'child_id': child_id,
                            'role': asset['role'], 'kind': kind, 'sha256': asset['sha256']})

        try:
            for index, asset in enumerate(approved):
                if self.paused(identifier):
                    raise OperationPaused('Export paused. Run Export again to create a complete batch.')
                for child_id in asset['assigned']:
                    child = children[child_id]
                    filename = safe_label(child['name'], 24) + '__' + asset['id'][:10] + '__' + safe_label(Path(asset['name']).stem, 20) + '.jpg'
                    relative = Path('Albums' if asset['role'] == 'photo' else 'GroupedLayouts') / child_folder(child_id) / asset['role'] / filename
                    copy(asset, relative, child_id, 'album' if asset['role'] == 'photo' else 'layout')
                    if asset['role'] == 'photo':
                        key = asset['id'] + '_' + child['class_id']
                        if key not in return_entries:
                            return_entries[key] = {'key': key, 'path': relative.as_posix(), 'sha256': asset['sha256'],
                                                   'class_id': child['class_id'], 'child_ids': []}
                        return_entries[key]['child_ids'].append(child_id)
                self.store.update(identifier, progress=index + 1, message=f'Copied {index + 1} approved files')
            for index, line in enumerate(plan):
                asset = asset_map[line['asset_id']]
                child_id = line['child_id']
                for number in range(1, line['copies'] + 1):
                    name = safe_label(children[child_id]['name'], 24) + '__' + asset['id'][:10] + f'__copy-{number:02}.jpg'
                    relative = Path('Print' if not issues else 'Print_INCOMPLETE') / safe_label(line['product']) / child_folder(child_id) / name
                    # Products shared by different packages can legitimately need more copies.
                    if (batch / relative).exists():
                        relative = relative.with_name(f'{index:03}_' + relative.name)
                    copy(asset, relative, child_id, 'print')
                self.store.update(identifier, progress=len(approved) + index + 1, message='Copying ordered prints')
            return_manifest = {'format': RETURN_FORMAT, 'batch_id': batch_id, 'job_id': identifier,
                               'snapshot_revision': job['document']['revision'], 'created_at': now(),
                               'children': job['document']['children'], 'entries': list(return_entries.values())}
            (batch / 'album-return.json').write_bytes(canonical(return_manifest))
            report = {'format': 'avestudio-sorted-output-v1', 'completed': True, 'created_at': now(),
                      'batch_id': batch_id, 'job_id': identifier, 'snapshot_revision': job['document']['revision'],
                      'files': records, 'print_complete': not issues, 'print_issues': issues,
                      'unreviewed': sum(a['review'] == 'pending' and not a.get('blocked') for a in assets)}
            (batch / 'output-manifest.json').write_bytes(canonical(report))
            (batch / 'README.txt').write_text('Albums contains photo JPEGs for online delivery.\n'
                'GroupedLayouts contains reviewed designs. Card 2 is excluded.\n'
                'Print contains one JPEG per ordered print. Files are byte-for-byte copies.\n'
                'A Print_INCOMPLETE folder is NOT a complete lab order: see output-manifest.json.\n'
                'Upload album-return.json and the referenced files through the website workflow review page.\n', encoding='utf-8')
            config = job['config']
            config['last_export'] = {'batch_id': batch_id, 'folder': str(batch), 'print_complete': not issues,
                                     'print_issues': issues, 'files': len(records), 'unreviewed': report['unreviewed']}
            (batch / 'INCOMPLETE.txt').unlink()
            self.store.update(identifier, config=config, message='Export complete' if not issues else 'Grouped export complete; print selections need attention')
        except Exception:
            (batch / 'INCOMPLETE.txt').write_text('This batch did not finish. Do not deliver it. Create another export after resolving the reported error.', encoding='utf-8')
            raise
