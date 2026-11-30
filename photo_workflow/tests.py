"""All fixtures are synthetic. These tests never read the user's photo folders."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid
import zipfile

from PIL import Image

from .bundles import FORMAT, MODEL, canonical, read_bundle, safe_member, sha256, valid_vector
from .recognition import suggestions
from .server import ThreadingHTTPServer, handler_for
from .service import Workflow, checksum, within

CLASS = '00000000-0000-0000-0000-000000000001'
CHILD = '00000000-0000-0000-0000-000000000002'
OTHER = '00000000-0000-0000-0000-000000000003'


def snapshot():
    vector = [1.0] + [0.0] * 511
    other = [0.0, 1.0] + [0.0] * 510
    document = {'format': FORMAT, 'model': MODEL, 'exported_at': '2026-11-30T10:00:00Z',
                'classes': [{'id': CLASS, 'name': 'Test class', 'school': 'Synthetic school', 'school_id': '1', 'session': 'Test session', 'packages': []}],
                'children': [{'id': CHILD, 'profile_id': None, 'class_id': CLASS, 'name': 'Test One', 'orders': [{'code': 'A', 'quantity': 2}]},
                             {'id': OTHER, 'profile_id': None, 'class_id': CLASS, 'name': 'Test Two', 'orders': []}],
                'references': [{'id': 'ref1', 'child_id': CHILD, 'embedding': vector, 'image': None, 'sha256': None},
                               {'id': 'ref2', 'child_id': OTHER, 'embedding': other, 'image': None, 'sha256': None}], 'warnings': []}
    document['revision'] = sha256(canonical(document))
    return document


def bundle(document=None, extra=None):
    stream = BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('manifest.json', canonical(document or snapshot()))
        for name, value in (extra or {}).items():
            archive.writestr(name, value)
    stream.seek(0)
    return stream


def jpeg(path, color='blue'):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (80, 120), color).save(path, format='JPEG', dpi=(300, 300))


class FakeEngine:
    device = 'cpu'
    def __init__(self, device):
        pass
    def faces(self, path):
        return [{'box': [0.1, 0.1, 0.8, 0.8], 'embedding': [1.0] + [0.0] * 511}]


class BundleTests(unittest.TestCase):
    def test_complete_bundle_and_revision(self):
        with zipfile.ZipFile(bundle()) as archive:
            self.assertEqual(read_bundle(archive)['children'][0]['id'], CHILD)
        document = snapshot()
        document['children'][0]['name'] = 'Changed'
        with zipfile.ZipFile(bundle(document)) as archive, self.assertRaisesRegex(ValueError, 'revision'):
            read_bundle(archive)

    def test_traversal_and_unknown_files_are_rejected(self):
        for path in ('../x', '/x', 'C:/x', 'references/../x', 'references\\x', './x'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                safe_member(path)
        with zipfile.ZipFile(bundle(extra={'surprise.txt': b'x'})) as archive, self.assertRaisesRegex(ValueError, 'Unexpected'):
            read_bundle(archive)

    def test_image_integrity_and_model_are_validated(self):
        document = snapshot()
        document['model'] = 'another-model'
        with zipfile.ZipFile(bundle(document)) as archive, self.assertRaisesRegex(ValueError, 'model'):
            read_bundle(archive)
        document = snapshot()
        document['references'][0].update(image='references/test.image', sha256='wrong')
        with zipfile.ZipFile(bundle(document, {'references/test.image': b'content'})) as archive, self.assertRaisesRegex(ValueError, 'checksum'):
            read_bundle(archive)

    def test_vectors_must_be_finite_normalized_and_compatible(self):
        self.assertTrue(valid_vector([1] + [0] * 511))
        self.assertFalse(valid_vector([0] * 512))
        self.assertFalse(valid_vector([float('nan')] + [0] * 511))
        self.assertFalse(valid_vector([1, 0]))

    def test_ambiguous_and_unknown_faces_stay_unassigned(self):
        face = {'box': [0, 0, 1, 1], 'embedding': [1, 0]}
        found, details = suggestions([face], {'one': [[1, 0]], 'two': [[0.99, 0.01]]})
        self.assertEqual(found, [])
        self.assertFalse(details[0]['accepted'])
        self.assertEqual(suggestions([face], {'one': [[0, 1]]})[0], [])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.workflow = Workflow(self.root / 'data', self.source, self.root / 'output')
        self.job_id = self.workflow.import_bundle(bundle())

    def tearDown(self):
        self.temp.cleanup()

    def scan(self):
        jpeg(self.source / 'Photos_6000px' / 'cardA' / 'DSC001.jpg')
        jpeg(self.source / 'Photos_6000px' / 'cardB' / 'DSC001.jpg', 'red')
        jpeg(self.source / 'Calendars' / 'G01__Calendar__DSC001.jpg')
        jpeg(self.source / 'Cards' / 'Card_2' / 'G01__Card_2__DSC001.jpg')
        self.workflow.scan(self.job_id)
        return self.workflow.store.assets(self.job_id)

    def approve(self, asset, child=CHILD):
        self.workflow.review(self.job_id, asset['id'], {'decision': 'approved', 'child_ids': [child]})

    def test_initial_workspace_does_not_scan_or_match(self):
        self.assertEqual(self.workflow.store.assets(self.job_id), [])
        self.assertIsNone(self.workflow.engine)
        self.assertFalse((self.root / 'output').exists())

    def test_scan_preserves_duplicate_camera_names_and_blocks_card2(self):
        assets = self.scan()
        photos = [a for a in assets if a['role'] == 'photo']
        self.assertEqual(len(photos), 2)
        self.assertNotEqual(photos[0]['id'], photos[1]['id'])
        blocked = next(a for a in assets if a['blocked'])
        with self.assertRaisesRegex(ValueError, 'Card 2'):
            self.approve(blocked)

    @patch('photo_workflow.recognition.FaceEngine', FakeEngine)
    def test_manual_corrections_and_rejections_survive_matching(self):
        assets = self.scan()
        eligible = [a for a in assets if not a['blocked']]
        self.approve(eligible[0], OTHER)
        self.workflow.review(self.job_id, eligible[1]['id'], {'decision': 'rejected', 'child_ids': []})
        self.workflow.match(self.job_id)
        corrected = self.workflow.store.asset(self.job_id, eligible[0]['id'])
        rejected = self.workflow.store.asset(self.job_id, eligible[1]['id'])
        self.assertEqual(corrected['assigned'], [OTHER])
        self.assertEqual(corrected['suggested'], [CHILD])
        self.assertEqual(corrected['review'], 'approved')
        self.assertEqual(rejected['review'], 'rejected')
        self.assertEqual(rejected['assigned'], [])

    def test_changed_source_invalidates_approval_on_rescan(self):
        assets = self.scan()
        asset = next(a for a in assets if a['role'] == 'photo')
        self.approve(asset)
        jpeg(self.source / asset['path'], 'green')
        self.workflow.scan(self.job_id)
        changed = self.workflow.store.asset(self.job_id, asset['id'])
        self.assertEqual(changed['review'], 'pending')
        self.assertEqual(changed['assigned'], [])

    def test_export_is_byte_identical_multiplies_copies_and_excludes_card2(self):
        assets = self.scan()
        asset = next(a for a in assets if a['role'] == 'photo')
        self.approve(asset)
        self.workflow.configure(self.job_id, {'recipes': {'A': [{'product': 'test_print', 'role': 'photo', 'copies': 2}]}})
        original = checksum(self.source / asset['path'])
        self.workflow.export(self.job_id)
        result = self.workflow.store.get(self.job_id)['config']['last_export']
        directory = Path(result['folder'])
        self.assertFalse((directory / 'INCOMPLETE.txt').exists())
        files = list(directory.rglob('*.jpg'))
        self.assertEqual(len(list((directory / 'Print').rglob('*.jpg'))), 4)
        self.assertEqual(len(list((directory / 'Albums').rglob('*.jpg'))), 1)
        self.assertTrue(all(checksum(path) == original for path in files))
        self.assertEqual(checksum(self.source / asset['path']), original)
        returned = json.loads((directory / 'album-return.json').read_text())
        self.assertEqual(returned['entries'][0]['child_ids'], [CHILD])
        self.assertNotIn('Card_2', '\n'.join(str(path) for path in files))

    def test_shared_photo_has_explicit_multi_child_return_assignments(self):
        asset = next(a for a in self.scan() if a['role'] == 'photo')
        self.workflow.review(self.job_id, asset['id'], {'decision': 'approved', 'child_ids': [CHILD, OTHER]})
        self.workflow.export(self.job_id)
        batch = Path(self.workflow.store.get(self.job_id)['config']['last_export']['folder'])
        entries = json.loads((batch / 'album-return.json').read_text())['entries']
        self.assertEqual(len(entries), 1)
        self.assertEqual(set(entries[0]['child_ids']), {CHILD, OTHER})

    def test_unresolved_print_selection_is_marked_incomplete(self):
        for asset in self.scan():
            if asset['role'] == 'photo':
                self.approve(asset)
        self.workflow.export(self.job_id)
        result = self.workflow.store.get(self.job_id)['config']['last_export']
        self.assertFalse(result['print_complete'])
        self.assertTrue(result['print_issues'])
        self.assertFalse((Path(result['folder']) / 'Print').exists())
        self.assertTrue((Path(result['folder']) / 'Print_INCOMPLETE').is_dir())

    def test_export_refuses_changed_source_even_without_rescan(self):
        asset = next(a for a in self.scan() if a['role'] == 'photo')
        self.approve(asset)
        jpeg(self.source / asset['path'], 'yellow')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            self.workflow.export(self.job_id)
        self.assertIsNone(self.workflow.store.get(self.job_id)['config']['last_export'])
        self.assertEqual(len(list((self.root / 'output').rglob('INCOMPLETE.txt'))), 1)

    def test_low_resolution_prints_are_reported_without_resizing(self):
        asset = next(a for a in self.scan() if a['role'] == 'photo')
        self.approve(asset)
        plan, issues = self.workflow.print_plan(self.workflow.store.get(self.job_id), self.workflow.store.assets(self.job_id))
        self.assertFalse(any(p['product'] == 'photo_15x20' for p in plan))
        self.assertTrue(any('300 ppi' in p['message'] for p in issues))

    def test_paths_and_children_are_scoped(self):
        with self.assertRaises(ValueError):
            within(self.source, '../outside')
        with self.assertRaises(ValueError):
            self.workflow.configure(self.job_id, {'dataset': '../outside'})
        asset = next(a for a in self.scan() if a['role'] == 'photo')
        with self.assertRaises(ValueError):
            self.workflow.review(self.job_id, asset['id'], {'decision': 'approved', 'child_ids': ['stranger']})

    def test_queue_and_restart_never_start_unrequested_jobs(self):
        self.workflow.start(self.job_id, 'scan')
        with self.assertRaises(ValueError):
            self.workflow.start(self.job_id, 'scan')
        self.workflow.store.recover()
        self.assertIsNone(self.workflow.store.pending())
        self.assertEqual(self.workflow.store.get(self.job_id)['status'], 'paused')

    def test_http_requires_local_host_and_mutation_token(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.workflow))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with urllib.request.urlopen(base + '/api/state') as response:
                self.assertEqual(len(json.load(response)['jobs']), 1)
            request = urllib.request.Request(base + '/api/jobs/' + self.job_id + '/scan', data=b'{}', method='POST')
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 403)
            request = urllib.request.Request(base + '/api/state', headers={'Host': 'attacker.example'})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 403)
            with urllib.request.urlopen(base) as response:
                self.assertIn(b'Every photo.', response.read())
        finally:
            server.shutdown()
            server.server_close()
