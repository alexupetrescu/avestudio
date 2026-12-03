"""Explicit, staff-authorized exports for the local photo workflow.

This reads reference storage and orders. It never computes embeddings or changes
children, orders, reference portraits, album links, or PINs.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import tempfile
import zipfile

from django.db.models import Q
from django.http import FileResponse

from photo_workflow.bundles import FORMAT, MODEL, canonical, sha256, valid_vector
from .models import FaceReference
from .offers import catalog_data, child_package_quantities
from .siblings import reference_person, reference_key


def can_export(user):
    return bool(user.is_active and user.is_staff and all(
        user.has_perm(f'schools.view_{model}') or user.has_perm(f'schools.change_{model}')
        for model in ('schoolclass', 'child', 'facereference')
    ))


def build_export(classes):
    document = {
        'format': FORMAT, 'model': MODEL,
        'exported_at': datetime.now(timezone.utc).isoformat(),
        'classes': [], 'children': [], 'references': [], 'warnings': [],
    }
    output = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode='w+b')
    try:
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
            written = set()
            for school_class in classes.select_related('school', 'session').order_by('school_id', 'pk'):
                offers = catalog_data(school_class)
                by_offer = {row['id']: row for row in offers}
                document['classes'].append({
                    'id': str(school_class.pk), 'name': school_class.name,
                    'school_id': str(school_class.school_id), 'school': school_class.school.name,
                    'session_id': school_class.session_id, 'session': school_class.session_label,
                    'packages': offers,
                })
                children = list(school_class.children.prefetch_related('childpackagechoice_set'))
                profiles = {child.profile_id for child in children if child.profile_id}
                references = list(FaceReference.objects.filter(
                    Q(child__school_class=school_class) | Q(child__profile_id__in=profiles),
                ).select_related('child').order_by('pk'))
                for child in children:
                    quantities = child_package_quantities(child)
                    document['children'].append({
                        'id': str(child.pk), 'profile_id': str(child.profile_id) if child.profile_id else None,
                        'class_id': str(school_class.pk), 'name': child.full_name,
                        'with_sibling': child.with_sibling, 'merged_child_ids': child.merged_child_ids,
                        'first_name': child.first_name, 'sibling_first_name': child.sibling_first_name,
                        'orders': [
                            {'offer_id': key, 'code': by_offer[key]['code'], 'quantity': quantity}
                            for key, quantity in quantities.items() if key in by_offer
                        ],
                    })
                    count = 0
                    for reference in references:
                        if reference.child_id != child.pk and not (child.profile_id and reference.child.profile_id == child.profile_id):
                            continue
                        person = reference_person(child, reference)
                        if person == 'sibling' and not child.with_sibling:
                            continue
                        record = {'id': f'{child.pk}-{reference.pk}', 'child_id': str(child.pk),
                                  'person_key': reference_key(child, person) if child.with_sibling and child.sibling_first_name else reference.person_key,
                                  'person_name': child.sibling_first_name if person == 'sibling' else child.first_name,
                                  'embedding': reference.embedding if reference.embedding_model.startswith(MODEL + ':') and valid_vector(reference.embedding) else None,
                                  'image': None, 'sha256': None}
                        if reference.image:
                            try:
                                with reference.image.open('rb') as source:
                                    content = source.read(64 * 1024 * 1024 + 1)
                                if len(content) > 64 * 1024 * 1024:
                                    raise ValueError('Reference exceeds 64 MB.')
                                name = f'references/{reference.pk}.image'
                                if name not in written:
                                    archive.writestr(name, content)
                                    written.add(name)
                                record.update(image=name, sha256=sha256(content))
                            except Exception:
                                document['warnings'].append(f'Reference {reference.pk} for child {child.pk} could not be read.')
                        if record['image'] or record['embedding'] is not None:
                            document['references'].append(record)
                            count += 1
                    if not count:
                        document['warnings'].append(f'Child {child.pk} has no usable reference yet.')
            document['revision'] = sha256(canonical(document))
            archive.writestr('manifest.json', json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False))
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise


def export_response(classes):
    response = FileResponse(build_export(classes), as_attachment=True,
                            filename='avestudio-face-job.zip', content_type='application/zip')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
