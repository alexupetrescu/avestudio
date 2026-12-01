"""Short-lived, read-only staff access for the local Photo Desk import wizard."""
from functools import wraps
import json

from django.contrib.admin.views.decorators import staff_member_required
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST

from .models import Child, FaceReference, SchoolClass
from .workflow_export import can_export, export_response

SALT = 'avestudio.photo-desk.read-only.v1'
MAX_AGE = 3600


def catalog():
    classes = list(SchoolClass.objects.select_related('school', 'session').order_by('-school__season', 'school__name', 'name'))
    children = list(Child.objects.filter(school_class__in=classes).values('id', 'school_class_id', 'profile_id'))
    profiles = {c['profile_id'] for c in children if c['profile_id']}
    references = FaceReference.objects.filter(Q(child__school_class__in=classes) | Q(child__profile_id__in=profiles)).exclude(image='').exclude(image__isnull=True)
    direct, linked = set(), set()
    for child_id, profile_id in references.values_list('child_id', 'child__profile_id'):
        direct.add(child_id)
        if profile_id:
            linked.add(profile_id)
    counts = {}
    for child in children:
        row = counts.setdefault(child['school_class_id'], [0, 0])
        row[0] += 1
        row[1] += child['id'] in direct or bool(child['profile_id'] and child['profile_id'] in linked)
    return [{'id': str(c.pk), 'name': c.name, 'school_id': str(c.school_id), 'school': c.school.name,
             'session_id': c.session_id, 'session': c.session_label,
             'children': counts.get(c.pk, [0, 0])[0], 'portraits': counts.get(c.pk, [0, 0])[1]} for c in classes]


@never_cache
@staff_member_required
@csrf_protect
def connect(request):
    if not can_export(request.user):
        raise PermissionDenied
    code = None
    if request.method == 'POST':
        if request.POST.get('action') == 'connect':
            code = signing.dumps({'user': request.user.pk, 'scope': 'catalog-and-export'}, salt=SALT)
    return render(request, 'admin/schools/photo_desk_connect.html', {**admin.site.each_context(request), 'title': 'Photo Desk import',
        'catalog': catalog(), 'access_code': code, 'expires_minutes': MAX_AGE // 60})


def read_access(view):
    @wraps(view)
    def handle(request):
        try:
            authorization = request.headers.get('Authorization', '')
            if not authorization.startswith('Bearer ') or len(authorization) > 4096:
                raise signing.BadSignature()
            grant = signing.loads(authorization[7:], salt=SALT, max_age=MAX_AGE)
            if grant.get('scope') != 'catalog-and-export':
                raise signing.BadSignature()
            user = get_user_model().objects.filter(pk=grant['user']).first()
            if user is None or not can_export(user):
                raise signing.BadSignature()
            response = view(request)
        except (signing.BadSignature, KeyError, TypeError, AttributeError):
            response = JsonResponse({'error': 'Access code expired or unavailable. Create a new code in admin.'}, status=403)
        except (ValueError, ValidationError, json.JSONDecodeError):
            response = JsonResponse({'error': 'Choose valid classrooms.'}, status=400)
        response['Cache-Control'] = 'private, no-store'
        response['Referrer-Policy'] = 'no-referrer'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
    # These endpoints accept only the explicit bearer grant, never session cookies.
    return csrf_exempt(require_POST(handle))


@read_access
def available(request):
    return JsonResponse({'classes': catalog()})


@read_access
def download(request):
    payload = json.loads(request.body)
    identifiers = payload.get('class_ids')
    if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100 or not all(isinstance(value, str) for value in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError()
    classes = SchoolClass.objects.filter(pk__in=identifiers)
    if classes.count() != len(identifiers):
        raise ValueError()
    return export_response(classes)
