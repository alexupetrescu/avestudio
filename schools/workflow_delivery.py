"""Manual, resumable uploads and an explicit parent-album publication gate."""
from __future__ import annotations

from collections import defaultdict
from io import BytesIO
import hashlib
import json
import re
import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import FileResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from PIL import Image, ImageOps

from photo_workflow.bundles import RETURN_FORMAT, canonical, safe_member
from .models import Child, ClassPhoto, PhotoMatch, SchoolClass, WorkflowDelivery, WorkflowDeliveryFile


def can_deliver(user):
    return bool(user.is_active and user.is_staff and user.has_perms([
        'schools.add_classphoto', 'schools.add_photomatch', 'schools.change_schoolclass',
    ]) and (user.has_perm('schools.view_child') or user.has_perm('schools.change_child')))


def authorize(request):
    if not can_deliver(request.user):
        raise PermissionDenied


def validate_return(document):
    if not isinstance(document, dict) or document.get('format') != RETURN_FORMAT:
        raise ValueError('Choose album-return.json from a completed local export.')
    uuid.UUID(document['batch_id'])
    children = document.get('children')
    entries = document.get('entries')
    if not isinstance(children, list) or not isinstance(entries, list) or not 1 <= len(entries) <= 10000 or len(children) > 10000:
        raise ValueError('The return manifest has no photos or exceeds the supported size.')
    child_map = {c['id']: c for c in children}
    if len(child_map) != len(children):
        raise ValueError('Repeated child in return manifest.')
    keys = set()
    for entry in entries:
        if (not isinstance(entry, dict) or not isinstance(entry.get('key'), str)
                or not re.fullmatch(r'[a-zA-Z0-9_-]{1,120}', entry['key']) or entry['key'] in keys
                or not re.fullmatch(r'[a-f0-9]{64}', entry.get('sha256', ''))):
            raise ValueError('Invalid or repeated photo entry.')
        keys.add(entry['key'])
        path = entry['path']
        safe_member(path)
        if not path.startswith('Albums/') or not path.lower().endswith(('.jpg', '.jpeg')):
            raise ValueError('Only the Albums photo JPEGs may be uploaded to parent albums.')
        ids = entry.get('child_ids')
        if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)) or set(ids) - set(child_map):
            raise ValueError('Invalid photo assignment.')
        if any(child_map[child]['class_id'] != entry['class_id'] for child in ids):
            raise ValueError('A photo assignment crosses the recorded classroom.')
    validate_live_assignments(entries, child_map)


def validate_live_assignments(entries, child_map=None):
    for entry in entries:
        ids = entry['child_ids']
        rows = list(Child.objects.filter(pk__in=ids, school_class_id=entry['class_id']).values('id', 'profile_id'))
        if len(rows) != len(ids):
            raise ValueError('A child or classroom changed since export. Refresh the website snapshot and review the local job.')
        if child_map is not None:
            for child in rows:
                expected = child_map[str(child['id'])].get('profile_id')
                if (str(child['profile_id']) if child['profile_id'] else None) != expected:
                    raise ValueError('A permanent child identity changed since export. Export and review again.')


