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
from PIL.TiffImagePlugin import IFDRational

from .bundles import FORMAT, MODEL, canonical, read_bundle, safe_member, sha256, valid_vector
from .recognition import MODEL as LOCAL_MODEL, suggestions, valid_embedding
from .server import ThreadingHTTPServer, handler_for
from .service import Workflow, checksum, within

CLASS = '00000000-0000-0000-0000-000000000001'
CHILD = '00000000-0000-0000-0000-000000000002'
OTHER = '00000000-0000-0000-0000-000000000003'


def portrait(color):
    stream = BytesIO()
    Image.new('RGB', (80, 120), color).save(stream, format='JPEG', dpi=(300, 300))
    return stream.getvalue()


def snapshot():
    vector = [1.0] + [0.0] * 127
    other = [0.0, 1.0] + [0.0] * 126
    document = {'format': FORMAT, 'model': MODEL, 'exported_at': '2026-11-30T10:00:00Z',
                'classes': [{'id': CLASS, 'name': 'Test class', 'school': 'Synthetic school', 'school_id': '1', 'session': 'Test session', 'packages': []}],
                'children': [{'id': CHILD, 'profile_id': None, 'class_id': CLASS, 'name': 'Test One', 'orders': [{'code': 'A', 'quantity': 2}]},
                             {'id': OTHER, 'profile_id': None, 'class_id': CLASS, 'name': 'Test Two', 'orders': []}],
                'references': [{'id': 'ref1', 'child_id': CHILD, 'embedding': vector, 'image': 'references/ref1.image', 'sha256': sha256(portrait('blue'))},
                               {'id': 'ref2', 'child_id': OTHER, 'embedding': other, 'image': 'references/ref2.image', 'sha256': sha256(portrait('red'))}], 'warnings': []}
    document['revision'] = sha256(canonical(document))
    return document


def bundle(document=None, extra=None):
    stream = BytesIO()
    document = document or snapshot()
    images = {sha256(portrait(color)): portrait(color) for color in ('blue', 'red')}
    files = {r['image']: images[r['sha256']] for r in document['references'] if r.get('image') and r.get('sha256') in images}
    files.update(extra or {})
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('manifest.json', canonical(document))
        for name, value in files.items():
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
        vector = [0.0, 1.0] + [0.0] * 126 if path and str(path).endswith('ref2.image') else [1.0] + [0.0] * 127
        return [{'box': [0.1, 0.1, 0.8, 0.8], 'embedding': vector, 'usable': True}]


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
        self.assertTrue(valid_vector([1] + [0] * 127))
        self.assertFalse(valid_vector([0] * 512))
        self.assertFalse(valid_vector([float('nan')] + [0] * 511))
        self.assertFalse(valid_vector([1, 0]))

    def test_ambiguous_and_unknown_faces_stay_unassigned(self):
        face = {'box': [0, 0, 1, 1], 'embedding': [1.0] + [0.0] * 127}
        found, details = suggestions([face], {'one': [[1.0] + [0.0] * 127], 'two': [[0.99995, 0.01] + [0.0] * 126]})
        self.assertEqual(found, [])
        self.assertFalse(details[0]['accepted'])
        self.assertEqual(suggestions([face], {'one': [[0.0, 1.0] + [0.0] * 126]})[0], [])


