"""Synthetic school import/review/reset and Windows mounting contract checks."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from .tests import snapshot, bundle, jpeg, portrait, FakeEngine, CHILD, OTHER, CLASS
from .bundles import canonical, sha256
from .service import Workflow
from .classroom_review import approve_scope, remove_child, add_to_child, revision, requirements
from .host_bridge import FolderHost, folder_path, handler_for as folder_handler
from .reset_workspace import reset
from .store import Store
from .resync import resync_bundle


@patch('photo_workflow.recognition.FaceEngine', FakeEngine)
class SchoolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'school-photos'
        self.source.mkdir()
        self.workflow = Workflow(self.root / 'data', self.source, self.root / 'output')
        self.job = self.workflow.import_bundle(bundle())
        jpeg(self.source / 'Photos' / 'ordinary.jpg')
        jpeg(self.source / 'Calendars' / 'calendar.jpg')
        self.workflow.scan(self.job)

    def tearDown(self):
        self.temp.cleanup()

    def shared(self):
        asset = next(a for a in self.workflow.store.assets(self.job) if a['role'] == 'photo')
        asset['assigned'] = [CHILD, OTHER]
        self.workflow.store.put_asset(self.job, asset)
        return asset

    def test_requirements_count_copies_without_requiring_duplicate_source_files(self):
        assets = self.workflow.store.assets(self.job)
        for asset in assets:
            asset['assigned'] = [CHILD]
        job = self.workflow.store.get(self.job)
        child = next(c for c in job['document']['children'] if c['id'] == CHILD)
        child['orders'] = [{'code': 'B', 'quantity': 2}, {'code': 'D', 'quantity': 3}]
        before = deepcopy((job, assets))
        rows = {r['role']: r for r in requirements(job, assets)[CHILD]['roles']}
        self.assertEqual((rows['calendar']['copies'], rows['calendar']['files'], rows['calendar']['missing']), (2, 1, False))
        self.assertEqual((rows['photo']['copies'], rows['photo']['files'], rows['photo']['missing']), (6, 1, False))
        self.assertEqual((rows['card_1']['copies'], rows['card_1']['files'], rows['card_1']['missing']), (2, 0, True))
        self.assertEqual((rows['magnet']['copies'], rows['magnet']['files'], rows['magnet']['missing']), (3, 0, False))
        self.assertTrue(rows['magnet']['photo_source'])
        self.assertEqual((job, assets), before)

    def test_requirements_exclude_unusable_files_and_count_shared_pending_assignments(self):
        assets = self.workflow.store.assets(self.job)
        calendar = next(a for a in assets if a['role'] == 'calendar')
        calendar.update(assigned=[CHILD, OTHER], review='pending')
        job = self.workflow.store.get(self.job)
        for child in job['document']['children']:
            child['orders'] = [{'code': 'A', 'quantity': 1}]
        for child in (CHILD, OTHER):
            row = next(r for r in requirements(job, assets)[child]['roles'] if r['role'] == 'calendar')
            self.assertEqual((row['files'], row['missing']), (1, False))
        for invalid in ({'review': 'rejected'}, {'error': 'Unreadable'}, {'blocked': True}):
            with self.subTest(invalid=invalid):
                damaged = deepcopy(assets)
                next(a for a in damaged if a['role'] == 'calendar').update(invalid)
                row = next(r for r in requirements(job, damaged)[CHILD]['roles'] if r['role'] == 'calendar')
                self.assertEqual((row['files'], row['missing']), (0, True))

    def test_requirements_respect_explicit_photo_sources_and_unknown_packages(self):
        assets = self.workflow.store.assets(self.job)
        photo = next(a for a in assets if a['role'] == 'photo')
        photo['assigned'] = [CHILD]
        job = self.workflow.store.get(self.job)
        child = next(c for c in job['document']['children'] if c['id'] == CHILD)
        child['orders'] = [{'code': 'D', 'quantity': 2}, {'code': 'CUSTOM', 'quantity': 1}]
        job['config']['print_selections'][CHILD + ':magnet'] = photo['id']
        summary = requirements(job, assets)[CHILD]
        row = next(r for r in summary['roles'] if r['role'] == 'magnet')
        self.assertEqual((row['copies'], row['files'], row['missing'], row['selected_source']), (2, 0, False, True))
        self.assertEqual(summary['unconfigured'], ['CUSTOM'])
        photo['assigned'] = [OTHER]
        row = next(r for r in requirements(job, assets)[CHILD]['roles'] if r['role'] == 'magnet')
        self.assertTrue(row['missing'])
        child['orders'] = []
        self.assertFalse(requirements(job, assets)[CHILD]['has_orders'])

    def approve(self, **scope):
        job = self.workflow.job(self.job)
        ids = {c['id'] for c in job['document']['children'] if c['id'] == scope.get('child_id') or c['class_id'] == scope.get('class_id')}
        items = [{'id': a['id'], 'revision': a['review_revision']} for a in job['assets'] if set(a['delivery_child_ids']) & ids and not a.get('blocked') and not a.get('error') and a['review'] != 'rejected']
        approve_scope(self.workflow, self.job, {**scope, 'items': items})

    def test_child_approval_does_not_approve_another_child_in_shared_photo(self):
        asset = self.shared()
        self.approve(child_id=CHILD)
        first = self.workflow.store.asset(self.job, asset['id'])
        self.assertEqual(first['review'], 'pending')
        self.assertEqual(first['approved_child_ids'], [CHILD])
        self.approve(child_id=OTHER)
        self.assertEqual(self.workflow.store.asset(self.job, asset['id'])['review'], 'approved')

    def add_photos(self, child=CHILD, assets=None, scope='unsorted'):
        assets = assets if assets is not None else self.workflow.store.assets(self.job)
        return add_to_child(self.workflow, self.job, {'child_id': child, 'scope': scope,
            'items': [{'id': asset['id'], 'revision': revision(asset)} for asset in assets]})

    def test_add_unsorted_photos_and_designs_is_pending_and_survives_matching(self):
        assets = self.workflow.store.assets(self.job)
        originals = {asset['path']: (self.source / asset['path']).read_bytes() for asset in assets}
        self.assertEqual(self.add_photos(child=OTHER), 2)
        self.workflow.check_references(self.job)
        self.workflow.match(self.job)
        for asset in self.workflow.store.assets(self.job):
            self.assertEqual(asset['assigned'], [OTHER])
            self.assertTrue(asset['manual'])
            self.assertEqual(asset['review'], 'pending')
            self.assertEqual(asset['approved_child_ids'], [])
            self.assertEqual((self.source / asset['path']).read_bytes(), originals[asset['path']])

    def test_add_shared_photo_keeps_other_child_approval_until_new_child_is_approved(self):
        asset = next(a for a in self.workflow.store.assets(self.job) if a['role'] == 'photo')
        self.add_photos(assets=[asset])
        self.approve(child_id=CHILD)
        asset = self.workflow.store.asset(self.job, asset['id'])
        self.assertEqual(self.add_photos(child=OTHER, assets=[asset], scope='all'), 1)
        asset = self.workflow.store.asset(self.job, asset['id'])
        self.assertEqual(set(asset['assigned']), {CHILD, OTHER})
        self.assertEqual(asset['approved_child_ids'], [CHILD])
        self.assertEqual(asset['review'], 'pending')
        self.approve(child_id=OTHER)
        self.assertEqual(self.workflow.store.asset(self.job, asset['id'])['review'], 'approved')

    def test_add_photos_stale_selection_is_atomic(self):
        assets = self.workflow.store.assets(self.job)
        payload = {'child_id': CHILD, 'items': [{'id': a['id'], 'revision': revision(a)} for a in assets]}
        changed = deepcopy(assets[-1])
        changed['assigned'] = [OTHER]
        self.workflow.store.put_asset(self.job, changed)
        with self.assertRaisesRegex(ValueError, 'changed'):
            add_to_child(self.workflow, self.job, payload)
        self.assertEqual(self.workflow.store.asset(self.job, assets[0]['id'])['assigned'], [])
        self.assertEqual(self.workflow.store.asset(self.job, assets[-1]['id'])['assigned'], [OTHER])

    def test_add_photos_rejects_ineligible_assigned_or_missing_images_without_partial_updates(self):
        assets = self.workflow.store.assets(self.job)
        for change in ({'blocked': True}, {'error': 'Unreadable'}, {'review': 'rejected'}, {'role': 'excluded'}, {'assigned': [OTHER]}):
            with self.subTest(change=change):
                changed = {**assets[-1], **change}
                self.workflow.store.put_asset(self.job, changed)
                with self.assertRaises(ValueError):
                    self.add_photos(assets=[assets[0], changed])
                self.assertEqual(self.workflow.store.asset(self.job, assets[0]['id'])['assigned'], [])
        with self.assertRaisesRegex(ValueError, 'not found'):
            self.add_photos(assets=[assets[0], {'id': 'missing-image'}])
        self.assertEqual(self.workflow.store.asset(self.job, assets[0]['id'])['assigned'], [])

    def test_add_photos_validates_child_duplicates_and_busy_job(self):
        asset = self.workflow.store.assets(self.job)[0]
        for payload in ({'child_id': 'other-batch-child', 'items': []}, {'child_id': CHILD, 'items': []},
                        {'child_id': CHILD, 'items': [{'id': asset['id'], 'revision': revision(asset)}] * 2},
                        {'child_id': CHILD, 'items': [{'id': [], 'revision': ''}]}, []):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                add_to_child(self.workflow, self.job, payload)
        self.workflow.store.update(self.job, status='running')
        with self.assertRaisesRegex(ValueError, 'processing'):
            self.add_photos()
        self.assertEqual(self.workflow.store.asset(self.job, asset['id'])['assigned'], [])

    def test_stale_bulk_approval_is_atomic_and_ignores_no_other_images(self):
        first, second = self.workflow.store.assets(self.job)
        for asset in (first, second):
            asset['assigned'] = [CHILD]
            self.workflow.store.put_asset(self.job, asset)
        items = [{'id': a['id'], 'revision': revision(a)} for a in (first, second)]
        second['assigned'] = [OTHER]
        self.workflow.store.put_asset(self.job, second)
        with self.assertRaisesRegex(ValueError, 'changed'):
            approve_scope(self.workflow, self.job, {'class_id': CLASS, 'items': items})
        self.assertTrue(all(a['review'] == 'pending' for a in self.workflow.store.assets(self.job)))

    def test_shared_photo_between_classrooms_requires_both_classroom_checks(self):
        asset = self.shared()
        job = self.workflow.store.get(self.job)
        job['document']['classes'].append({**job['document']['classes'][0], 'id': 'second-class'})
        job['document']['children'][1]['class_id'] = 'second-class'
        self.workflow.store.replace_snapshot(self.job, job['document'], job['config'])
        self.approve(class_id=CLASS)
        first = self.workflow.store.asset(self.job, asset['id'])
        self.assertEqual(first['review'], 'pending')
        self.assertEqual(first['approved_child_ids'], [CHILD])
        self.approve(class_id='second-class')
        self.assertEqual(self.workflow.store.asset(self.job, asset['id'])['review'], 'approved')

    def test_wrong_assignment_moves_back_to_unsorted_and_stays_removed_on_rerun(self):
        asset = self.shared()
        remove_child(self.workflow, self.job, asset['id'], {'child_id': CHILD, 'revision': revision(asset)})
        asset = self.workflow.store.asset(self.job, asset['id'])
        remove_child(self.workflow, self.job, asset['id'], {'child_id': OTHER, 'revision': revision(asset)})
        self.workflow.check_references(self.job)
        self.workflow.match(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, asset['id'])['assigned'], [])

    def test_class_approval_excludes_unassigned_and_rejected_images_and_layouts_stay_out_of_albums(self):
        assets = self.workflow.store.assets(self.job)
        for asset in assets:
            asset['assigned'] = [CHILD]
            self.workflow.store.put_asset(self.job, asset)
        self.approve(class_id=CLASS)
        self.workflow.configure(self.job, {'recipes': {'A': [{'product': 'calendar', 'role': 'calendar', 'copies': 1}]}})
        self.workflow.export(self.job)
        batch = Path(self.workflow.store.get(self.job)['config']['last_export']['folder'])
        entries = json.loads((batch / 'album-return.json').read_text())['entries']
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]['path'].startswith('Albums/'))
        self.assertEqual(len(list((batch / 'GroupedLayouts').rglob('*.jpg'))), 1)

    def test_one_zip_is_split_into_separate_school_batches(self):
        document = snapshot()
        extra_class = {**document['classes'][0], 'id': 'other-class', 'school_id': '2', 'school': 'Other school'}
        document['classes'].append(extra_class)
        document['children'][1]['class_id'] = 'other-class'
        document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
        first = self.workflow.import_bundle(bundle(document), school_id='1')
        second = self.workflow.import_bundle(bundle(document), school_id='2')
        self.assertEqual(self.workflow.store.get(first)['document']['children'][0]['id'], CHILD)
        self.assertEqual([c['id'] for c in self.workflow.store.get(second)['document']['children']], [OTHER])
        self.assertEqual(len(self.workflow.store.get(second)['document']['references']), 1)

    def refreshed(self, change):
        document = snapshot()
        change(document)
        document['exported_at'] = '2026-12-01T10:00:00Z'
        document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
        return document

    def preview_sync(self, document):
        return resync_bundle(self.workflow, self.job, bundle(document))

    def apply_sync(self, document, preview=None):
        preview = preview or self.preview_sync(document)
        return resync_bundle(self.workflow, self.job, bundle(document), apply=True, expected=preview['preview_revision'])

    def test_resync_orders_and_names_keeps_reviews_folder_and_local_portraits(self):
        asset = self.shared()
        self.approve(class_id=CLASS)
        self.workflow.replace_reference(self.job, CHILD, content=portrait('blue'))
        self.workflow.store.update(self.job, status='ready')
        before = self.workflow.store.get(self.job)
        before['config']['matching_stale'] = False
        before['config']['source_label'] = 'A chosen school folder'
        before['config']['last_export'] = {'folder': 'previous-immutable-export'}
        self.workflow.store.update(self.job, config=before['config'])
        before = self.workflow.store.get(self.job)
        original_asset = self.workflow.store.asset(self.job, asset['id'])
        document = self.refreshed(lambda d: d['children'][0].update(name='Corrected name', orders=[{'code': 'B', 'quantity': 3}]))
        preview = self.preview_sync(document)
        self.assertTrue(preview['changed'])
        self.assertFalse(preview['requires_matching'])
        self.assertEqual(self.workflow.store.get(self.job), before)
        self.apply_sync(document, preview)
        after = self.workflow.store.get(self.job)
        self.assertEqual(after['document']['children'][0]['name'], 'Corrected name')
        self.assertEqual(after['document']['children'][0]['orders'], [{'code': 'B', 'quantity': 3}])
        self.assertEqual(self.workflow.store.asset(self.job, asset['id']), original_asset)
        for key in ('dataset', 'source_label', 'recipes', 'reference_replacements'):
            self.assertEqual(after['config'][key], before['config'][key])
        self.assertIsNone(after['config']['last_export'])
        backup = self.workflow.store.root / 'imports' / after['config']['import_folder'] / after['config']['last_resync']['backup']
        self.assertEqual(json.loads(backup.read_bytes())['job'], before)
        self.assertFalse(self.preview_sync(document)['changed'])

    def test_resync_changed_portrait_is_stored_and_requires_matching(self):
        document = self.refreshed(lambda d: d['references'][0].update(sha256=sha256(portrait('red'))))
        preview = self.preview_sync(document)
        self.assertEqual(preview['portrait_changes'], 1)
        self.assertTrue(preview['requires_matching'])
        self.apply_sync(document, preview)
        job = self.workflow.store.get(self.job)
        reference = next(r for r in job['document']['references'] if r['child_id'] == CHILD)
        self.assertEqual(self.workflow.reference_path(job, reference).read_bytes(), portrait('red'))
        self.assertTrue(job['config']['matching_stale'])
        self.assertEqual(self.workflow.reference_summary(job)['children'][0]['status'], 'unchecked')

    def test_resync_roster_removal_prunes_assignments_and_keeps_shared_approval(self):
        asset = self.shared()
        self.approve(class_id=CLASS)
        def change(document):
            document['children'] = [c for c in document['children'] if c['id'] != OTHER]
            document['references'] = [r for r in document['references'] if r['child_id'] != OTHER]
            document['children'].append({'id': 'new-child', 'name': 'New child', 'class_id': CLASS, 'orders': [], 'profile_id': None})
        document = self.refreshed(change)
        preview = self.preview_sync(document)
        self.assertEqual((preview['children_added'], preview['children_removed']), (1, 1))
        self.apply_sync(document, preview)
        after = self.workflow.store.asset(self.job, asset['id'])
        self.assertEqual(after['assigned'], [CHILD])
        self.assertEqual(after['approved_child_ids'], [CHILD])
        self.assertEqual(after['review'], 'approved')
        self.assertTrue(self.workflow.store.get(self.job)['config']['matching_stale'])

    def test_resync_partial_export_preserves_absent_classes_and_ignores_new_classes(self):
        job = self.workflow.store.get(self.job)
        job['document']['classes'].append({**job['document']['classes'][0], 'id': 'absent-class', 'name': 'Keep this class'})
        job['document']['children'].append({'id': 'absent-child', 'name': 'Keep child', 'class_id': 'absent-class', 'orders': []})
        self.workflow.store.replace_snapshot(self.job, job['document'], job['config'])
        def change(document):
            document['children'][0]['name'] = 'Updated name'
            document['classes'].append({**document['classes'][0], 'id': 'unrelated-class'})
        document = self.refreshed(change)
        self.assertEqual(self.preview_sync(document)['ignored_classrooms'], 1)
        self.apply_sync(document)
        after = self.workflow.store.get(self.job)['document']
        self.assertEqual({c['id'] for c in after['classes']}, {CLASS, 'absent-class'})
        self.assertEqual(next(c for c in after['children'] if c['id'] == 'absent-child')['name'], 'Keep child')

    def test_resync_stale_preview_and_older_export_are_rejected_without_changes(self):
        document = self.refreshed(lambda d: d['children'][0].update(name='Updated name'))
        preview = self.preview_sync(document)
        other_document = self.refreshed(lambda d: d['children'][0].update(name='Different unpreviewed update'))
        with self.assertRaisesRegex(ValueError, 'Preview'):
            self.apply_sync(other_document, preview)
        self.shared()
        with self.assertRaisesRegex(ValueError, 'Preview'):
            self.apply_sync(document, preview)
        self.apply_sync(document)
        before = self.workflow.store.get(self.job)
        with self.assertRaisesRegex(ValueError, 'older'):
            self.preview_sync(snapshot())
        self.assertEqual(self.workflow.store.get(self.job), before)

    def test_resync_wrong_school_running_job_and_failed_commit_are_safe(self):
        document = self.refreshed(lambda d: d['classes'][0].update(school_id='2'))
        with self.assertRaisesRegex(ValueError, 'school or session'):
            self.preview_sync(document)
        document = self.refreshed(lambda d: d['children'][0].update(name='Updated name'))
        self.workflow.store.update(self.job, status='queued')
        with self.assertRaisesRegex(ValueError, 'pause'):
            self.preview_sync(document)
        self.workflow.store.update(self.job, status='ready')
        before = self.workflow.store.get(self.job)
        with patch.object(self.workflow.store, 'commit_resync', side_effect=ValueError('Commit failed')):
            with self.assertRaisesRegex(ValueError, 'Commit failed'):
                self.apply_sync(document)
        self.assertEqual(self.workflow.store.get(self.job), before)
        folder = self.workflow.store.root / 'imports' / before['config']['import_folder'] / 'resync'
        self.assertEqual(list(folder.iterdir()), [])

    def test_http_resync_preview_and_apply_require_the_reviewed_revision(self):
        from .server import ThreadingHTTPServer, handler_for
        import threading
        import urllib.request
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.workflow))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        document = self.refreshed(lambda d: d['children'][0].update(orders=[{'code': 'B', 'quantity': 4}]))
        try:
            with urllib.request.urlopen(base + '/api/state') as response:
                token = json.load(response)['token']
            def post(action):
                with urllib.request.urlopen(urllib.request.Request(base + f'/api/jobs/{self.job}/' + action,
                        data=bundle(document).getvalue(), headers={'X-Workflow-Token': token})) as response:
                    return json.load(response)
            preview = post('resync-preview')
            self.assertTrue(preview['changed'])
            self.assertEqual(self.workflow.store.get(self.job)['document']['children'][0]['orders'][0]['code'], 'A')
            post('resync?expected=' + preview['preview_revision'])
            self.assertEqual(self.workflow.store.get(self.job)['document']['children'][0]['orders'], [{'code': 'B', 'quantity': 4}])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)

    def test_multiple_schools_queue_sequentially_and_reset_refuses_active_processing(self):
        other = self.workflow.import_bundle(bundle())
        self.workflow.store.enqueue_many([self.job, other], 'process')
        self.assertTrue(all(j['status'] == 'queued' for j in self.workflow.store.list()))
        with self.assertRaisesRegex(ValueError, 'processing'):
            reset(self.workflow.store.root, self.root / 'backup.tar.gz')
        self.assertTrue(self.workflow.store.database.exists())

    def test_full_reset_archives_verified_data_and_keeps_source_jpegs(self):
        original = (self.source / 'Photos' / 'ordinary.jpg').read_bytes()
        backup = self.root / 'backups' / 'workspace.tar.gz'
        report = reset(self.workflow.store.root, backup)
        self.assertEqual(report['cleared']['jobs'], 1)
        self.assertEqual(Store(self.workflow.store.root).list(), [])
        with tarfile.open(backup) as archive:
            self.assertIn('workspace.sqlite3', archive.getnames())
            self.assertTrue(any(name.endswith('ref1.image') for name in archive.getnames()))
        self.assertEqual((self.source / 'Photos' / 'ordinary.jpg').read_bytes(), original)

    def test_folder_mount_has_only_explicit_read_only_sources(self):
        app = self.root / 'app'
        app.mkdir()
        host = FolderHost(app)
        with patch.object(host, 'state', return_value={'jobs': []}), patch('photo_workflow.host_bridge.subprocess.run') as run:
            result = host.mount(self.source)
            self.assertTrue(run.called)
        override = json.loads((app / '.host' / 'mounts.json').read_text())
        mounts = override['services']['photo-desk']['volumes']
        self.assertEqual(mounts, [{'type': 'bind', 'source': str(self.source.resolve()), 'target': '/input/' + result['dataset'], 'read_only': True}])
        with patch.object(host, 'state', return_value={'jobs': [{'status': 'running'}]}):
            extra = self.root / 'another-school'
            extra.mkdir()
            with self.assertRaisesRegex(ValueError, 'processing'):
                host.mount(extra)

    def test_explorer_quotes_and_file_urls_resolve_to_folder(self):
        self.assertEqual(folder_path(f' "{self.source}" '), self.source.resolve())
        self.assertEqual(folder_path(self.source.as_uri()), self.source.resolve())
        with self.assertRaisesRegex(ValueError, 'website'):
            folder_path('https://example.test/photos')
        with self.assertRaisesRegex(ValueError, 'first'):
            folder_path('')

    def test_folder_browsing_does_not_mount_or_wait_for_mount_lock(self):
        host = FolderHost(self.root / 'app')
        host.lock.acquire()
        try:
            with patch('photo_workflow.host_bridge.subprocess.run') as run:
                result = host.browse(str(self.source))
                self.assertEqual({row['name'] for row in result['folders']}, {'Photos', 'Calendars'})
                self.assertEqual(result['path'], str(self.source.resolve()))
                self.assertEqual(result['parent'], str(self.source.parent.resolve()))
                self.assertFalse(run.called)
        finally:
            host.lock.release()

    def test_http_folder_browsing_and_busy_mount_fail_fast(self):
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        import urllib.error
        host = FolderHost(self.root / 'app')
        with patch.object(host, 'state', return_value={'token': 'test-token', 'jobs': []}):
            server = ThreadingHTTPServer(('127.0.0.1', 0), folder_handler(host))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            def request(action, origin='http://127.0.0.1:8787'):
                return urllib.request.urlopen(urllib.request.Request(base + action, data=json.dumps({'path': str(self.source)}).encode(),
                    headers={'Origin': origin, 'X-Workflow-Token': 'test-token', 'Content-Type': 'application/json'}), timeout=3)
            try:
                host.lock.acquire()
                with request('/browse-folders') as response:
                    self.assertEqual(json.load(response)['path'], str(self.source.resolve()))
                with self.assertRaises(urllib.error.HTTPError) as error:
                    request('/choose-folder')
                self.assertEqual(error.exception.code, 400)
                self.assertIn(b'currently being attached', error.exception.read())
                with self.assertRaises(urllib.error.HTTPError) as error:
                    request('/browse-folders', 'https://other.example')
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
            finally:
                host.lock.release()
                server.shutdown(); server.server_close(); thread.join(timeout=3)


if __name__ == '__main__':
    unittest.main()