def import_page(admin, request):
    authorize(request)
    if request.method == 'POST':
        try:
            if len(request.body) > 16 * 1024 * 1024:
                raise ValueError('Manifest is too large.')
            document = json.loads(request.body)
            validate_return(document)
            batch_id = uuid.UUID(document['batch_id'])
            with transaction.atomic():
                delivery, created = WorkflowDelivery.objects.get_or_create(
                    batch_id=batch_id, defaults={'owner': request.user, 'manifest': document},
                )
                if not created and canonical(delivery.manifest) != canonical(document):
                    raise ValueError('This batch ID already exists with different content.')
                if created:
                    WorkflowDeliveryFile.objects.bulk_create([
                        WorkflowDeliveryFile(delivery=delivery, key=e['key'], school_class_id=e['class_id'],
                                             child_ids=e['child_ids'], sha256=e['sha256'], relative_path=e['path'])
                        for e in document['entries']
                    ])
            return JsonResponse({'review_url': reverse('admin:schools_workflowdelivery_review', args=[delivery.pk]),
                                 'status': delivery.status,
                                 'files': [{'path': f.relative_path, 'uploaded': bool(f.image),
                                            'url': reverse('admin:schools_workflowdelivery_upload', args=[delivery.pk, f.pk])}
                                           for f in delivery.files.all()]})
        except (ValueError, KeyError, TypeError, ValidationError, json.JSONDecodeError) as error:
            return JsonResponse({'error': str(error)}, status=400)
    return TemplateResponse(request, 'admin/schools/workflow/import.html', {
        **admin.admin_site.each_context(request), 'title': 'Import local photo workflow',
        'opts': WorkflowDelivery._meta,
    })


def upload_file(admin, request, delivery_id, file_id):
    authorize(request)
    if request.method != 'POST':
        return HttpResponseBadRequest('POST only')
    try:
        uploaded = request.FILES.get('image')
        if uploaded is None or uploaded.size > 64 * 1024 * 1024:
            raise ValueError('Choose a JPEG no larger than 64 MB.')
        digest = hashlib.sha256()
        for chunk in uploaded.chunks():
            digest.update(chunk)
        uploaded.seek(0)
        with Image.open(uploaded) as image:
            if image.format != 'JPEG':
                raise ValueError('The uploaded file is not a JPEG.')
            image.verify()
        uploaded.seek(0)
        with transaction.atomic():
            delivery = get_object_or_404(WorkflowDelivery.objects.select_for_update(), pk=delivery_id)
            item = get_object_or_404(delivery.files, pk=file_id)
            if digest.hexdigest() != item.sha256:
                raise ValueError('JPEG checksum differs from the approved local export.')
            if item.image:
                return JsonResponse({'ok': True, 'already_uploaded': True})
            if delivery.status != 'draft':
                raise ValueError('This batch is already published.')
            item.image.save(f'workflow_{delivery.batch_id.hex}_{item.pk}.jpg', uploaded, save=False)
            item.save(update_fields=['image'])
        return JsonResponse({'ok': True})
    except (ValueError, OSError) as error:
        return JsonResponse({'error': str(error)}, status=400)


def preview_file(admin, request, delivery_id, file_id):
    authorize(request)
    item = get_object_or_404(WorkflowDeliveryFile, pk=file_id, delivery_id=delivery_id)
    if not item.image:
        return HttpResponseBadRequest('Not uploaded yet')
    # A staff-only preview; stage rows have no parent album PhotoMatch records.
    with item.image.open('rb') as source, Image.open(source) as original:
        image = ImageOps.exif_transpose(original).convert('RGB')
        image.thumbnail((900, 900))
        buffer = BytesIO()
        image.save(buffer, format='JPEG', quality=85)
    buffer.seek(0)
    response = FileResponse(buffer, content_type='image/jpeg')
    patch_cache_control(response, private=True, no_store=True)
    return response