@patch('photo_workflow.recognition.FaceEngine', FakeEngine)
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

    def test_library_retains_class_names_sessions_and_independent_saved_batches(self):
        assets = self.scan()
        self.approve(next(a for a in assets if a['role'] == 'photo'))
        original = self.workflow.store.get(self.job_id)
        second = snapshot()
        second['classes'][0]['name'] = 'Clasa Pregătitoare 2026'
        second['classes'][0]['session'] = 'Iarna 2026'
        second['classes'].append({'id': 'class-2', 'name': 'Clasa 1 A', 'school': 'Second school',
                                  'school_id': '2', 'session': 'Primăvara 2026', 'packages': []})
        second_id = self.workflow.store.create(second, original['config'])
        rows = {r['id']: r for r in self.workflow.store.list()}
        self.assertEqual(rows[self.job_id]['name'], 'Test class')
        self.assertEqual(rows[self.job_id]['classrooms'][0]['name'], 'Test class')
        self.assertEqual(rows[self.job_id]['approved'], 1)
        self.assertEqual(rows[self.job_id]['indexed'], len(assets))
        self.assertEqual(rows[second_id]['name'], '2 classrooms')
        self.assertEqual(rows[second_id]['classrooms'][0]['name'], 'Clasa Pregătitoare 2026')
        self.assertEqual(rows[second_id]['classrooms'][0]['session'], 'Iarna 2026')
        self.assertEqual(rows[second_id]['classrooms'][0]['children'], 2)
        self.assertEqual(rows[second_id]['classrooms'][1]['children'], 0)
        self.assertEqual(rows[second_id]['approved'], 0)
        self.assertEqual(self.workflow.store.get(self.job_id), original)

    def test_scan_preserves_duplicate_camera_names_and_blocks_card2(self):
        assets = self.scan()
        photos = [a for a in assets if a['role'] == 'photo']
        self.assertEqual(len(photos), 2)
        self.assertNotEqual(photos[0]['id'], photos[1]['id'])
        blocked = next(a for a in assets if a['blocked'])
        with self.assertRaisesRegex(ValueError, 'Card 2'):
            self.approve(blocked)

    def test_scan_saves_exif_rational_dpi_without_changing_jpeg(self):
        path = self.source / 'Photos_6000px' / 'exif-resolution.jpg'
        path.parent.mkdir(parents=True)
        exif = Image.Exif()
        exif[282] = IFDRational(3001, 10)
        exif[283] = IFDRational(3001, 10)
        exif[296] = 2
        # No JFIF dpi argument: Pillow reads the EXIF rational resolution.
        Image.new('RGB', (80, 120), 'blue').save(path, format='JPEG', exif=exif)
        original = checksum(path)
        self.workflow.scan(self.job_id)
        asset, = self.workflow.store.assets(self.job_id)
        self.assertEqual(asset['dpi'], [300.1, 300.1])
        self.assertTrue(all(type(value) is float for value in asset['dpi']))
        self.assertEqual(asset['error'], '')
        self.assertEqual(checksum(path), original)

    @patch('photo_workflow.recognition.FaceEngine', FakeEngine)
    def test_manual_corrections_and_rejections_survive_matching(self):
        assets = self.scan()
        eligible = [a for a in assets if not a['blocked']]
        eligible.sort(key=lambda a: a['sha256'] != sha256(portrait('blue')))
        self.approve(eligible[0], OTHER)
        self.workflow.review(self.job_id, eligible[1]['id'], {'decision': 'rejected', 'child_ids': []})
        self.workflow.check_references(self.job_id)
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

    def test_add_classrooms_preserves_scan_reviews_and_survives_restart(self):
        assets = self.scan()
        asset = next(a for a in assets if a['role'] == 'photo')
        self.approve(asset)
        second = snapshot()
        second['classes'][0].update(id='class-two', name='Second class')
        for index, child in enumerate(second['children']):
            child.update(id=f'second-child-{index}', class_id='class-two')
            second['references'][index].update(id=f'second-ref-{index}', child_id=child['id'])
        second['revision'] = sha256(canonical({k: v for k, v in second.items() if k != 'revision'}))
        self.assertEqual(self.workflow.import_bundle(bundle(second), self.job_id), self.job_id)
        self.workflow.import_bundle(bundle(second), self.job_id)  # idempotent exact repeat
        reopened = Workflow(self.root / 'data', self.source, self.root / 'output')
        job = reopened.job(self.job_id)
        self.assertEqual(len(job['document']['classes']), 2)
        self.assertEqual(len(job['document']['children']), 4)
        self.assertEqual(len(job['assets']), len(assets))
        self.assertEqual(reopened.store.asset(self.job_id, asset['id'])['review'], 'approved')
        self.assertEqual(len(job['config']['sources']), 2)
        self.assertTrue(job['config']['matching_stale'])
        changed = snapshot()
        changed['children'][0]['name'] = 'New name'
        changed['revision'] = sha256(canonical({k: v for k, v in changed.items() if k != 'revision'}))
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            reopened.import_bundle(bundle(changed), self.job_id)
        self.assertEqual(len(reopened.job(self.job_id)['document']['children']), 4)

    @patch('photo_workflow.recognition.FaceEngine', FakeEngine)
    def test_reference_preflight_blocks_matching_until_replacement_is_checked(self):
        self.scan()
        with self.assertRaisesRegex(ValueError, 'Check references'):
            self.workflow.start(self.job_id, 'match')
        self.workflow.check_references(self.job_id)
        # Supply an image with a saved vector: image usability must still be checked.
        document = snapshot()
        stream = BytesIO()
        Image.new('RGB', (80, 120), 'green').save(stream, format='JPEG')
        content = stream.getvalue()
        document['references'][0].update(image='references/portrait.image', sha256=sha256(content))
        document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
        identifier = self.workflow.import_bundle(bundle(document, {'references/portrait.image': content}))
        with patch.object(FakeEngine, 'faces', return_value=[]) as detect:
            self.workflow.check_references(identifier)
            self.assertEqual(detect.call_count, 1)  # only the reference, no input JPEGs
        summary = self.workflow.job(identifier)['reference_summary']
        self.assertEqual(summary['unresolved'], 1)
        self.assertFalse(summary['can_match'])
        self.assertIn('No usable face', summary['children'][0]['message'])
        self.workflow.scan(identifier)
        asset = next(a for a in self.workflow.store.assets(identifier) if a['role'] == 'photo')
        self.workflow.review(identifier, asset['id'], {'decision': 'approved', 'child_ids': [CHILD]})
        original = checksum(self.source / asset['path'])
        self.workflow.replace_reference(identifier, CHILD, asset_id=asset['id'])
        self.assertEqual(self.workflow.store.get(identifier)['operation'], 'check_references')
        self.workflow.check_references(identifier)
        self.workflow.store.update(identifier, status='ready')  # simulate worker completion
        reopened = Workflow(self.root / 'data', self.source, self.root / 'output')
        job = reopened.job(identifier)
        self.assertTrue(job['reference_summary']['can_match'])
        self.assertTrue(job['document']['references'][-1]['local'])
        self.assertTrue(job['config']['matching_stale'])
        self.assertEqual(reopened.store.asset(identifier, asset['id'])['review'], 'approved')
        self.assertEqual(checksum(self.source / asset['path']), original)
        self.assertEqual(reopened.store.get(identifier)['document']['references'][0]['sha256'], sha256(content))
        self.assertNotIn('embedding', job['document']['references'][0])

    @patch('photo_workflow.recognition.FaceEngine', FakeEngine)
    def test_uploaded_reference_multiple_faces_and_explicit_skip(self):
        self.workflow.check_references(self.job_id)
        portrait = BytesIO()
        Image.new('RGB', (80, 120), 'green').save(portrait, format='PNG')
        self.workflow.replace_reference(self.job_id, CHILD, content=portrait.getvalue())
        with patch.object(FakeEngine, 'faces', return_value=FakeEngine('cpu').faces(None) * 2):
            self.workflow.check_references(self.job_id)
        self.workflow.store.update(self.job_id, status='ready')
        summary = self.workflow.job(self.job_id)['reference_summary']
        self.assertIn('More than one face', summary['children'][0]['message'])
        self.assertFalse(summary['can_match'])
        self.workflow.replace_reference(self.job_id, CHILD, skipped=True)
        self.assertTrue(self.workflow.job(self.job_id)['reference_summary']['can_match'])
        self.workflow.replace_reference(self.job_id, CHILD, skipped=False)
        self.assertFalse(self.workflow.job(self.job_id)['reference_summary']['can_match'])
        with self.assertRaises(OSError):
            self.workflow.replace_reference(self.job_id, CHILD, content=b'not an image')

    def test_one_good_reference_is_sufficient_and_missing_references_are_reported(self):
        document = self.workflow.store.get(self.job_id)['document']
        document['references'].append({'id': 'bad-extra', 'child_id': CHILD, 'image': None, 'embedding': None, 'sha256': None})
        document['references'] = [r for r in document['references'] if r['child_id'] != OTHER]
        self.workflow.store.replace_snapshot(self.job_id, document, self.workflow.store.get(self.job_id)['config'])
        self.workflow.check_references(self.job_id)
        summary = self.workflow.job(self.job_id)['reference_summary']
        self.assertEqual(summary['children'][0]['status'], 'ready')
        self.assertEqual(summary['children'][1]['message'], 'No reference supplied')
        self.assertEqual(summary['unresolved'], 1)

    @patch('photo_workflow.recognition.FaceEngine', FakeEngine)
    def test_two_zip_portrait_paths_and_multi_class_output(self):
        identifier = None
        contents = []
        for number, color in enumerate(('blue', 'red')):
            document = snapshot()
            image = BytesIO()
            Image.new('RGB', (80, 120), color).save(image, format='JPEG')
            contents.append(image.getvalue())
            if number:
                document['classes'][0]['id'] = 'another-class'
                for index, child in enumerate(document['children']):
                    child.update(id=f'new-child-{index}', class_id='another-class')
                    document['references'][index].update(id=f'new-ref-{index}', child_id=child['id'])
            document['references'][0].update(image='references/same.image', sha256=sha256(contents[-1]))
            images = {'references/same.image': contents[-1]}
            if number:
                repeated = snapshot()
                repeated['references'][0].update(image='references/first.image', sha256=sha256(contents[0]))
                for collection in ('classes', 'children', 'references'):
                    document[collection].extend(repeated[collection])
                images['references/first.image'] = contents[0]
            document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
            identifier = self.workflow.import_bundle(bundle(document, images), identifier)
        saved = self.workflow.store.get(identifier)
        refs = [r for r in saved['document']['references'] if r['child_id'] in (CHILD, 'new-child-0')]
        self.assertEqual(len(saved['document']['classes']), 2)
        self.assertEqual(len(saved['document']['children']), 4)
        self.assertEqual([self.workflow.reference_path(saved, r).read_bytes() for r in refs], contents)
        self.workflow.check_references(identifier)
        self.assertTrue(self.workflow.job(identifier)['reference_summary']['can_match'])
        self.scan()
        self.workflow.scan(identifier)
        asset = next(a for a in self.workflow.store.assets(identifier) if a['role'] == 'photo')
        self.workflow.review(identifier, asset['id'], {'decision': 'approved', 'child_ids': [CHILD, 'new-child-0']})
        self.workflow.export(identifier)
        batch = Path(self.workflow.store.get(identifier)['config']['last_export']['folder'])
        entries = json.loads((batch / 'album-return.json').read_text())['entries']
        self.assertEqual(len(entries), 2)
        self.assertEqual({e['class_id'] for e in entries}, {CLASS, 'another-class'})
        self.assertTrue(all(checksum(batch / e['path']) == asset['sha256'] for e in entries))

    def test_legacy_vectors_are_never_used_by_sface(self):
        document = snapshot()
        for reference in document['references']:
            reference.update(image=None, sha256=None)
        document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
        identifier = self.workflow.import_bundle(bundle(document))
        self.workflow.check_references(identifier)
        summary = self.workflow.job(identifier)['reference_summary']
        self.assertFalse(summary['can_match'])
        self.assertEqual(summary['unresolved'], 2)
        self.assertIn('older saved face vectors cannot be reused', summary['children'][0]['message'])
        reference = self.workflow.store.get(self.job_id)['document']['references'][0]
        self.workflow.store.cache_set(f"faces:{MODEL}:{reference['sha256']}", [{'embedding': [1.0] + [0.0] * 511}])
        self.workflow.check_references(self.job_id)
        check = self.workflow.store.cache_get(self.workflow.reference_key(reference))
        self.assertTrue(valid_embedding(check['embedding']))
        self.assertEqual(len(check['embedding']), 128)

    def test_failed_detections_from_previous_cutoff_are_rechecked(self):
        references = self.workflow.store.get(self.job_id)['document']['references']
        for reference in references:
            digest = reference['sha256']
            self.workflow.store.cache_set(f'faces:{LOCAL_MODEL}:{digest}', [])
            self.workflow.store.cache_set(f'reference-check:v2:{LOCAL_MODEL}:{digest}',
                {'status': 'problem', 'embedding': None, 'face_count': 0, 'message': 'No usable face detected.'})
        with patch.object(FakeEngine, 'faces', wraps=FakeEngine('cpu').faces) as detect:
            self.workflow.check_references(self.job_id)
            self.assertEqual(detect.call_count, 2)
            self.workflow.check_references(self.job_id)
            self.assertEqual(detect.call_count, 2)  # current successful detections stay cached
        summary = self.workflow.job(self.job_id)['reference_summary']
        self.assertEqual(summary['ready'], 2)
        self.assertTrue(summary['can_match'])

    def test_pilot_samples_ordinary_photos_and_counts_manual_corrections(self):
        for i in range(12):
            jpeg(self.source / 'Photos' / f'{i:02}.jpg', (20 + i * 10, 100, 130))
        jpeg(self.source / 'Calendar' / 'layout.jpg', 'yellow')
        self.workflow.scan(self.job_id)
        self.workflow.check_references(self.job_id)
        self.workflow.configure(self.job_id, {'pilot_limit': 4})
        self.workflow.pilot(self.job_id)
        job = self.workflow.job(self.job_id)
        processed = [a for a in job['assets'] if a.get('suggestion_model') == LOCAL_MODEL]
        self.assertEqual(len(processed), 4)
        self.assertTrue(all(a['role'] == 'photo' for a in processed))
        self.assertEqual(job['validation']['reviewed'], 0)
        self.approve(processed[0], OTHER)
        self.approve(processed[1], CHILD)
        result = self.workflow.job(self.job_id)['validation']
        self.assertEqual((result['reviewed'], result['exact'], result['corrected']), (2, 1, 1))
        self.assertEqual((result['wrong_extra_assignments'], result['missed_assignments']), (1, 1))

    def test_verified_backup_precedes_complete_sorting_reset(self):
        from .reset_sorting import reset
        import tarfile
        assets = self.scan()
        self.workflow.check_references(self.job_id)
        asset = next(a for a in assets if a['role'] == 'photo')
        self.approve(asset)
        self.workflow.configure(self.job_id, {'print_selections': {CHILD + ':photo_15x20': asset['id']}})
        document = self.workflow.store.get(self.job_id)['document']
        hashes = {p: checksum(p) for p in self.source.rglob('*.jpg')}
        backup = self.root / 'backups' / 'before-reset.tar.gz'
        report = reset(self.root / 'data', backup)
        self.assertEqual(report['cleared']['assets'], len(assets))
        self.assertTrue(backup.is_file())
        with tarfile.open(backup) as archive:
            self.assertIn('workspace.sqlite3', archive.getnames())
            self.assertGreater(len(archive.getmembers()), 2)
        job = Workflow(self.root / 'data', self.source, self.root / 'output').job(self.job_id)
        self.assertEqual(job['document'], {**document, 'references': [{k: v for k, v in r.items() if k != 'embedding'} for r in document['references']]})
        self.assertEqual(job['assets'], [])
        self.assertEqual(job['config']['print_selections'], {})
        self.assertIsNone(job['config']['last_export'])
        self.assertEqual(job['config']['engine_model'], LOCAL_MODEL)
        self.assertFalse(job['reference_summary']['can_match'])
        self.assertEqual(hashes, {p: checksum(p) for p in hashes})
        with self.assertRaisesRegex(ValueError, 'new backup'):
            reset(self.root / 'data', backup)

    def test_original_resolution_alignment_and_quality_gates(self):
        import cv2
        import numpy as np
        from .opencv_engine import FaceEngine as OpenCVEngine
        engine = object.__new__(OpenCVEngine)
        engine.cv = cv2
        class Detector:
            def setInputSize(self, size):
                self.size = size
            def detect(self, image):
                return None, np.array([[100, 100, 120, 160, 130, 140, 190, 140, 160, 170, 140, 200, 180, 200, .99]], dtype=np.float32)
        class Embedder:
            def alignCrop(self, image, face):
                self.input_shape = image.shape
                self.landmarks = face.copy()
                return image[100:212, 100:212]
            def feature(self, aligned):
                return np.array([[1.0] + [0.0] * 127], dtype=np.float32)
        engine.detector, engine.embedder = Detector(), Embedder()
        path = self.source / 'alignment.jpg'
        texture = np.random.default_rng(7).integers(0, 255, size=(2400, 3600, 3), dtype=np.uint8)
        Image.fromarray(texture).save(path)
        before = checksum(path)
        face, = engine.faces(path)
        self.assertEqual(engine.embedder.input_shape, (2400, 3600, 3))
        self.assertLessEqual(max(engine.detector.size), 2048)
        self.assertGreater(engine.embedder.landmarks[4], 130)
        self.assertTrue(valid_embedding(face['embedding']))
        self.assertTrue(face['usable'])
        self.assertEqual(checksum(path), before)
        face['usable'] = False
        face['quality']['issues'] = ['Face too small']
        proposed, details = suggestions([face], {CHILD: [face['embedding']]})
        self.assertEqual(proposed, [])
        self.assertIn('Face too small', details[0]['reason'])

    def test_http_requires_local_host_and_mutation_token(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.workflow))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with urllib.request.urlopen(base + '/api/state') as response:
                state = json.load(response)
                self.assertEqual(len(state['jobs']), 1)
                self.assertTrue(state['database'].endswith('workspace.sqlite3'))
            headers = {'X-Workflow-Token': state['token'], 'Content-Type': 'application/octet-stream'}
            request = urllib.request.Request(base + '/api/import', data=bundle().getvalue(), headers=headers)
            with urllib.request.urlopen(request) as response:
                imported = json.load(response)['id']
            request = urllib.request.Request(base + f'/api/jobs/{imported}/import', data=bundle().getvalue(), headers=headers)
            with urllib.request.urlopen(request) as response:
                self.assertEqual(json.load(response)['id'], imported)
            portrait = BytesIO()
            Image.new('RGB', (80, 120), 'blue').save(portrait, format='JPEG')
            request = urllib.request.Request(base + f'/api/jobs/{imported}/reference/{CHILD}', data=portrait.getvalue(), headers=headers)
            with urllib.request.urlopen(request) as response:
                self.assertTrue(json.load(response)['ok'])
            ref = self.workflow.job(imported)['document']['references'][-1]
            with urllib.request.urlopen(base + f'/api/jobs/{imported}/reference/{ref["id"]}') as response:
                self.assertEqual(response.headers['Content-Type'], 'image/jpeg')
                self.assertTrue(response.read().startswith(b'\xff\xd8'))
            request = urllib.request.Request(base + '/api/jobs/' + self.job_id + '/scan', data=b'{}', method='POST')
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 403)
            request = urllib.request.Request(base + '/api/state', headers={'Host': 'attacker.example'})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 403)
            with urllib.request.urlopen(base) as response:
                self.assertIn(b'Start with your schools.', response.read())
        finally:
            server.shutdown()
            server.server_close()
