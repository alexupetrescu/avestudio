"""Synthetic technical rankings; no real photos or face-recognition models."""
from copy import deepcopy
from PIL import Image
import unittest

from . import test_delivery as fixtures
from .tests import CHILD
from .print_choices import choices, metrics, apply_choices


class PrintChoiceTests(unittest.TestCase):
    setUp = fixtures.DeliveryTests.setUp
    tearDown = fixtures.DeliveryTests.tearDown
    asset = fixtures.DeliveryTests.asset
    approve = fixtures.DeliveryTests.approve

    def preview(self):
        return choices(self.workflow.store.get(self.job), self.workflow.store.assets(self.job))

    def photo(self, name, sharpness, boxes):
        target = self.source / 'Photos' / name
        Image.new('RGB', (2400, 3600), 'green' if name == 'group.jpg' else 'red').save(target, 'JPEG', dpi=(300, 300))
        self.workflow.scan(self.job)
        asset = next(a for a in self.workflow.store.assets(self.job) if a['name'] == name)
        self.workflow.review(self.job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        asset = self.workflow.store.asset(self.job, asset['id'])
        asset['faces'] = [{'box': box, 'quality': {'sharpness': sharpness, 'width_px': 200, 'height_px': 250}} for box in boxes]
        self.workflow.store.put_asset(self.job, asset)
        return asset

    def test_preview_is_read_only_and_distinguishes_pending_files(self):
        before = self.workflow.store.get(self.job), self.workflow.store.assets(self.job)
        preview = self.preview()
        calendar = next(row for row in preview['rows'] if row['product']['role'] == 'calendar')
        self.assertEqual(calendar['status'], 'awaiting_approval')
        self.assertEqual(len(calendar['candidates']), 1)
        self.assertIsNone(calendar['suggested_id'])
        self.assertEqual((self.workflow.store.get(self.job), self.workflow.store.assets(self.job)), before)

    def test_quality_ranking_and_shared_preference_keep_copy_counts(self):
        self.approve()
        sharp = self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        group = self.photo('group.jpg', 80, [[.2, .2, .4, .4], [.6, .2, .8, .4]])
        row = next(r for r in self.preview()['rows'] if r['product']['product'] == 'retro_10x12')
        self.assertEqual(max(row['candidates'], key=lambda candidate: candidate['score'])['id'], sharp['id'])
        self.workflow.configure(self.job, {'print_preferences': {CHILD: {'prefer_group': True}}})
        row = next(r for r in self.preview()['rows'] if r['product']['product'] == 'retro_10x12')
        self.assertEqual(max(row['candidates'], key=lambda candidate: candidate['score'])['id'], group['id'])
        self.assertEqual(row['product']['copies'], 2)  # Existing A ×2; never multiply by faces.

    def test_face_clipping_blocks_auto_suggestion_without_rewriting_images(self):
        asset = {'width': 2400, 'height': 3600, 'faces': [{'box': [.3, .02, .6, .12]}]}
        result = metrics(asset, {'product': 'magnet', 'role': 'magnet'})
        self.assertTrue(result['eligible'])
        self.assertFalse(result['safe_to_suggest'])
        self.assertTrue(any('crop' in message for message in result['warnings']))

    def test_multiple_different_designs_require_an_explicit_choice(self):
        self.approve()
        target = self.source / 'Calendars/another.jpg'
        Image.new('RGB', (2400, 3600), 'red').save(target, 'JPEG', dpi=(300, 300))
        self.workflow.scan(self.job)
        asset = next(a for a in self.workflow.store.assets(self.job) if a['name'] == 'another.jpg')
        self.workflow.review(self.job, asset['id'], {'child_ids': [CHILD], 'decision': 'approved'})
        row = next(r for r in self.preview()['rows'] if r['product']['role'] == 'calendar')
        self.assertEqual(row['status'], 'choose_design')
        self.assertIsNone(row['suggested_id'])

    def test_apply_requires_current_revision_and_never_partially_applies(self):
        self.approve()
        preview = self.preview()
        row = next(r for r in preview['rows'] if r['product']['role'] == 'retro')
        payload = {'revision': preview['revision'], 'mode': 'suggested', 'items': [{'key': row['key'], 'asset_id': row['suggested_id']}]}
        self.workflow.configure(self.job, {'print_preferences': {CHILD: {'prefer_group': True}}})
        with self.assertRaisesRegex(ValueError, 'changed'):
            apply_choices(self.workflow, self.job, payload)
        preview = self.preview(); payload['revision'] = preview['revision']
        payload['items'].append({'key': 'foreign-child:calendar', 'asset_id': row['suggested_id']})
        with self.assertRaises(ValueError):
            apply_choices(self.workflow, self.job, payload)
        self.assertEqual(self.workflow.store.get(self.job)['config']['print_selections'], {})

    def test_suggested_apply_preserves_existing_choices_and_all_reviews(self):
        self.approve()
        preview = self.preview()
        row = next(r for r in preview['rows'] if r['product']['role'] == 'retro')
        before = self.workflow.store.assets(self.job)
        payload = {'revision': preview['revision'], 'mode': 'suggested', 'items': [{'key': row['key'], 'asset_id': row['suggested_id']}]}
        self.assertEqual(apply_choices(self.workflow, self.job, payload)['applied'], 1)
        self.assertEqual(self.workflow.store.assets(self.job), before)
        payload['revision'] = self.preview()['revision']
        with self.assertRaisesRegex(ValueError, 'already saved'):
            apply_choices(self.workflow, self.job, payload)
        self.assertEqual(next(r for r in self.preview()['rows'] if r['key'] == row['key'])['status'], 'chosen')

    def test_unapproved_or_undersized_photos_cannot_be_applied(self):
        preview = self.preview(); row = next(r for r in preview['rows'] if r['product']['role'] == 'photo')
        payload = {'revision': preview['revision'], 'items': [{'key': row['key'], 'asset_id': self.asset('photo')['id']}]}
        with self.assertRaisesRegex(ValueError, 'approved'):
            apply_choices(self.workflow, self.job, payload)
        self.approve()
        photo = self.asset('photo'); photo.update(width=200, height=300); self.workflow.store.put_asset(self.job, photo)
        payload['revision'] = self.preview()['revision']
        with self.assertRaisesRegex(ValueError, 'resolution'):
            apply_choices(self.workflow, self.job, payload)

    def test_print_preferences_reject_unknown_children(self):
        before = self.workflow.store.get(self.job)
        with self.assertRaises(ValueError):
            self.workflow.configure(self.job, {'print_preferences': {'other-school': {'prefer_group': True}}})
        self.assertEqual(self.workflow.store.get(self.job), before)

    def test_revision_checked_preference_changes_no_reviews_or_print_choices(self):
        self.approve()
        before = self.workflow.store.assets(self.job)
        preview = self.preview()
        apply_choices(self.workflow, self.job, {'revision': preview['revision'], 'mode': 'preference',
            'child_id': CHILD, 'prefer_group': True})
        self.assertEqual(self.workflow.store.assets(self.job), before)
        self.assertEqual(self.workflow.store.get(self.job)['config']['print_selections'], {})
        self.assertTrue(self.workflow.store.get(self.job)['config']['print_preferences'][CHILD]['prefer_group'])

    def test_distinct_photos_are_suggested_across_products_without_splitting_copies(self):
        self.approve()
        self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        self.photo('group.jpg', 80, [[.3, .3, .6, .6]])
        before = self.workflow.store.get(self.job), self.workflow.store.assets(self.job)
        rows = [row for row in self.preview()['rows'] if row['status'] == 'suggested']
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({row['suggested_id'] for row in rows}), 3)
        self.assertTrue(all(row['diversity'] == 'different' for row in rows))
        photo = next(row for row in rows if row['product']['product'] == 'photo_15x20')
        self.assertEqual(photo['product']['copies'], 4)  # A ×2 gives two copies each.
        self.assertEqual((self.workflow.store.get(self.job), self.workflow.store.assets(self.job)), before)

    def test_reuse_is_balanced_when_fewer_photos_than_products_exist(self):
        self.approve()
        self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        rows = [row for row in self.preview()['rows'] if row['status'] == 'suggested']
        counts = {identifier: sum(row['suggested_id'] == identifier for row in rows)
                  for identifier in {row['suggested_id'] for row in rows}}
        self.assertEqual(sorted(counts.values()), [1, 2])
        self.assertEqual(sum(row['diversity'] == 'reused' for row in rows), 2)

    def test_saved_photo_is_reserved_without_changing_the_manual_choice(self):
        self.approve()
        saved = self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        self.photo('group.jpg', 80, [[.3, .3, .6, .6]])
        key = CHILD + ':photo_15x20'
        self.workflow.configure(self.job, {'print_selections': {key: saved['id']}})
        preview = self.preview()
        self.assertEqual(next(row for row in preview['rows'] if row['key'] == key)['current_id'], saved['id'])
        drafts = [row for row in preview['rows'] if row['status'] == 'suggested']
        self.assertEqual(len({row['suggested_id'] for row in drafts}), 2)
        self.assertTrue(all(row['suggested_id'] != saved['id'] for row in drafts))

    def test_scarce_square_safe_photo_is_reserved_for_magnet(self):
        self.approve()
        square_safe = self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        self.photo('group.jpg', 80, [[.3, .14, .6, .25]])
        original = next(asset for asset in self.workflow.store.assets(self.job) if asset['name'] == 'photo.jpg')
        original['faces'] = [{'box': [.3, .14, .6, .25], 'quality': {'sharpness': 70}}]
        self.workflow.store.put_asset(self.job, original)
        rows = [row for row in self.preview()['rows'] if row['status'] == 'suggested']
        self.assertEqual(len({row['suggested_id'] for row in rows}), 3)
        self.assertEqual(next(row for row in rows if row['product']['role'] == 'magnet')['suggested_id'], square_safe['id'])

    def test_identical_file_copies_do_not_count_as_different_photos(self):
        self.approve()
        first = self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        duplicate = self.photo('duplicate.jpg', 180, [[.3, .3, .6, .6]])
        self.assertEqual(first['sha256'], duplicate['sha256'])
        assets = {asset['id']: asset for asset in self.workflow.store.assets(self.job)}
        rows = [row for row in self.preview()['rows'] if row['status'] == 'suggested']
        self.assertEqual(len({assets[row['suggested_id']]['sha256'] for row in rows}), 2)
        self.assertTrue(any(row['diversity'] == 'reused' for row in rows))

    def test_accepting_one_varied_suggestion_keeps_remaining_sources_distinct(self):
        self.approve()
        self.photo('sharp.jpg', 180, [[.3, .3, .6, .6]])
        self.photo('group.jpg', 80, [[.3, .3, .6, .6]])
        preview = self.preview()
        first = next(row for row in preview['rows'] if row['status'] == 'suggested')
        apply_choices(self.workflow, self.job, {'revision': preview['revision'], 'mode': 'suggested',
            'items': [{'key': first['key'], 'asset_id': first['suggested_id']}]})
        remaining = [row for row in self.preview()['rows'] if row['status'] == 'suggested']
        self.assertEqual(len({first['suggested_id']} | {row['suggested_id'] for row in remaining}), 3)
