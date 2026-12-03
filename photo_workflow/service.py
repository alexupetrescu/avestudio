from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from io import BytesIO
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid
import zipfile

from .bundles import MAX_MEMBER, RETURN_FORMAT, canonical, read_bundle, safe_label, sha256
from .recognition import MODEL, FACE_CACHE_TAG, DEFAULT_THRESHOLD, DEFAULT_MARGIN, valid_embedding
from .store import Store, now
from .delivery import source_role, policy, required, confirmed, pending, reopen_new_requirements, dimensions

ROLES = ('photo', 'calendar', 'card_1', 'card_3', 'retro', 'keyring', 'magnet', 'puzzle', 'other', 'excluded')


class OperationPaused(Exception):
    pass


DEFAULT_RECIPES = {
    'A': [{'product': 'calendar_20x30', 'role': 'calendar', 'copies': 1},
          {'product': 'photo_15x20', 'role': 'photo', 'copies': 2},
          {'product': 'retro_10x12', 'role': 'retro', 'source_role': 'photo', 'copies': 1}],
    'B': [{'product': 'calendar_20x30', 'role': 'calendar', 'copies': 1},
          {'product': 'card_15x21', 'role': 'card_1', 'copies': 1},
          {'product': 'card_21x15', 'role': 'card_3', 'copies': 1},
          {'product': 'photo_20x30', 'role': 'photo', 'copies': 1},
          {'product': 'photo_15x20', 'role': 'photo', 'copies': 2},
          {'product': 'retro_10x12', 'role': 'retro', 'source_role': 'photo', 'copies': 2}],
    'C': [{'product': 'keyring', 'role': 'keyring', 'copies': 1}],
    'D': [{'product': 'magnet', 'role': 'magnet', 'source_role': 'photo', 'copies': 1}],
    'E': [{'product': 'puzzle', 'role': 'puzzle', 'copies': 1}],
}

# Keep saved product codes (and selections) stable while making lab folders clear.
PRINT_FOLDER_NAMES = {
    ('card_1', 'card_15x21'): 'card_1_15x21',
    ('card_3', 'card_21x15'): 'card_3_21x15',
    ('magnet', 'magnet'): 'magnet_7x7',
}


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def dpi_metadata(value):
    """Pillow's EXIF DPI may contain IFDRational, rather than JSON numbers."""
    result = [0.0, 0.0]
    if isinstance(value, (tuple, list)):
        for index, component in enumerate(value[:2]):
            try:
                number = float(component)
                if math.isfinite(number) and number >= 0:
                    result[index] = number
            except (TypeError, ValueError, OverflowError, ZeroDivisionError):
                pass
    return result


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
    return 'photo' if any(p.startswith('photos') for p in pieces) or re.match(r'^_?(?:dscf?|img|mg)[_-]?\d+', stem) else 'other'