def publish(delivery):
    with transaction.atomic():
        delivery = WorkflowDelivery.objects.select_for_update().get(pk=delivery.pk)
        if delivery.status == 'published':
            return
        files = list(delivery.files.select_related('school_class'))
        if not files or any(not item.image for item in files):
            raise ValueError('Upload all photographs before publishing.')
        child_map = {c['id']: c for c in delivery.manifest['children']}
        validate_live_assignments([{'child_ids': item.child_ids, 'class_id': str(item.school_class_id)} for item in files], child_map)
        # Serialize publication within each classroom, including different local
        # export batches, so the same approved JPEG cannot create two photos.
        list(SchoolClass.objects.filter(pk__in={item.school_class_id for item in files}).order_by('pk').select_for_update())
        published_here = {}
        for item in files:
            if not item.photo_id:
                previous = WorkflowDeliveryFile.objects.filter(
                    school_class=item.school_class, sha256=item.sha256,
                    delivery__status='published', photo__isnull=False,
                ).select_related('photo').first()
                identity = (item.school_class_id, item.sha256)
                photo = published_here.get(identity) or (previous.photo if previous else None)
                if photo is None:
                    photo = ClassPhoto.objects.create(school_class=item.school_class, image=item.image.name)
                published_here[identity] = photo
                item.photo = photo
                item.save(update_fields=['photo'])
            for child_id in item.child_ids:
                PhotoMatch.objects.get_or_create(photo_id=item.photo_id, child_id=child_id,
                                                defaults={'source': PhotoMatch.SOURCE_MANUAL, 'confidence': 1.0})
        delivery.status = 'published'
        delivery.published_at = timezone.now()
        delivery.save(update_fields=['status', 'published_at'])


def check_faces(delivery):
    from . import face_engine
    from .face_tasks import embed_references
    if not face_engine.available():
        raise ValueError('Face recognition is unavailable on this server. Manual review is still available.')
    classes = {item.school_class_id: item.school_class for item in delivery.files.select_related('school_class')}
    references = {key: embed_references(value) for key, value in classes.items()}
    for item in delivery.files.all():
        if not item.image:
            continue
        with item.image.open('rb') as source, Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert('RGB')
        detected = face_engine.embed_faces(image)
        matched = set()
        unknown = 0
        for face in detected:
            if not getattr(face, 'usable', True):
                unknown += 1
                continue
            result = face_engine.match(face.embedding, references[item.school_class_id])
            if result:
                matched.add(str(result.child_id))
            else:
                unknown += 1
        expected = set(item.child_ids)
        item.face_check = {'status': 'consistent' if matched == expected and not unknown else 'review',
                           'detected': sorted(matched), 'expected': sorted(expected), 'unknown_faces': unknown,
                           'message': 'Second check agrees' if matched == expected and not unknown else 'Inspect this assignment manually'}
        item.save(update_fields=['face_check'])


def review_page(admin, request, delivery_id):
    authorize(request)
    delivery = get_object_or_404(WorkflowDelivery, pk=delivery_id)
    if request.method == 'POST':
        try:
            if request.POST.get('action') == 'check':
                from .workflow_export import can_export
                if not can_export(request.user):
                    raise PermissionDenied
                if delivery.status != 'draft':
                    raise ValueError('This delivery is already published.')
                check_faces(delivery)
                messages.success(request, 'Face checks completed. Review any disagreements before publishing.')
            elif request.POST.get('action') == 'publish':
                if request.POST.get('confirmed') != 'yes':
                    raise ValueError('Confirm that you reviewed the staged assignments.')
                publish(delivery)
                messages.success(request, 'Approved photographs are now available in the existing parent albums.')
            else:
                raise ValueError('Unknown action.')
        except (ValueError, OSError) as error:
            messages.error(request, str(error))
        return redirect('admin:schools_workflowdelivery_review', delivery.pk)
    files = list(delivery.files.select_related('school_class'))
    child_ids = {key for item in files for key in item.child_ids}
    children = {str(child.pk): child for child in Child.objects.filter(pk__in=child_ids).select_related('school_class')}
    grouped = defaultdict(list)
    for item in files:
        for child_id in item.child_ids:
            grouped[child_id].append(item)
    groups = [{'child': children[key], 'files': values} for key, values in grouped.items() if key in children]
    uploaded = sum(bool(item.image) for item in files)
    return TemplateResponse(request, 'admin/schools/workflow/review.html', {
        **admin.admin_site.each_context(request), 'title': 'Review local photo delivery', 'opts': WorkflowDelivery._meta,
        'delivery': delivery, 'groups': groups, 'uploaded': uploaded, 'total': len(files),
        'ready': bool(files) and uploaded == len(files),
    })
