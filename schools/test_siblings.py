"""Sibling orders, enrollment and the shared SFace adapter; synthetic data only."""
from io import BytesIO
from unittest.mock import patch
import numpy as np
from PIL import Image
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from backend.serializers import ChildOrderSerializer
from photo_workflow.opencv_engine import MODEL
from . import face_engine
from .face_tasks import embed_references
from .models import Child, ChildProfile, ClassPhoto, FaceReference, PhotoMatch, School, SchoolClass
from .siblings import merge_family
from .workflow_export import build_export
from photo_workflow.bundles import read_bundle
import zipfile


def image():
    stream = BytesIO()
    Image.new('RGB', (100, 120), 'blue').save(stream, 'JPEG')
    return SimpleUploadedFile('synthetic.jpg', stream.getvalue(), content_type='image/jpeg')


def vector(index=0):
    result = np.zeros(128, dtype=np.float32)
    result[index] = 1
    return result


class SiblingWebsiteTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Synthetic sibling school')
        self.group = SchoolClass.objects.create(school=self.school, name='Synthetic class')
        self.one = Child.objects.create(school_class=self.group, first_name='One', last_name='Family', package_a=True)
        self.two = Child.objects.create(school_class=self.group, first_name='Two', last_name='Family', package_a=True)

    def test_flag_serializes_and_does_not_multiply_packages(self):
        serializer = ChildOrderSerializer(self.one, data={'with_sibling': True}, partial=True, context={'school_class': self.group})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.one.refresh_from_db()
        self.assertTrue(ChildOrderSerializer(self.one).data['with_sibling'])
        self.assertEqual(self.one.package_quantities, {'legacy:a': 1})

    def test_merge_preserves_references_matches_profile_and_one_order(self):
        original_profile = self.one.profile_id
        secondary_profile = self.two.profile_id
        for child in (self.one, self.two):
            FaceReference.objects.create(child=child, image=image())
        photo = ClassPhoto.objects.create(school_class=self.group, image=image())
        PhotoMatch.objects.create(child=self.two, photo=photo, source='manual')
        child = merge_family(self.one.pk, self.two.pk, first_name='One & Two')
        self.assertEqual(child.profile_id, original_profile)
        self.assertTrue(ChildProfile.objects.filter(pk=secondary_profile).exists())
        self.assertEqual(Child.objects.filter(school_class=self.group).count(), 1)
        self.assertEqual(child.package_quantities, {'legacy:a': 1})
        self.assertEqual(child.face_references.count(), 2)
        self.assertEqual(set(child.face_references.values_list('person_key', flat=True)), {str(self.one.pk), str(self.two.pk)})
        self.assertTrue(PhotoMatch.objects.filter(child=child, photo=photo, source='manual').exists())
        with build_export(SchoolClass.objects.filter(pk=self.group.pk)) as content, zipfile.ZipFile(content) as archive:
            document = read_bundle(archive)
        self.assertEqual(document['model'], MODEL)
        self.assertEqual(len(document['children']), 1)
        self.assertTrue(document['children'][0]['with_sibling'])
        self.assertEqual(document['children'][0]['merged_child_ids'], [str(self.two.pk)])
        self.assertEqual(len(document['references']), 2)

    def test_merge_rejects_other_class(self):
        group = SchoolClass.objects.create(school=self.school, name='Other class')
        self.two.school_class = group
        self.two.save()
        with self.assertRaises(ValidationError):
            merge_family(self.one.pk, self.two.pk, first_name='One & Two')
        self.assertEqual(Child.objects.count(), 2)

    def test_old_vectors_are_rebuilt_and_group_faces_retained(self):
        self.one.with_sibling = True
        self.one.save()
        reference = FaceReference.objects.create(child=self.one, image=image(), embedding=[1.] + [0.] * 511)
        with patch.object(face_engine, 'available', return_value=True), patch.object(face_engine, 'reference_embeddings', return_value=[vector(), vector(1)]) as embed:
            references = embed_references(self.group)
        embed.assert_called_once()
        self.assertTrue(embed.call_args.kwargs['allow_group'])
        self.assertEqual(len(references[self.one.pk]), 2)
        reference.refresh_from_db()
        self.assertEqual(len(reference.embedding), 128)
        self.assertEqual(len(reference.additional_embeddings), 1)
        self.assertTrue(reference.embedding_model.startswith(MODEL + ':'))

    def test_sface_rejects_legacy_and_ambiguous_faces(self):
        self.assertIsNone(face_engine.match(np.array([1.] + [0.] * 511), {'one': [vector()]}))
        self.assertIsNone(face_engine.match(vector(), {'one': [vector()], 'two': [vector()]}))
        self.assertEqual(face_engine.match(vector(), {'one': [vector()], 'two': [vector(1)]}).child_id, 'one')
