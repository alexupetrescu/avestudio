"""Explicit, transactional merges into one shared sibling order and album."""
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import Child, FaceReference, PhotoMatch


def reference_person(child, reference):
    """Resolve labelled portraits, including portraits retained by explicit merges."""
    key = reference.person_key
    aliases = {*child.merged_child_ids, *reference.child.merged_child_ids}
    return 'sibling' if key and (key.endswith(':sibling') or key in aliases) else 'primary'


def reference_key(child, person='primary'):
    if person not in ('primary', 'sibling'):
        raise ValidationError('Alege copilul pentru acest portret.')
    if person == 'sibling' and not (child.with_sibling and child.sibling_first_name):
        raise ValidationError('Salvează mai întâi prenumele fratelui/surorii și bifează Cu frate/soră.')
    return str(child.pk) + (':sibling' if person == 'sibling' else '')


def latest_reference(child, person='primary', references=None):
    records = list(references if references is not None else child.face_references.select_related('child').all())
    return next((ref for ref in sorted(records, key=lambda ref: (ref.created_at, ref.pk), reverse=True)
                 if reference_person(child, ref) == person), None)


@transaction.atomic
def merge_family(primary_id, secondary_id, *, first_name):
    if str(primary_id) == str(secondary_id):
        raise ValidationError('Choose two different records.')
    records = {str(child.pk): child for child in Child.objects.select_for_update().filter(pk__in=[primary_id, secondary_id]).order_by('pk')}
    primary = records.get(str(primary_id))
    if primary is None:
        raise ValidationError('The retained family record was not found.')
    secondary = records.get(str(secondary_id))
    if secondary is None:
        if str(secondary_id) in primary.merged_child_ids and primary.with_sibling:
            return primary
        raise ValidationError('The second sibling record was not found.')
    if primary.school_class_id != secondary.school_class_id:
        raise ValidationError('Only siblings in the same classroom can share this order.')
    first_name = str(first_name).strip()
    if not first_name or len(first_name) > 120:
        raise ValidationError('Enter both siblings’ names (up to 120 characters).')
    # Keep both enrolled identities. Images, manual matches and old profiles survive.
    FaceReference.objects.filter(child=primary, person_key='').update(person_key=str(primary.pk))
    FaceReference.objects.filter(child=secondary, person_key='').update(person_key=str(secondary.pk))
    FaceReference.objects.filter(child=secondary).update(child=primary)
    for match in PhotoMatch.objects.filter(child=secondary):
        existing, created = PhotoMatch.objects.get_or_create(photo=match.photo, child=primary,
            defaults={'source': match.source, 'confidence': match.confidence})
        if not created and (match.source == PhotoMatch.SOURCE_MANUAL or
                            (existing.source != PhotoMatch.SOURCE_MANUAL and match.confidence > existing.confidence)):
            existing.source, existing.confidence = match.source, match.confidence
            existing.save(update_fields=['source', 'confidence'])
    primary.sibling_first_name = secondary.first_name
    primary.with_sibling = True
    primary.merged_child_ids = list(dict.fromkeys([*primary.merged_child_ids, str(secondary.pk), *secondary.merged_child_ids]))
    primary.save()
    if primary.profile:
        primary.profile.first_name, primary.profile.last_name = primary.given_names, primary.last_name
        primary.profile.save(update_fields=['first_name', 'last_name'])
    secondary.delete()
    return primary
