"""Synthetic design matching checks; never read the user's photos or models."""
from copy import deepcopy
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from .tests import bundle, jpeg, FakeEngine, CHILD, OTHER
from .service import Workflow
from .recognition import FACE_CACHE_TAG, suggestions
from .layout_matching import confirmed_design_references, confirmed_source_for_design

POSE = [math.sqrt(.5), math.sqrt(.5)] + [0.0] * 126


def face(vector=POSE, usable=True):
    return {'box': [.1, .1, .8, .8], 'embedding': list(vector), 'usable': usable}


class LayoutMatchingTests(unittest.TestCase):
    def setUp(self):
        engine_patch = patch('photo_workflow.recognition.FaceEngine', FakeEngine)
        engine_patch.start()
        self.addCleanup(engine_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.workflow = Workflow(self.root / 'data', self.source, self.root / 'output')
        self.job = self.workflow.import_bundle(bundle())
        jpeg(self.source / 'Photos/ordinary.jpg')
        jpeg(self.source / 'Calendars/design.jpg', 'red')
        self.workflow.scan(self.job)
        self.workflow.check_references(self.job)
        self.photo = next(a for a in self.workflow.store.assets(self.job) if a['role'] == 'photo')
        self.design = next(a for a in self.workflow.store.assets(self.job) if a['role'] == 'calendar')

    def tearDown(self):
        self.temp.cleanup()

    def cache_faces(self, asset, faces):
        self.workflow.store.cache_set(f"faces:{FACE_CACHE_TAG}:{asset['sha256']}", faces)

    def seed_example(self, approved=True, faces=None):
        if approved:
            self.workflow.review(self.job, self.photo['id'], {'child_ids': [OTHER], 'decision': 'approved'})
        self.cache_faces(self.photo, faces if faces is not None else [face()])
        self.cache_faces(self.design, [face()])

    def test_confirmed_pose_recovers_design_without_changing_thresholds_or_approvals(self):
        references = {CHILD: [[1.0] + [0.0] * 127], OTHER: [[0.0, 1.0] + [0.0] * 126]}
        self.assertEqual(suggestions([face()], references, .85, .12)[0], [])
        self.seed_example()
        before = self.workflow.store.asset(self.job, self.photo['id'])
        self.workflow.recheck_designs(self.job)
        matched = self.workflow.store.asset(self.job, self.design['id'])
        self.assertEqual(matched['assigned'], [OTHER])
        self.assertEqual(matched['review'], 'pending')
        self.assertEqual(matched['assignment_source']['kind'], 'approved-photo-examples')
        self.assertEqual(self.workflow.store.asset(self.job, self.photo['id']), before)
        config = self.workflow.store.get(self.job)['config']
        self.assertEqual((config['threshold'], config['margin']), (.85, .12))
        self.assertEqual(config['last_design_check']['matched'], 1)

    def test_pending_guesses_multiface_and_unusable_photos_do_not_teach_designs(self):
        self.seed_example(approved=False)
        self.workflow.recheck_designs(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, self.design['id'])['assigned'], [])
        for faces in ([face(), face()], [face(usable=False)]):
            with self.subTest(faces=len(faces)):
                self.seed_example(faces=faces)
                self.workflow.recheck_designs(self.job)
                self.assertEqual(self.workflow.store.asset(self.job, self.design['id'])['assigned'], [])

    def test_changed_source_pixels_are_not_reused_as_confirmed_evidence(self):
        self.seed_example()
        jpeg(self.source / self.photo['path'], 'green')
        self.workflow.recheck_designs(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, self.design['id'])['assigned'], [])

    def test_full_matching_uses_confirmed_examples_for_designs_only(self):
        self.seed_example()
        jpeg(self.source / 'Photos/unconfirmed.jpg', 'red')
        self.workflow.scan(self.job)
        extra = next(a for a in self.workflow.store.assets(self.job) if a['name'] == 'unconfirmed.jpg')
        self.cache_faces(extra, [face()])
        self.workflow.match(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, self.design['id'])['assigned'], [OTHER])
        self.assertEqual(self.workflow.store.asset(self.job, extra['id'])['assigned'], [])

    def test_design_recheck_keeps_approved_and_manually_unassigned_designs(self):
        self.seed_example()
        self.workflow.review(self.job, self.design['id'], {'child_ids': [], 'decision': 'pending'})
        manual = self.workflow.store.asset(self.job, self.design['id'])
        self.workflow.recheck_designs(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, self.design['id']), manual)
        self.workflow.review(self.job, self.design['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        approved = self.workflow.store.asset(self.job, self.design['id'])
        self.workflow.recheck_designs(self.job)
        self.assertEqual(self.workflow.store.asset(self.job, self.design['id']), approved)

    def test_conflicting_duplicate_photo_labels_are_excluded_from_examples(self):
        self.seed_example()
        jpeg(self.source / 'Photos/duplicate.jpg')
        self.workflow.scan(self.job)
        duplicate = next(a for a in self.workflow.store.assets(self.job) if a['name'] == 'duplicate.jpg')
        self.workflow.review(self.job, duplicate['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        references = {CHILD: [[1.0] + [0.0] * 127], OTHER: [[0.0, 1.0] + [0.0] * 126]}
        examples = confirmed_design_references(self.workflow, self.workflow.store.get(self.job), references)
        self.assertEqual(examples['photos'], 0)
        self.assertEqual(examples['trusted'], {})

    def test_filename_link_requires_unique_confirmed_source_and_does_not_invent_face_success(self):
        jpeg(self.source / 'Photos/DSC00123.jpg', 'red')
        jpeg(self.source / 'Cards/Card_3/C01__Card_3__DSC00123.jpg', 'green')
        self.workflow.scan(self.job)
        assets = self.workflow.store.assets(self.job)
        source = next(a for a in assets if a['name'] == 'DSC00123.jpg')
        target = next(a for a in assets if a['role'] == 'card_3')
        self.workflow.review(self.job, source['id'], {'child_ids': [OTHER], 'decision': 'approved'})
        self.cache_faces(source, [face()]); self.cache_faces(target, [])
        self.workflow.recheck_designs(self.job)
        result = self.workflow.store.asset(self.job, target['id'])
        self.assertEqual(result['assigned'], [OTHER])
        self.assertEqual(result['suggested'], [])
        self.assertEqual(result['assignment_source']['kind'], 'approved-photo-filename')
        self.assertEqual(result['review'], 'pending')

    def test_ambiguous_source_filenames_are_not_linked(self):
        source = {**self.photo, 'id': 'first', 'name': 'DSC00123.jpg', 'assigned': [CHILD]}
        unknown = {**source, 'id': 'second', 'sha256': 'another-image', 'assigned': []}
        target = {**self.design, 'name': 'C01__Calendar__DSC00123.jpg'}
        examples = {'camera_sources': {'dsc00123': [source, unknown]}, 'trusted': {'first': source}}
        self.assertIsNone(confirmed_source_for_design(target, examples))
        unknown['sha256'] = source['sha256']
        self.assertEqual(confirmed_source_for_design(target, examples)['child_ids'], [CHILD])

    def test_conflicting_face_and_filename_evidence_remains_unassigned(self):
        jpeg(self.source / 'Photos/DSC00123.jpg', 'red')
        jpeg(self.source / 'Calendars/C01__Calendar__DSC00123.jpg', 'green')
        self.workflow.scan(self.job)
        assets = self.workflow.store.assets(self.job)
        source = next(a for a in assets if a['name'] == 'DSC00123.jpg')
        target = next(a for a in assets if a['name'].startswith('C01__'))
        self.workflow.review(self.job, source['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        self.cache_faces(source, [face([1.0] + [0.0] * 127)])
        self.cache_faces(target, [face([0.0, 1.0] + [0.0] * 126)])
        self.workflow.recheck_designs(self.job)
        result = self.workflow.store.asset(self.job, target['id'])
        self.assertEqual(result['assigned'], [])
        self.assertEqual(result['assignment_source']['kind'], 'conflicting-source-evidence')
