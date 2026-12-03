"""Explicit, transactional merges into one shared sibling order and album."""
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import Child, FaceReference, PhotoMatch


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
    primary.first_name = first_name
    primary.with_sibling = True
    primary.merged_child_ids = list(dict.fromkeys([*primary.merged_child_ids, str(secondary.pk), *secondary.merged_child_ids]))
    primary.save()
    if primary.profile:
        primary.profile.first_name, primary.profile.last_name = primary.first_name, primary.last_name
        primary.profile.save(update_fields=['first_name', 'last_name'])
    secondary.delete()
    return primary
