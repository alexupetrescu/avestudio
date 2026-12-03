"""Synthetic checks for orders, identity approvals and byte-identical print sources."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from .tests import bundle, snapshot, CHILD, OTHER
from .bundles import canonical, sha256
from .classroom_review import approve_scope
from .resync import resync_bundle
from .service import Workflow, checksum


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.workflow = Workflow(self.root / 'data', self.source, self.root / 'output')
        document = snapshot()
        document['children'][0]['orders'].append({'code': 'D', 'quantity': 1})
        document['revision'] = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
        self.job = self.workflow.import_bundle(bundle(document))
        for path in ('Photos/photo.jpg', 'Calendars/calendar.jpg', 'Card_1/card1.jpg', 'Card_3/card3.jpg'):
            target = self.source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (2400, 3600), 'blue').save(target, 'JPEG', dpi=(300, 300))
        self.workflow.scan(self.job)
        for asset in self.workflow.store.assets(self.job):
            asset['assigned'] = [CHILD]
            self.workflow.store.put_asset(self.job, asset)

    def tearDown(self):
        self.temp.cleanup()

    def asset(self, role):
        return next(a for a in self.workflow.store.assets(self.job) if a['role'] == role)

    def approve(self, child=CHILD):
        job = self.workflow.job(self.job)
        items = [{'id': a['id'], 'revision': a['review_revision']} for a in job['assets']
                 if child in a['delivery_child_ids'] and not a.get('error')]
        approve_scope(self.workflow, self.job, {'child_id': child, 'items': items})

    def test_not_ordered_cards_keep_identity_and_need_no_approval_or_delivery(self):
        before = {role: self.asset(role) for role in ('card_1', 'card_3')}
        job = self.workflow.job(self.job)
        summary = job['child_requirements'][CHILD]
        self.assertEqual(set(summary['not_ordered']), {a['id'] for a in before.values()})
        rows = {r['role']: r for r in summary['roles']}
        self.assertFalse(rows['retro']['missing'])
        self.assertFalse(rows['magnet']['missing'])
        for asset in job['assets']:
            if asset['role'] in before:
                self.assertEqual(asset['delivery_child_ids'], [])
                self.assertFalse(asset['delivery_pending'])
        self.approve()
        for role, asset in before.items():
            self.assertEqual(self.asset(role), asset)
        self.workflow.export(self.job)
        result = self.workflow.store.get(self.job)['config']['last_export']
        report = json.loads((Path(result['folder']) / 'output-manifest.json').read_text())
        self.assertTrue(result['print_complete'])
        self.assertEqual(report['unreviewed'], 0)
        self.assertEqual({r['role'] for r in report['files']}, {'photo', 'calendar'})
        self.assertEqual(sum(r['kind'] == 'album' for r in report['files']), 1)
        for product, count in (('retro_10x12', 2), ('magnet_7x7', 1)):
            copies = list((Path(result['folder']) / 'Print' / product).rglob('*.jpg'))
            self.assertEqual(len(copies), count)
            self.assertTrue(all(checksum(path) == self.asset('photo')['sha256'] for path in copies))

    def test_flat_lab_export_keeps_all_copies_for_same_name_children_and_shared_products(self):
        job = self.workflow.store.get(self.job)
        for child, name in zip(job['document']['children'], ('Popescu Andrei', 'popescu andrei')):
            child['name'] = name
            child['orders'] = [{'code': code, 'quantity': 1} for code in ('A', 'B', 'D')]
        self.workflow.store.replace_snapshot(self.job, job['document'], job['config'])
        for asset in self.workflow.store.assets(self.job):
            self.workflow.review(self.job, asset['id'], {'child_ids': [CHILD, OTHER], 'decision': 'approved'})
        self.workflow.export(self.job)
        result = self.workflow.store.get(self.job)['config']['last_export']
        directory = Path(result['folder'])
        self.assertTrue(result['print_complete'])
        self.assertEqual(result['print_layout'], 'product-folders-v1')
        expected = {'calendar_20x30': 4, 'card_1_15x21': 2, 'card_3_21x15': 2,
                    'photo_20x30': 2, 'photo_15x20': 8, 'retro_10x12': 6, 'magnet_7x7': 2}
        counts = {folder.name: len(list(folder.glob('*.jpg'))) for folder in (directory / 'Print').iterdir()}
        self.assertEqual(counts, expected)
        files = list((directory / 'Print').rglob('*.jpg'))
        self.assertTrue(all(len(path.relative_to(directory).parts) == 3 for path in files))
        self.assertEqual(len({path.relative_to(directory).as_posix().casefold() for path in files}), 26)
        self.assertTrue(all(path.name.casefold().startswith('popescu andrei__test class__') for path in files))
        self.assertTrue(all('__copy-' in path.name for path in files))
        report = json.loads((directory / 'output-manifest.json').read_text())
        sources = {asset['id']: asset for asset in self.workflow.store.assets(self.job)}
        prints = [row for row in report['files'] if row['kind'] == 'print']
        self.assertEqual(len(prints), 26)
        for row in prints:
            self.assertIn(row['child_id'], (CHILD, OTHER))
            self.assertIn(row['product'], {'calendar_20x30', 'card_15x21', 'card_21x15', 'photo_20x30',
                                           'photo_15x20', 'retro_10x12', 'magnet'})
            self.assertGreaterEqual(row['copy_number'], 1)
            self.assertEqual(checksum(directory / row['path']), sources[row['asset_id']]['sha256'])
        returned = json.loads((directory / 'album-return.json').read_text())
        self.assertEqual(len(returned['entries']), 1)
        self.assertEqual(set(returned['entries'][0]['child_ids']), {CHILD, OTHER})
        self.workflow.export(self.job)
        second = Path(self.workflow.store.get(self.job)['config']['last_export']['folder'])
        self.assertNotEqual(directory, second)
        self.assertEqual(len(list((directory / 'Print').rglob('*.jpg'))), 26)
        self.assertEqual(len(list((second / 'Print').rglob('*.jpg'))), 26)

    def test_shared_design_is_delivered_only_to_the_child_who_ordered_it(self):
        job = self.workflow.store.get(self.job)
        job['document']['children'][1]['orders'] = [{'code': 'B', 'quantity': 1}]
        self.workflow.store.replace_snapshot(self.job, job['document'], job['config'])
        card = self.asset('card_1')
        card['assigned'] = [CHILD, OTHER]
        self.workflow.store.put_asset(self.job, card)
        self.approve(OTHER)
        card = self.asset('card_1')
        self.assertEqual(card['review'], 'pending')
        self.assertEqual(card['approved_child_ids'], [OTHER])
        self.workflow.export(self.job)
        result = self.workflow.store.get(self.job)['config']['last_export']
        report = json.loads((Path(result['folder']) / 'output-manifest.json').read_text())
        self.assertTrue(report['files'])
        self.assertTrue(all(row['child_id'] == OTHER for row in report['files']))
        self.assertTrue(all(row['role'] == 'card_1' for row in report['files']))

    def test_resync_newly_ordered_designs_return_to_review_without_losing_matches(self):
        for asset in self.workflow.store.assets(self.job):
            self.workflow.review(self.job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        before_photo, before_calendar = self.asset('photo'), self.asset('calendar')
        incoming = deepcopy(self.workflow.store.get(self.job)['document'])
        incoming['children'][0]['orders'] = [{'code': 'B', 'quantity': 1}]
        incoming['exported_at'] = '2026-12-02T10:00:00Z'
        incoming['revision'] = sha256(canonical({k: v for k, v in incoming.items() if k != 'revision'}))
        preview = resync_bundle(self.workflow, self.job, bundle(incoming))
        self.assertFalse(preview['requires_matching'])
        resync_bundle(self.workflow, self.job, bundle(incoming), apply=True, expected=preview['preview_revision'])
        self.assertEqual(self.asset('photo'), before_photo)
        self.assertEqual(self.asset('calendar'), before_calendar)
        for role in ('card_1', 'card_3'):
            card = self.asset(role)
            self.assertEqual(card['assigned'], [CHILD])
            self.assertEqual(card['review'], 'pending')
            self.assertEqual(card['approved_child_ids'], [])
            self.assertTrue(card['manual'])
        self.assertEqual(self.workflow.job(self.job)['child_requirements'][CHILD]['not_ordered'], [])

    def test_recipe_change_reopens_new_print_sources_and_rejects_stale_approval(self):
        self.approve()
        old = self.workflow.job(self.job)
        old_items = [{'id': a['id'], 'revision': a['review_revision']} for a in old['assets'] if CHILD in a['delivery_child_ids']]
        recipes = deepcopy(old['config']['recipes'])
        recipes['A'].append({'product': 'extra_card', 'role': 'card_1', 'copies': 1})
        self.workflow.configure(self.job, {'recipes': recipes})
        with self.assertRaisesRegex(ValueError, 'changed'):
            approve_scope(self.workflow, self.job, {'child_id': CHILD, 'items': old_items})
        self.assertEqual(self.asset('card_1')['assigned'], [CHILD])
        self.assertEqual(self.asset('card_1')['review'], 'pending')

    def test_retro_and_magnet_require_an_explicit_photo_when_several_are_available(self):
        target = self.source / 'Photos/second.jpg'
        Image.new('RGB', (2400, 3600), 'red').save(target, 'JPEG', dpi=(300, 300))
        self.workflow.scan(self.job)
        for asset in self.workflow.store.assets(self.job):
            if asset['role'] == 'photo':
                self.workflow.review(self.job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        job = self.workflow.store.get(self.job)
        plan, issues = self.workflow.print_plan(job, self.workflow.store.assets(self.job))
        self.assertFalse(any(row['product'] in ('retro_10x12', 'magnet') for row in plan))
        self.assertTrue(all(any(row.get('product') == product for row in issues) for product in ('retro_10x12', 'magnet')))
        photo = self.asset('photo')
        selections = {CHILD + ':' + product: photo['id'] for product in ('retro_10x12', 'magnet')}
        self.workflow.configure(self.job, {'print_selections': selections})
        plan, issues = self.workflow.print_plan(self.workflow.store.get(self.job), self.workflow.store.assets(self.job))
        self.assertEqual({row['product'] for row in plan if row['asset_id'] == photo['id']}, {'retro_10x12', 'magnet'})
        selections[CHILD + ':magnet'] = self.asset('card_1')['id']
        self.workflow.configure(self.job, {'print_selections': selections})
        plan, issues = self.workflow.print_plan(self.workflow.store.get(self.job), self.workflow.store.assets(self.job))
        self.assertFalse(any(row['product'] == 'magnet' for row in plan))

    def test_magnet_checks_seven_centimetres_at_300ppi_without_cropping(self):
        photo = self.asset('photo')
        Image.new('RGB', (600, 900), 'red').save(self.source / photo['path'], 'JPEG')
        self.workflow.scan(self.job)
        photo = self.asset('photo')
        self.workflow.review(self.job, photo['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        plan, issues = self.workflow.print_plan(self.workflow.store.get(self.job), self.workflow.store.assets(self.job))
        self.assertFalse(any(row['product'] == 'magnet' for row in plan))
        self.assertTrue(any(row.get('product') == 'magnet' and '827 × 827' in row['message'] for row in issues))