class Workflow:
    def __init__(self, data, source, output):
        self.store = Store(data)
        self.source = Path(source).resolve()
        self.output = Path(output).resolve()
        self.lock = threading.RLock()
        self.engine = None
        self.active = None

    def import_bundle(self, stream, target=None, school_id=None):
        with self.lock:
            return self._import_bundle(stream, target, school_id)

    def _import_bundle(self, stream, target=None, school_id=None):
        existing = self.store.get(target) if target else None
        if existing and existing['status'] in ('running', 'queued'):
            raise ValueError('Finish or pause processing before adding classrooms.')
        with zipfile.ZipFile(stream) as archive:
            document = read_bundle(archive)
            if school_id is not None:
                document['classes'] = [c for c in document['classes'] if str(c.get('school_id')) == school_id]
                if not document['classes']:
                    raise ValueError('This ZIP does not contain the selected school.')
                class_ids = {c['id'] for c in document['classes']}
                document['children'] = [c for c in document['children'] if c['class_id'] in class_ids]
                child_ids = {c['id'] for c in document['children']}
                document['references'] = [r for r in document['references'] if r['child_id'] in child_ids]
                document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
            original_manifest = canonical(document)
            receipt = {'revision': document['revision'], 'exported_at': document['exported_at'],
                       'class_ids': [c['id'] for c in document['classes']]}
            if existing:
                receipts = existing['config'].get('sources', [{'revision': existing['document']['revision'],
                    'exported_at': existing['document']['exported_at'],
                    'class_ids': [c['id'] for c in existing['document']['classes']]}])
                if any(r['revision'] == receipt['revision'] for r in receipts):
                    return target  # Re-selecting the same ZIP never duplicates children or orders.
                common = {r['id'] for r in existing['document']['classes']} & set(receipt['class_ids'])
                def classroom_content(snapshot, class_id):
                    children = sorted((c for c in snapshot['children'] if c['class_id'] == class_id), key=lambda c: c['id'])
                    ids = {c['id'] for c in children}
                    # Images from separate ZIPs have different private locations.
                    refs = sorted(({k: v for k, v in r.items() if k != 'image'} for r in snapshot['references'] if r['child_id'] in ids), key=lambda r: r['id'])
                    return canonical([next(c for c in snapshot['classes'] if c['id'] == class_id), children, refs])
                for class_id in common:
                    if classroom_content(existing['document'], class_id) != classroom_content(document, class_id):
                        raise ValueError('This export overlaps a classroom whose data changed. Import the refreshed export as a new batch, or export only the additional classrooms. Saved reviews have been kept.')
                if common:
                    document['classes'] = [c for c in document['classes'] if c['id'] not in common]
                    document['children'] = [c for c in document['children'] if c['class_id'] not in common]
                    added_children = {c['id'] for c in document['children']}
                    document['references'] = [r for r in document['references'] if r['child_id'] in added_children]
                    if not document['classes']:
                        return target
                for collection in ('children', 'references'):
                    overlap = {r['id'] for r in existing['document'][collection]} & {r['id'] for r in document[collection]}
                    if overlap:
                        raise ValueError('This export overlaps classrooms already in this batch. Export only the additional classrooms, or import a refreshed export as a new batch. Saved reviews have been kept.')
            identifier = uuid.uuid4().hex
            folder = self.store.root / 'imports' / (existing['config']['import_folder'] if existing else identifier)
            if existing:
                folder = folder / 'sources' / identifier
            folder.mkdir(parents=True)
            try:
                (folder / 'manifest.json').write_bytes(original_manifest)
                for name in {r['image'] for r in document['references'] if r.get('image')}:
                    destination = within(folder, name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(archive.read(name))
                if existing:
                    for reference in document['references']:
                        if reference.get('image'):
                            reference['image'] = f"sources/{identifier}/{reference['image']}"
                    merged = existing['document']
                    for collection in ('classes', 'children', 'references', 'warnings'):
                        merged[collection].extend(document.get(collection, []))
                    merged['exported_at'] = max(merged['exported_at'], document['exported_at'])
                    merged['revision'] = sha256(canonical({k: v for k, v in merged.items() if k != 'revision'}))
                    config = existing['config']
                    config['sources'] = receipts + [receipt]
                    config['class_ids'] = list(dict.fromkeys(config['class_ids'] + [c['id'] for c in document['classes']]))
                    config['matching_stale'] = bool(self.store.assets(target))
                    self.store.replace_snapshot(target, merged, config)
                    return target
                job_id = self.store.create(document, {
                    'import_folder': identifier, 'dataset': '.', 'device': 'auto',
                    'threshold': DEFAULT_THRESHOLD, 'margin': DEFAULT_MARGIN, 'engine_model': MODEL,
                    'pilot_limit': 50, 'class_ids': [c['id'] for c in document['classes']],
                    'recipes': DEFAULT_RECIPES, 'print_selections': {}, 'last_export': None,
                    'sources': [receipt],
                })
            except Exception:
                shutil.rmtree(folder)
                raise
        return job_id

    def job(self, identifier):
        job = self.store.get(identifier)
        job['assets'] = self.store.assets(identifier)
        job['engine'] = {'model': MODEL, 'name': 'YuNet + SFace', 'embedding_size': 128,
                         'settings_current': job['config'].get('engine_model') == MODEL}
        job['validation'] = self.validation_summary(job['assets'])
        from .classroom_review import requirements, revision
        job['child_requirements'] = requirements(job, job['assets'])
        rules = policy(job)
        for asset in job['assets']:
            asset['review_revision'] = revision(asset)
            asset['delivery_child_ids'] = [child for child in asset['assigned'] if required(rules, asset, child)]
            asset['delivery_pending'] = pending(asset, rules)
        job['reference_summary'] = self.reference_summary(job)
        from .siblings import enabled
        job['sibling_settings'] = {child['id']: enabled(job, child['id']) for child in job['document']['children']}
        # Embeddings belong in the worker, not the browser's JSON state.
        job['document']['references'] = [{k: v for k, v in r.items() if k not in ('embedding', 'embeddings')}
                                          for r in self.effective_references(job)]
        return job

    def effective_references(self, job):
        from .siblings import enabled
        replacements = job['config'].get('reference_replacements', {})
        refs = ([r for r in job['document']['references'] if r['child_id'] not in replacements or enabled(job, r['child_id'])]
                + list(replacements.values()) + job['config'].get('reference_supplements', []))
        structured = {child['id']: child for child in job['document']['children'] if child.get('sibling_first_name')}
        return [{**ref, **({'with_sibling': True} if enabled(job, ref['child_id']) and ref['child_id'] not in structured
                          else {'with_sibling': False} if 'with_sibling' in ref else {}),
                 **({'person_key': ref['child_id'], 'person_name': structured[ref['child_id']].get('first_name', '')}
                    if ref['child_id'] in structured and not ref.get('person_key') else {})} for ref in refs]

    def reference_path(self, job, reference):
        return within(self.store.root / 'imports' / job['config']['import_folder'], reference['image'])

    def reference_key(self, reference):
        prefix = 'reference-check:v4:' + FACE_CACHE_TAG + ':siblings:' if reference.get('with_sibling') else 'reference-check:v3:' + FACE_CACHE_TAG + ':'
        return prefix + (reference.get('sha256') or sha256(canonical(reference.get('embedding'))))

    def reference_summary(self, job):
        from .siblings import enabled, person_references
        references = self.effective_references(job)
        people = person_references(self, job)
        skipped = job['config'].get('reference_exclusions', [])
        rows = []
        for child in job['document']['children']:
            checks = []
            for ref in references:
                if ref['child_id'] == child['id']:
                    check = self.store.cache_get(self.reference_key(ref))
                    checks.append({'id': ref['id'], **{k: v for k, v in (check or {'status': 'unchecked', 'message': 'Not checked yet'}).items() if k not in ('embedding', 'embeddings')}})
            status = ('skipped' if child['id'] in skipped else 'ready' if any(c['status'] == 'ready' for c in checks)
                      else 'unchecked' if any(c['status'] == 'unchecked' for c in checks) else 'problem')
            if status == 'ready' and enabled(job, child['id']) and child['id'] not in people:
                status = 'problem'
            rows.append({'child_id': child['id'], 'status': status, 'checks': checks,
                         'message': 'Skipped for automatic matching; manual assignment is available.' if status == 'skipped'
                         else 'Both siblings enrolled' if status == 'ready' and enabled(job, child['id'])
                         else 'Usable reference' if status == 'ready'
                         else 'Add a clear reference showing both siblings, or labelled portraits for both.' if enabled(job, child['id']) and any(c['status'] == 'ready' for c in checks)
                         else '; '.join(dict.fromkeys(c['message'] for c in checks)) or 'No reference supplied'})
        selected = [r for r in rows if next(c for c in job['document']['children'] if c['id'] == r['child_id'])['class_id'] in job['config']['class_ids']]
        return {'children': rows, 'ready': sum(r['status'] == 'ready' for r in selected),
                'unresolved': sum(r['status'] not in ('ready', 'skipped') for r in selected),
                'can_match': bool(selected) and any(r['status'] == 'ready' for r in selected) and all(r['status'] in ('ready', 'skipped') for r in selected)}

    def load_engine(self, job):
        from .recognition import FaceEngine
        setting = job['config']['device']
        if self.engine is None or getattr(self, 'engine_setting', None) != setting:
            self.engine = FaceEngine(setting)
            self.engine_setting = setting
        return self.engine

    def check_references(self, identifier):
        job = self.store.get(identifier)
        references = self.effective_references(job)
        self.store.update(identifier, total=len(references), progress=0)
        for index, reference in enumerate(references):
            if self.paused(identifier):
                return
            key = self.reference_key(reference)
            if self.store.cache_get(key) is None:
                if not reference.get('image'):
                    # Website FaceNet vectors have a different space and dimension.
                    check = {'status': 'problem', 'embedding': None,
                             'message': 'A portrait image is required for SFace. Upload one or export it from the website; older saved face vectors cannot be reused.'}
                else:
                    try:
                        source = self.reference_path(job, reference)
                        if checksum(source) != reference['sha256']:
                            raise ValueError('Reference image checksum changed.')
                        faces = self.store.cache_get(f"faces:{FACE_CACHE_TAG}:{reference['sha256']}")
                        if faces is None:
                            faces = self.load_engine(job).faces(source)
                            self.store.cache_set(f"faces:{FACE_CACHE_TAG}:{reference['sha256']}", faces)
                        usable = bool(faces) and (len(faces) == 1 or reference.get('with_sibling')) and all(face.get('usable', True) and valid_embedding(face.get('embedding')) for face in faces)
                        check = {'status': 'ready' if usable else 'problem', 'face_count': len(faces),
                                 'embedding': faces[0]['embedding'] if usable else None,
                                 'embeddings': [face['embedding'] for face in faces] if usable else [],
                                 'quality': faces[0].get('quality', {}) if len(faces) == 1 else {},
                                 'message': 'Reference faces passed size and detail checks. Confirm these are the right children.' if usable and reference.get('with_sibling') else 'One face passed size and detail checks. Confirm this is the right child.' if usable else 'No usable face detected. Choose a clearer portrait.' if not faces else 'More than one face detected. Choose a portrait of just this child for this reference slot.' if len(faces) > 1 and not reference.get('with_sibling') else '; '.join(faces[0].get('quality', {}).get('issues', [])) or 'Face data could not be used. Choose another portrait.'}
                    except (OSError, ValueError) as error:
                        check = {'status': 'problem', 'embedding': None, 'message': 'Cannot read reference: ' + str(error)[:160]}
                self.store.cache_set(key, {**check, 'checked_at': now()})
            self.store.update(identifier, progress=index + 1, message=f'Checking references {index + 1} of {len(references)}')
        summary = self.reference_summary(job)
        count = summary['unresolved']
        self.store.update(identifier, message=f"Reference check finished: {summary['ready']} ready; {count} {'child needs' if count == 1 else 'children need'} attention. Matching has not started.")

    def replace_reference(self, identifier, child_id, content=None, asset_id=None, skipped=None):
        from PIL import Image
        with self.lock:
            job = self.store.get(identifier)
            if any(r['status'] in ('running', 'queued') for r in self.store.list()):
                raise ValueError('Finish or pause processing before changing references.')
            if child_id not in {c['id'] for c in job['document']['children']}:
                raise ValueError('Choose a child in this batch.')
            config = job['config']
            exclusions = set(config.get('reference_exclusions', []))
            if skipped is not None:
                if type(skipped) is not bool:
                    raise ValueError('Invalid skip setting.')
                exclusions.add(child_id) if skipped else exclusions.discard(child_id)
            else:
                if asset_id:
                    asset = self.store.asset(identifier, asset_id)
                    if asset.get('blocked') or asset.get('error') or asset['role'] not in ('photo', 'other'):
                        raise ValueError('Choose an ordinary photo, rather than a layout.')
                    path = self.source_path(job, asset)
                    if path.stat().st_size > MAX_MEMBER or checksum(path) != asset['sha256']:
                        raise ValueError('Source changed or is too large. Scan it again.')
                    content = path.read_bytes()
                if not content or len(content) > MAX_MEMBER:
                    raise ValueError('Choose a portrait no larger than 64 MB.')
                with Image.open(BytesIO(content)) as image:
                    if image.format not in ('JPEG', 'PNG', 'WEBP') or image.width * image.height > 100_000_000:
                        raise ValueError('Choose a JPEG, PNG or WebP portrait under 100 megapixels.')
                    image.verify()
                ref_id = uuid.uuid4().hex
                relative = f'local-references/{ref_id}.image'
                path = within(self.store.root / 'imports' / config['import_folder'], relative)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                config.setdefault('reference_replacements', {})[child_id] = {'id': ref_id, 'child_id': child_id,
                    'image': relative, 'sha256': sha256(content), 'embedding': None, 'local': True}
                exclusions.discard(child_id)
            config['reference_exclusions'] = sorted(exclusions)
            config['matching_stale'] = bool(self.store.assets(identifier))
            self.store.update(identifier, config=config)
            if skipped is None:
                self.start(identifier, 'check_references')

    def configure(self, identifier, payload):
        from copy import deepcopy
        with self.lock:
            job = self.store.get(identifier)
            if job['status'] in ('running', 'queued'):
                raise ValueError('Pause the current operation before changing settings.')
            config = deepcopy(job['config'])
            if any(key in payload and payload[key] != config.get(key) for key in ('dataset', 'class_ids', 'threshold', 'margin')):
                config['matching_stale'] = bool(self.store.assets(identifier))
            for key in ('dataset', 'source_label', 'device', 'threshold', 'margin', 'class_ids', 'recipes', 'print_selections', 'print_preferences', 'pilot_limit'):
                if key in payload:
                    config[key] = payload[key]
            if not isinstance(config['dataset'], str) or config['device'] not in ('auto', 'cpu'):
                raise ValueError('Invalid folder or device.')
            if not isinstance(config.get('source_label', ''), str):
                raise ValueError('Invalid school folder label.')
            if not isinstance(config['class_ids'], list) or set(config['class_ids']) - {c['id'] for c in job['document']['classes']}:
                raise ValueError('Invalid class selection.')
            if not 0.1 <= float(config['threshold']) <= 2 or not 0 <= float(config['margin']) <= 1:
                raise ValueError('Invalid matching threshold or margin.')
            if type(config.get('pilot_limit', 50)) is not int or not 1 <= config.get('pilot_limit', 50) <= 500:
                raise ValueError('Choose a pilot size between 1 and 500 photos.')
            within(self.source, config['dataset'])
            self.validate_recipes(config['recipes'])
            if not isinstance(config['print_selections'], dict):
                raise ValueError('Invalid print selections.')
            preferences = config.get('print_preferences', {})
            if (not isinstance(preferences, dict) or set(preferences) - {c['id'] for c in job['document']['children']}
                    or any(not isinstance(value, dict) or set(value) != {'prefer_group'} or type(value['prefer_group']) is not bool
                           for value in preferences.values())):
                raise ValueError('Print preferences must identify a child and a group-photo preference.')
            changed_print_rules = any(key in payload and payload[key] != job['config'].get(key) for key in ('recipes', 'print_selections'))
            updates = []
            if changed_print_rules:
                config['last_export'] = None
                updates = reopen_new_requirements(job, {**job, 'config': config}, self.store.assets(identifier))
            self.store.commit_resync(identifier, job['document'], config, updates, message=job['message'])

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
                        or ('source_role' in row and row['source_role'] not in ROLES[:-1])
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
            asset['approved_child_ids'] = asset['assigned'] if decision == 'approved' else []
            asset.pop('recognition_assessment', None)
            if decision == 'approved':
                self.assess(asset)
            self.store.put_asset(identifier, asset)

    @staticmethod
    def assess(asset):
        if asset.get('suggestion_model') == MODEL:
            asset['recognition_assessment'] = {'model': MODEL, 'suggested': asset.get('suggested', []),
                'confirmed': asset['assigned'], 'exact': set(asset.get('suggested', [])) == set(asset['assigned']), 'reviewed_at': now()}

    def process(self, identifier):
        self.check_references(identifier)
        if self.paused(identifier):
            return
        if not self.reference_summary(self.store.get(identifier))['can_match']:
            self.store.update(identifier, message='References need attention. Replace or skip unclear portraits, then process this school again.')
            return
        self.scan(identifier)
        if not self.paused(identifier):
            self.match(identifier)

    def start(self, identifier, operation):
        if operation not in ('scan', 'match', 'pilot', 'export', 'check_references', 'process', 'recheck_designs'):
            raise ValueError('Unknown operation.')
        with self.lock:
            job = self.store.get(identifier)
            if operation in ('match', 'pilot', 'export', 'recheck_designs') and not self.store.assets(identifier):
                raise ValueError('Scan a JPEG folder first.')
            if operation in ('match', 'pilot', 'recheck_designs') and job['config'].get('engine_model') != MODEL:
                raise ValueError('Reset the previous engine results before using YuNet + SFace.')
            if operation in ('match', 'pilot', 'recheck_designs') and not self.reference_summary(job)['can_match']:
                raise ValueError('Check references first. Replace or explicitly skip every unusable reference in the selected classrooms.')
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
                        asset.update(width=image.width, height=image.height, dpi=dpi_metadata(image.info.get('dpi')),
                                     bytes=path.stat().st_size)
                        image.verify()
                except Exception as error:
                    asset['error'] = str(error)
                self.store.put_asset(identifier, asset)
            self.store.update(identifier, progress=index + 1, message=f'Indexed {index + 1} of {len(paths)} JPEGs')
        self.store.remove_missing(identifier, present)

    def match(self, identifier):
        self._match(identifier)

    def pilot(self, identifier):
        self._match(identifier, pilot=True)

    def recheck_designs(self, identifier):
        self._match(identifier, designs_only=True)

    def _match(self, identifier, pilot=False, designs_only=False):
        from .recognition import suggestions
        from .siblings import vectors, person_references
        from .layout_matching import DESIGN_ROLES, confirmed_design_references, confirmed_source_for_design
        job = self.store.get(identifier)
        self.store.update(identifier, message='Loading the local YuNet + SFace models.')
        if job['config'].get('engine_model') != MODEL:
            raise ValueError('Reset the previous engine results before using YuNet + SFace.')
        if not self.reference_summary(job)['can_match']:
            raise ValueError('Check and fix references before matching JPEGs.')
        self.load_engine(job)
        references = defaultdict(list)
        allowed = {c['id'] for c in job['document']['children'] if c['class_id'] in job['config']['class_ids']} - set(job['config'].get('reference_exclusions', []))
        for reference in self.effective_references(job):
            if self.paused(identifier):
                return
            if reference['child_id'] not in allowed:
                continue
            cached = self.store.cache_get(self.reference_key(reference))
            references[reference['child_id']].extend(vectors(cached))
        references = {child: values for child, values in references.items() if values}
        people = person_references(self, job)
        if not references:
            raise ValueError('No usable references. Return to References & input.')
        assets = [a for a in self.store.assets(identifier) if not a.get('blocked') and not a.get('error')]
        if designs_only:
            assets = [a for a in assets if a['role'] in DESIGN_ROLES and not a['assigned']
                      and not a.get('manual') and a['review'] != 'rejected']
            if not assets:
                self.store.update(identifier, total=0, progress=0, message='No unassigned calendars or cards need rechecking. Saved reviews were kept.')
                return
        if pilot:
            # Evenly sample ordinary photos across folder/name order, avoiding layouts
            # and reference duplicates. This is a pilot, not an accuracy measurement.
            reference_hashes = {r.get('sha256') for r in self.effective_references(job)}
            unique = {}
            for asset in sorted(assets, key=lambda a: a['path'].casefold()):
                if asset['role'] in ('photo', 'other') and asset['sha256'] not in reference_hashes:
                    unique.setdefault(asset['sha256'], asset)
            pool = list(unique.values())
            count = min(len(pool), job['config'].get('pilot_limit', 50))
            assets = [pool[round(i * (len(pool) - 1) / max(1, count - 1))] for i in range(count)]
        if not assets:
            raise ValueError('No eligible photos to match. Choose a folder with ordinary JPEG photographs.')
        examples = None
        if not pilot and any(a['role'] in DESIGN_ROLES for a in assets):
            self.store.update(identifier, message='Preparing approved photo examples for calendars and cards.')
            examples = confirmed_design_references(self, job, references)
            if examples is None:
                return
        self.store.update(identifier, total=len(assets))
        recovered, filename_links = 0, 0
        for index, asset in enumerate(assets):
            if self.paused(identifier):
                return
            try:
                path = self.source_path(job, asset)
                if checksum(path) != asset['sha256']:
                    raise ValueError('Source changed since scanning. Scan the folder again.')
                cache_key = f"faces:{FACE_CACHE_TAG}:{asset['sha256']}"
                faces = self.store.cache_get(cache_key)
                if faces is None:
                    faces = self.engine.faces(path)
                    self.store.cache_set(cache_key, faces)
                using_examples = bool(examples and examples['photos'] and asset['role'] in DESIGN_ROLES)
                gallery = examples['references'] if using_examples else references
                suggested, details = suggestions(faces, gallery, float(job['config']['threshold']), float(job['config']['margin']), people)
                asset.update(suggested=suggested, faces=details, error='')
                asset['sibling_expected'] = {child: len(values) for child, values in people.items() if child in suggested}
                asset.update(suggestion_model=MODEL, suggested_at=now(), suggestion_settings={
                    'threshold': job['config']['threshold'], 'margin': job['config']['margin'],
                    'references': 'portraits+approved-photos' if using_examples else 'portraits'})
                # Preserve earlier human assessments as evidence; reruns are assessed
                # again only when the operator explicitly approves their result.
                asset.pop('recognition_assessment', None)
                if not asset.get('manual'):
                    asset.pop('assignment_source', None)
                    asset['assigned'] = suggested
                    if examples and asset['role'] in DESIGN_ROLES:
                        source = confirmed_source_for_design(asset, examples)
                        if source and suggested and set(source['child_ids']) != set(suggested):
                            asset['assigned'] = []
                            asset['assignment_source'] = {'kind': 'conflicting-source-evidence', **source}
                        elif source and not suggested:
                            asset['assigned'] = source['child_ids']
                            asset['assignment_source'] = {'kind': 'approved-photo-filename', **source}
                            filename_links += 1
                        elif suggested and using_examples:
                            asset['assignment_source'] = {'kind': 'approved-photo-examples', 'example_photos': examples['photos']}
                    if designs_only and asset['assigned']:
                        recovered += 1
            except Exception as error:
                asset['error'] = str(error)
            self.store.put_asset(identifier, asset)
            self.store.update(identifier, progress=index + 1,
                              message=f'Matched {index + 1} of {len(assets)} JPEGs · {self.engine.device.upper()}')
        config = job['config']
        if not pilot and not designs_only:
            config['matching_stale'] = False
        if designs_only:
            config['last_design_check'] = {'files': len(assets), 'matched': recovered, 'filename_links': filename_links,
                'example_photos': examples['photos'] if examples else 0, 'finished_at': now()}
            self.store.update(identifier, config=config, message=f'Design recheck finished: {recovered} matched; {len(assets) - recovered} still unassigned. Review the new assignments. Existing approvals were kept.')
            return
        config['last_match'] = {'model': MODEL, 'scope': 'pilot' if pilot else 'all', 'files': len(assets), 'finished_at': now()}
        self.store.update(identifier, config=config, message=f"{'Pilot' if pilot else 'Matching'} finished: {len(assets)} files processed. Review assignments to measure actual accuracy.")

    @staticmethod
    def validation_summary(assets):
        processed = [a for a in assets if a.get('suggestion_model') == MODEL]
        assessed = [a['recognition_assessment'] for a in processed if a.get('recognition_assessment', {}).get('model') == MODEL]
        return {'processed': len(processed), 'with_suggestions': sum(bool(a.get('suggested')) for a in processed),
                'reviewed': len(assessed), 'exact': sum(a['exact'] for a in assessed),
                'corrected': sum(not a['exact'] for a in assessed),
                'wrong_extra_assignments': sum(len(set(a['suggested']) - set(a['confirmed'])) for a in assessed),
                'missed_assignments': sum(len(set(a['confirmed']) - set(a['suggested'])) for a in assessed)}

    def print_plan(self, job, assets):
        from .siblings import calendar_confirmed
        by_child = defaultdict(list)
        rules = policy(job)
        for asset in assets:
            if asset['review'] != 'rejected' and not asset.get('error') and not asset.get('blocked'):
                for child in confirmed(asset):
                    if not required(rules, asset, child):
                        continue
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
                    options = [a for a in by_child[child['id']] if a['role'] == source_role(product)]
                    candidates = [a for a in options if calendar_confirmed(job, child['id'], product, a, {item['id']: item for item in assets})]
                    chosen = next((a for a in candidates if a['id'] == selected), None) if selected else (candidates[0] if len(candidates) == 1 else None)
                    if chosen is None:
                        issues.append({'child_id': child['id'], 'product': product['product'],
                                       'message': f"Select a JPEG for {product['product']} ({len(options)} matching files)."})
                        continue
                    size = dimensions(product)
                    if size:
                        required_pixels = sorted(round(cm / 2.54 * 300) for cm in size)
                        actual = sorted((chosen.get('width', 0), chosen.get('height', 0)))
                        if any(have < need for have, need in zip(actual, required_pixels)):
                            issues.append({'child_id': child['id'], 'product': product['product'],
                                           'message': f"{product['product']} needs at least {required_pixels[0]} × {required_pixels[1]} pixels at 300 ppi. Choose a larger existing JPEG."})
                            continue
                    result.append({'child_id': child['id'], 'product': product['product'],
                                   'folder': safe_label(PRINT_FOLDER_NAMES.get((product['role'], product['product']), product['product'])),
                                   'asset_id': chosen['id'],
                                   'copies': product['copies'] * order['quantity']})
        return result, issues

    def export(self, identifier):
        job = self.store.get(identifier)
        assets = self.store.assets(identifier)
        rules = policy(job)
        approved = [a for a in assets if not a.get('blocked') and not a.get('error') and a['review'] != 'rejected'
                    and any(required(rules, a, child) for child in confirmed(a))]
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
        print_paths = set()
        self.store.update(identifier, total=len(approved) + len(plan))

        def child_folder(child_id):
            child = children[child_id]
            school_class = classes[child['class_id']]
            return Path(safe_label(school_class['school'], 18) + '__' + school_class['school_id'][:4],
                        safe_label(school_class['name'], 12) + '__' + school_class['id'][:4],
                        safe_label(child['name'], 24) + '__' + child['id'][:8])

        def copy(asset, relative, child_id, kind, product=None, copy_number=None):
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
            if kind == 'print':
                records[-1].update(product=product, copy_number=copy_number)

        try:
            for index, asset in enumerate(approved):
                if self.paused(identifier):
                    raise OperationPaused('Export paused. Run Export again to create a complete batch.')
                for child_id in sorted(confirmed(asset)):
                    if not required(rules, asset, child_id):
                        continue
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
                child = children[child_id]
                classroom = classes[child['class_id']]
                for number in range(1, line['copies'] + 1):
                    stem = (safe_label(child['name'], 64) + '__' + safe_label(classroom['name'], 24)
                            + '__' + child_id[:8] + '__' + asset['id'][:10] + f'__copy-{number:02}')
                    relative = Path('Print' if not issues else 'Print_INCOMPLETE') / line['folder'] / (stem + '.jpg')
                    # Preserve every copy across packages and same-name children, including
                    # case-insensitive Windows filesystems and shortened identifier collisions.
                    suffix = 1
                    while relative.as_posix().casefold() in print_paths:
                        relative = relative.with_name(stem + f'__extra-{suffix:02}.jpg')
                        suffix += 1
                    print_paths.add(relative.as_posix().casefold())
                    copy(asset, relative, child_id, 'print', product=line['product'], copy_number=number)
                self.store.update(identifier, progress=len(approved) + index + 1, message='Copying ordered prints')
            return_manifest = {'format': RETURN_FORMAT, 'batch_id': batch_id, 'job_id': identifier,
                               'snapshot_revision': job['document']['revision'], 'created_at': now(),
                               'source_revisions': [s['revision'] for s in job['config'].get('sources', [])],
                               'children': job['document']['children'], 'entries': list(return_entries.values())}
            (batch / 'album-return.json').write_bytes(canonical(return_manifest))
            report = {'format': 'avestudio-sorted-output-v1', 'completed': True, 'created_at': now(),
                      'batch_id': batch_id, 'job_id': identifier, 'snapshot_revision': job['document']['revision'],
                      'source_revisions': return_manifest['source_revisions'],
                      'files': records, 'print_complete': not issues, 'print_issues': issues,
                      'print_layout': 'product-folders-v1',
                      'unreviewed': sum(pending(a, rules) for a in assets)}
            (batch / 'output-manifest.json').write_bytes(canonical(report))
            (batch / 'README.txt').write_text('Albums contains photo JPEGs for online delivery.\n'
                'GroupedLayouts contains reviewed, ordered designs. Not-ordered designs and Card 2 are excluded.\n'
                'Print contains one folder per product/type and size, with JPEGs directly inside.\n'
                'Filenames include the child, classroom and copy number. One JPEG per ordered print.\n'
                'Card 1 is card_1_15x21; Card 3 is card_3_21x15; magnets use magnet_7x7.\n'
                'Files are byte-for-byte copies. Retro and magnet folders contain ordinary source photos for lab finishing.\n'
                'A Print_INCOMPLETE folder is NOT a complete lab order: see output-manifest.json.\n'
                'Upload album-return.json and the referenced files through the website workflow review page.\n', encoding='utf-8')
            config = job['config']
            config['last_export'] = {'batch_id': batch_id, 'folder': str(batch), 'print_complete': not issues,
                                     'print_issues': issues, 'files': len(records), 'unreviewed': report['unreviewed'],
                                     'print_layout': report['print_layout']}
            (batch / 'INCOMPLETE.txt').unlink()
            self.store.update(identifier, config=config, message='Export complete' if not issues else 'Grouped export complete; print selections need attention')
        except Exception:
            (batch / 'INCOMPLETE.txt').write_text('This batch did not finish. Do not deliver it. Create another export after resolving the reported error.', encoding='utf-8')
            raise
