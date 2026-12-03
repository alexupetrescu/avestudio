"""Synthetic sibling identity, calendar and merge regression checks."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from PIL import Image

from .tests import snapshot, bundle, portrait, jpeg, CHILD, OTHER
from .bundles import canonical, sha256, MODEL, LEGACY_MODEL
from .service import Workflow
from .print_choices import choices, apply_choices
from .resync import resync_bundle
from .siblings import present


def face(index, box):
    vector = [0.0] * 128
    vector[index] = 1.0
    return {'box': box, 'embedding': vector, 'usable': True,
            'quality': {'sharpness': 150, 'width_px': 200, 'height_px': 240}}


class Engine:
    device = 'cpu'
    def faces(self, path):
        with Image.open(path) as image:
            red, green, blue = image.getpixel((0, 0))
        if green > red and green > blue:
            return [face(0, [.2, .2, .4, .4]), face(1, [.6, .2, .8, .4])]
        return [face(0 if blue > red else 1, [.3, .2, .6, .5])]


class SiblingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.workflow = Workflow(self.root / 'data', self.source, self.root / 'output')

    def tearDown(self):
        self.temp.cleanup()

    def family(self):
        document = snapshot()
        document['children'] = [{**document['children'][0], 'name': 'Sibling One & Two', 'with_sibling': True,
                                 'orders': [{'code': 'A', 'quantity': 1}]}]
        document['references'] = [{'id': 'group', 'child_id': CHILD, 'image': 'references/group.image',
                                   'sha256': sha256(portrait('green')), 'embedding': None}]
        document['revision'] = sha256(canonical({key: value for key, value in document.items() if key != 'revision'}))
        job = self.workflow.import_bundle(bundle(document, {'references/group.image': portrait('green')}))
        self.workflow.engine, self.workflow.engine_setting = Engine(), 'auto'
        return job

    def test_group_reference_enrolls_both_and_solo_photos_share_one_album(self):
        job = self.family()
        self.workflow.check_references(job)
        self.assertTrue(self.workflow.reference_summary(self.workflow.store.get(job))['can_match'])
        for name, color in [('DSC00001.jpg', 'blue'), ('DSC00002.jpg', 'red'), ('DSC00003.jpg', 'green')]:
            jpeg(self.source / 'Photos' / name, color)
        self.workflow.scan(job)
        self.workflow.match(job)
        for asset in self.workflow.store.assets(job):
            self.assertEqual(asset['assigned'], [CHILD])
            self.assertEqual(present(asset, CHILD), asset['name'] == 'DSC00003.jpg')
            self.workflow.review(job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        self.workflow.configure(job, {'recipes': {'A': []}})
        self.workflow.export(job)
        directory = Path(self.workflow.store.get(job)['config']['last_export']['folder'])
        self.assertEqual(len(list((directory / 'Albums').rglob('*.jpg'))), 3)
        returned = json.loads((directory / 'album-return.json').read_text())
        self.assertEqual({tuple(row['child_ids']) for row in returned['entries']}, {(CHILD,)})

    def named_family(self):
        document = snapshot()
        document['children'] = [{**document['children'][0], 'name': 'Family One & Two', 'first_name': 'One',
                                 'sibling_first_name': 'Two', 'with_sibling': True, 'orders': [{'code': 'A', 'quantity': 1}]}]
        images = {'references/one.image': portrait('blue'), 'references/two.image': portrait('red')}
        document['references'] = [{'id': name, 'child_id': CHILD, 'image': path, 'sha256': sha256(images[path]),
                                   'person_key': key, 'person_name': label, 'embedding': None}
                                  for name, path, key, label in [('one', 'references/one.image', CHILD, 'One'),
                                                               ('two', 'references/two.image', CHILD + ':sibling', 'Two')]]
        document['revision'] = sha256(canonical({key: value for key, value in document.items() if key != 'revision'}))
        identifier = self.workflow.import_bundle(bundle(document, images))
        self.workflow.engine, self.workflow.engine_setting = Engine(), 'auto'
        return identifier

    def test_separately_named_portraits_enroll_both_and_match_one_family(self):
        identifier = self.named_family()
        self.workflow.check_references(identifier)
        self.assertTrue(self.workflow.reference_summary(self.workflow.store.get(identifier))['can_match'])
        for name, color in [('one.jpg', 'blue'), ('two.jpg', 'red'), ('both.jpg', 'green')]:
            jpeg(self.source / 'Photos' / name, color)
        self.workflow.scan(identifier)
        self.workflow.match(identifier)
        for asset in self.workflow.store.assets(identifier):
            self.assertEqual(asset['assigned'], [CHILD])
            self.assertEqual(present(asset, CHILD), asset['name'] == 'both.jpg')

    def test_named_individual_slot_does_not_accept_a_group_reference(self):
        identifier = self.family()
        job = self.workflow.store.get(identifier)
        job['document']['children'][0].update(first_name='One', sibling_first_name='Two')
        self.workflow.store.commit_resync(identifier, job['document'], job['config'], [])
        self.workflow.check_references(identifier)
        summary = self.workflow.reference_summary(self.workflow.store.get(identifier))
        self.assertFalse(summary['can_match'])
        self.assertEqual(summary['children'][0]['status'], 'problem')

    def test_unrelated_second_person_does_not_verify_sibling_calendar(self):
        asset = {'faces': [{'accepted': True, 'child_id': CHILD, 'person_id': 'sibling-one'},
                           {'accepted': True, 'child_id': OTHER, 'person_id': 'other-person'}]}
        self.assertFalse(present(asset, CHILD))
        asset['faces'][1].update(child_id=CHILD, person_id='sibling-one')
        self.assertFalse(present(asset, CHILD))

    def test_calendar_requires_both_or_explicit_manual_confirmation(self):
        job = self.family()
        target = self.source / 'Calendars' / 'Calendar.jpg'
        target.parent.mkdir()
        Image.new('RGB', (2400, 3600), 'blue').save(target, 'JPEG', dpi=(300, 300))
        self.workflow.scan(job)
        asset = self.workflow.store.assets(job)[0]
        self.workflow.review(job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        raw = self.workflow.store.get(job)
        preview = choices(raw, self.workflow.store.assets(job))
        calendar = next(row for row in preview['rows'] if row['product']['role'] == 'calendar')
        self.assertIsNone(calendar['suggested_id'])
        self.assertFalse(any(row['product'] == 'calendar_20x30' for row in self.workflow.print_plan(raw, self.workflow.store.assets(job))[0]))
        apply_choices(self.workflow, job, {'revision': preview['revision'], 'mode': 'manual',
                      'items': [{'key': calendar['key'], 'asset_id': asset['id']}]})
        plan = self.workflow.print_plan(self.workflow.store.get(job), self.workflow.store.assets(job))[0]
        self.assertEqual(next(row['copies'] for row in plan if row['product'] == 'calendar_20x30'), 1)
        asset = self.workflow.store.asset(job, asset['id'])
        asset['faces'] = [{'accepted': True, 'child_id': CHILD, 'person_id': key, 'box': box}
                          for key, box in [('one', [.2,.2,.4,.4]), ('two', [.6,.2,.8,.4])]]
        self.workflow.store.put_asset(job, asset)
        config = deepcopy(self.workflow.store.get(job)['config'])
        config['print_selections'], config['sibling_calendar_confirmations'] = {}, {}
        self.workflow.store.update(job, config=config)
        preview = choices(self.workflow.store.get(job), self.workflow.store.assets(job))
        calendar = next(row for row in preview['rows'] if row['product']['role'] == 'calendar')
        self.assertEqual(calendar['suggested_id'], asset['id'])

    def test_family_merge_preserves_both_children_approved_photos(self):
        document = snapshot()
        document['model'] = LEGACY_MODEL
        for reference in document['references']:
            reference['embedding'] += [0.] * 384
        document['revision'] = sha256(canonical({key: value for key, value in document.items() if key != 'revision'}))
        job = self.workflow.import_bundle(bundle(document))
        for index, child in enumerate((CHILD, OTHER)):
            jpeg(self.source / 'Photos' / f'DSC0000{index}.jpg')
        self.workflow.scan(job)
        for asset, child in zip(self.workflow.store.assets(job), (CHILD, OTHER)):
            self.workflow.review(job, asset['id'], {'child_ids': [child], 'decision': 'approved'})
        incoming = deepcopy(document)
        incoming['model'] = MODEL
        incoming['exported_at'] = '2026-12-03T13:00:00Z'
        incoming['children'] = [{**incoming['children'][0], 'name': 'Both siblings', 'with_sibling': True,
                                 'merged_child_ids': [OTHER], 'orders': [{'code': 'A', 'quantity': 1}]}]
        for ref, person in zip(incoming['references'], (CHILD, OTHER)):
            ref.update(child_id=CHILD, person_key=person)
            ref['embedding'] = ref['embedding'][:128]
        incoming['revision'] = sha256(canonical({key: value for key, value in incoming.items() if key != 'revision'}))
        preview = resync_bundle(self.workflow, job, bundle(incoming))
        self.assertEqual(preview['children_merged'], 1)
        resync_bundle(self.workflow, job, bundle(incoming), apply=True, expected=preview['preview_revision'])
        self.assertEqual(len(self.workflow.store.get(job)['document']['children']), 1)
        self.assertEqual(self.workflow.store.get(job)['document']['model'], MODEL)
        for asset in self.workflow.store.assets(job):
            self.assertEqual(asset['assigned'], [CHILD])
            self.assertEqual(asset['approved_child_ids'], [CHILD])
            self.assertEqual(asset['review'], 'approved')
        self.assertTrue(self.workflow.store.get(job)['config']['matching_stale'])
