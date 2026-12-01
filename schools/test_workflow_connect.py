"""Read-only website connection tests, with synthetic records and memory storage."""
from io import BytesIO
import json
import time
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from photo_workflow.bundles import read_bundle
from .models import Child, FaceReference, School, SchoolClass
from .test_workflow import image_bytes
from .workflow_connect import MAX_AGE, SALT
from .tests import HTTPSClient


class WorkflowConnectTests(TestCase):
    client_class = HTTPSClient
    @classmethod
    def setUpTestData(cls):
        cls.operator = get_user_model().objects.create_superuser('connect-operator', password='test-only')
        cls.school = School.objects.create(name='Synthetic connected school')
        cls.classroom = SchoolClass.objects.create(school=cls.school, name='Synthetic classroom')
        cls.other_class = SchoolClass.objects.create(school=cls.school, name='Other classroom')
        cls.child = Child.objects.create(school_class=cls.classroom, first_name='Synthetic', last_name='Child', package_a=True)
        cls.reference = FaceReference.objects.create(child=cls.child,
            image=SimpleUploadedFile('connected-reference.jpg', image_bytes(), content_type='image/jpeg'))
        cls.shared_child = Child.objects.create(school_class=cls.other_class, profile=cls.child.profile,
            first_name='Shared', last_name='Reference')

    def code(self, user=None):
        return signing.dumps({'user': (user or self.operator).pk, 'scope': 'catalog-and-export'}, salt=SALT)

    def request(self, name, data=None, code=None):
        return self.client.post(reverse(name), json.dumps(data or {}), content_type='application/json',
                                HTTP_AUTHORIZATION='Bearer ' + (code or self.code()))

    def test_staff_wizard_requires_csrf_before_issuing_code(self):
        client = HTTPSClient(enforce_csrf_checks=True)
        client.force_login(self.operator)
        response = client.get(reverse('photo-desk-connect'))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['access_code'])
        self.assertEqual(client.post(reverse('photo-desk-connect'), {'action': 'connect'}).status_code, 403)
        response = client.post(reverse('photo-desk-connect'), {'action': 'connect'}, HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)
        grant = signing.loads(response.context['access_code'], salt=SALT, max_age=MAX_AGE)
        self.assertEqual(grant, {'user': self.operator.pk, 'scope': 'catalog-and-export'})
        self.assertIn('no-store', response['Cache-Control'])

    def test_catalog_lists_counts_and_linked_portraits_without_private_album_data(self):
        response = self.request('photo-desk-catalog')
        self.assertEqual(response.status_code, 200)
        classes = {row['id']: row for row in response.json()['classes']}
        self.assertEqual(classes[str(self.classroom.pk)]['portraits'], 1)
        self.assertEqual(classes[str(self.other_class.pk)]['portraits'], 1)
        self.assertEqual(classes[str(self.classroom.pk)]['children'], 1)
        text = response.content.decode()
        for field in ('"pin"', 'teacher_phone', 'embedding', 'password', 'access_code'):
            self.assertNotIn(field, text)

    def test_only_selected_class_is_exported_without_database_changes_or_matching(self):
        before = (self.child.pin, self.child.profile_id, self.child.package_a, FaceReference.objects.count())
        with patch('schools.face_engine.embed_faces') as recognition:
            response = self.request('photo-desk-export', {'class_ids': [str(self.classroom.pk)]})
            self.assertEqual(response.status_code, 200)
            with zipfile.ZipFile(BytesIO(b''.join(response.streaming_content))) as archive:
                document = read_bundle(archive)
            self.assertEqual([c['id'] for c in document['classes']], [str(self.classroom.pk)])
            self.assertEqual([c['id'] for c in document['children']], [str(self.child.pk)])
            recognition.assert_not_called()
        self.child.refresh_from_db()
        self.assertEqual((self.child.pin, self.child.profile_id, self.child.package_a, FaceReference.objects.count()), before)

    def test_session_login_alone_tampered_expired_and_revoked_grants_fail(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.post(reverse('photo-desk-catalog')).status_code, 403)
        self.assertEqual(self.request('photo-desk-catalog', code=self.code() + 'bad').status_code, 403)
        code = self.code()
        with patch('django.core.signing.time.time', return_value=time.time() + MAX_AGE + 2):
            self.assertEqual(self.request('photo-desk-catalog', code=code).status_code, 403)
        self.operator.is_active = False
        self.operator.save(update_fields=['is_active'])
        self.assertEqual(self.request('photo-desk-catalog', code=code).status_code, 403)

    def test_non_staff_cannot_issue_or_use_codes_and_invalid_classes_are_rejected(self):
        user = get_user_model().objects.create_user('crm-only', password='test-only')
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('photo-desk-connect')).status_code, 302)
        self.assertEqual(self.request('photo-desk-catalog', code=self.code(user)).status_code, 403)
        for identifiers in ([], [str(self.classroom.pk)] * 2, ['not-a-uuid'], ['00000000-0000-0000-0000-000000000000']):
            with self.subTest(identifiers=identifiers):
                self.assertEqual(self.request('photo-desk-export', {'class_ids': identifiers}).status_code, 400)
