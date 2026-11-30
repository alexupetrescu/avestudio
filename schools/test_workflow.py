"""End-to-end workflow boundaries with synthetic children and solid-colour JPEGs."""
from io import BytesIO
import json
import uuid
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from photo_workflow.bundles import RETURN_FORMAT, read_bundle, sha256
from .models import Child, ClassPhoto, FaceReference, PhotoMatch, School, SchoolClass, WorkflowDelivery
from .workflow_export import build_export
from .tests import HTTPSClient


def image_bytes():
    content = BytesIO()
    Image.new('RGB', (48, 64), 'green').save(content, format='JPEG', dpi=(300, 300))
    return content.getvalue()


class WebsiteExportTests(TestCase):
    client_class = HTTPSClient

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name='Synthetic export school')
        cls.school_class = SchoolClass.objects.create(school=cls.school, name='Test class')
        cls.child = Child.objects.create(school_class=cls.school_class, first_name='Example', last_name='Child', package_a=True)
        cls.reference = FaceReference.objects.create(child=cls.child,
            image=SimpleUploadedFile('reference.jpg', image_bytes(), content_type='image/jpeg'))
        cls.operator = get_user_model().objects.create_superuser('workflow-operator', password='test-only')

    def test_export_reads_images_and_orders_without_processing_or_pins(self):
        with patch('schools.face_engine.embed_faces') as match:
            with build_export(SchoolClass.objects.filter(pk=self.school_class.pk)) as content, zipfile.ZipFile(content) as archive:
                document = read_bundle(archive)
                self.assertEqual(document['children'][0]['id'], str(self.child.pk))
                self.assertEqual(document['children'][0]['orders'][0]['code'], 'A')
                self.assertEqual(len(document['references']), 1)
                self.assertIsNone(document['references'][0]['embedding'])
                self.assertEqual(archive.read(document['references'][0]['image']), image_bytes())
                text = archive.read('manifest.json').decode()
                self.assertNotIn('"pin"', text)
                self.assertNotIn('"teacher_phone"', text)
        match.assert_not_called()
        self.reference.refresh_from_db()
        self.assertIsNone(self.reference.embedding)

    def test_incomplete_class_exports_with_missing_reference_notice(self):
        extra = Child.objects.create(school_class=self.school_class, first_name='Missing', last_name='Reference')
        with build_export(SchoolClass.objects.filter(pk=self.school_class.pk)) as content, zipfile.ZipFile(content) as archive:
            document = read_bundle(archive)
            self.assertEqual(len(document['children']), 2)
            self.assertTrue(any(str(extra.pk) in text for text in document['warnings']))

    def test_reuses_only_explicit_permanent_identity_references(self):
        next_class = SchoolClass.objects.create(school=self.school, name='Later class')
        copied = Child.objects.create(school_class=next_class, first_name='Example', last_name='Child', profile=self.child.profile)
        unrelated = Child.objects.create(school_class=next_class, first_name='Unrelated', last_name='Child')
        with build_export(SchoolClass.objects.filter(pk=next_class.pk)) as content, zipfile.ZipFile(content) as archive:
            document = read_bundle(archive)
            self.assertEqual({r['child_id'] for r in document['references']}, {str(copied.pk)})
            self.assertTrue(any(str(unrelated.pk) in text for text in document['warnings']))

    def test_export_endpoint_requires_staff_reference_permissions(self):
        url = reverse('admin:schools_schoolclass_workflow_export', args=[self.school_class.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        limited = get_user_model().objects.create_user('limited-export', is_staff=True)
        limited.user_permissions.set(Permission.objects.filter(content_type__app_label='schools', codename__in=['view_child','view_schoolclass']))
        self.client.force_login(limited)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.operator)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(BytesIO(b''.join(response.streaming_content))) as archive:
            self.assertEqual(len(read_bundle(archive)['children']), 1)

    def test_admin_has_single_class_export_and_multiple_class_action(self):
        self.client.force_login(self.operator)
        response = self.client.get(reverse('admin:schools_schoolclass_change', args=[self.school_class.pk]))
        self.assertContains(response, 'Export for local photo workflow (ZIP)')
        response = self.client.post(reverse('admin:schools_schoolclass_changelist'), {
            'action': 'export_workflow_action', '_selected_action': [str(self.school_class.pk)],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        # Consume the streaming response through Django's test-client wrapper.
        # Closing it directly emits request_finished outside that wrapper and
        # closes PostgreSQL's connection inside the class-level test transaction.
        with zipfile.ZipFile(BytesIO(b''.join(response.streaming_content))) as archive:
            self.assertEqual(len(read_bundle(archive)['children']), 1)


class WebsiteDeliveryTests(TestCase):
    client_class = HTTPSClient

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name='Synthetic delivery school')
        cls.school_class = SchoolClass.objects.create(school=cls.school, name='Test class')
        cls.child = Child.objects.create(school_class=cls.school_class, first_name='Example', last_name='Recipient')
        cls.operator = get_user_model().objects.create_superuser('delivery-operator', password='test-only')

    def setUp(self):
        self.client.force_login(self.operator)
        self.manifest = {
            'format': RETURN_FORMAT, 'batch_id': uuid.uuid4().hex, 'snapshot_revision': 'test-revision',
            'children': [{'id': str(self.child.pk), 'profile_id': str(self.child.profile_id), 'class_id': str(self.school_class.pk), 'orders': []}],
            'entries': [{'key': 'test_asset', 'class_id': str(self.school_class.pk), 'child_ids': [str(self.child.pk)],
                         'sha256': sha256(image_bytes()), 'path': 'Albums/Test/Child/photo.jpg'}],
        }

    def prepare(self):
        response = self.client.post(reverse('admin:schools_workflowdelivery_import'),
                                    json.dumps(self.manifest), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def upload(self, delivery, content=None):
        return self.client.post(delivery['files'][0]['url'], {
            'image': SimpleUploadedFile('photo.jpg', content or image_bytes(), content_type='image/jpeg'),
        })

    def test_uploaded_photos_stay_out_of_parent_albums_until_confirmed_publication(self):
        pin, profile = self.child.pin, self.child.profile_id
        delivery = self.prepare()
        self.assertEqual(self.upload(delivery).status_code, 200)
        self.assertEqual(ClassPhoto.objects.count(), 0)
        self.assertEqual(PhotoMatch.objects.count(), 0)
        # A missing confirmation cannot publish the uploaded original.
        self.client.post(delivery['review_url'], {'action': 'publish'})
        self.assertEqual(ClassPhoto.objects.count(), 0)
        self.client.post(delivery['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.assertEqual(ClassPhoto.objects.count(), 1)
        self.assertEqual(self.child.photos.count(), 1)
        self.child.refresh_from_db()
        self.assertEqual((self.child.pin, self.child.profile_id), (pin, profile))
        self.assertEqual(WorkflowDelivery.objects.get().status, 'published')

    def test_retries_do_not_duplicate_uploads_or_publication(self):
        delivery = self.prepare()
        self.assertEqual(self.upload(delivery).status_code, 200)
        self.assertTrue(self.upload(delivery).json()['already_uploaded'])
        again = self.prepare()
        self.assertTrue(again['files'][0]['uploaded'])
        for _ in range(2):
            self.client.post(delivery['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.assertEqual(WorkflowDelivery.objects.count(), 1)
        self.assertEqual(ClassPhoto.objects.count(), 1)
        self.assertEqual(PhotoMatch.objects.count(), 1)

    def test_new_export_batch_reuses_an_already_published_jpeg(self):
        first = self.prepare()
        self.upload(first)
        self.client.post(first['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.manifest['batch_id'] = uuid.uuid4().hex
        second = self.prepare()
        self.upload(second)
        self.client.post(second['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.assertEqual(WorkflowDelivery.objects.count(), 2)
        self.assertEqual(ClassPhoto.objects.count(), 1)
        self.assertEqual(PhotoMatch.objects.count(), 1)

    def test_checksums_missing_uploads_and_changed_child_identity_block_publication(self):
        delivery = self.prepare()
        self.assertEqual(self.upload(delivery, b'not-a-jpeg').status_code, 400)
        self.client.post(delivery['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.assertEqual(ClassPhoto.objects.count(), 0)
        self.assertEqual(self.upload(delivery).status_code, 200)
        other_class = SchoolClass.objects.create(school=self.school, name='Other class')
        Child.objects.filter(pk=self.child.pk).update(school_class=other_class)
        self.client.post(delivery['review_url'], {'action': 'publish', 'confirmed': 'yes'})
        self.assertEqual(ClassPhoto.objects.count(), 0)

    def test_wrong_classes_layout_paths_and_other_children_are_rejected(self):
        url = reverse('admin:schools_workflowdelivery_import')
        self.manifest['entries'][0]['path'] = 'GroupedLayouts/Card_1.jpg'
        self.assertEqual(self.client.post(url, json.dumps(self.manifest), content_type='application/json').status_code, 400)
        self.manifest['entries'][0]['path'] = 'Albums/photo.jpg'
        self.manifest['entries'][0]['child_ids'] = [str(uuid.uuid4())]
        self.assertEqual(self.client.post(url, json.dumps(self.manifest), content_type='application/json').status_code, 400)
        self.assertEqual(WorkflowDelivery.objects.count(), 0)

    def test_same_batch_id_with_changed_content_is_rejected(self):
        self.prepare()
        self.manifest['snapshot_revision'] = 'different'
        response = self.client.post(reverse('admin:schools_workflowdelivery_import'), json.dumps(self.manifest), content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_draft_preview_requires_staff_permissions(self):
        delivery = self.prepare()
        self.upload(delivery)
        item = WorkflowDelivery.objects.get().files.get()
        url = reverse('admin:schools_workflowdelivery_preview', args=[item.delivery_id, item.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        staff = get_user_model().objects.create_user('limited-delivery', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url).status_code, 403)

    @patch('schools.face_engine.available', return_value=False)
    def test_optional_unavailable_face_check_does_not_publish(self, available):
        delivery = self.prepare()
        self.upload(delivery)
        response = self.client.post(delivery['review_url'], {'action': 'check'}, follow=True)
        self.assertContains(response, 'Face recognition is unavailable')
        self.assertEqual(ClassPhoto.objects.count(), 0)

    def test_import_and_review_pages_render_and_publish_button_waits_for_upload(self):
        self.assertContains(self.client.get(reverse('admin:schools_workflowdelivery_import')), 'Upload an approved local export')
        delivery = self.prepare()
        self.assertContains(self.client.get(delivery['review_url']), 'Finish uploading every file')
        self.upload(delivery)
        self.assertContains(self.client.get(delivery['review_url']), 'Publish to existing parent albums')
