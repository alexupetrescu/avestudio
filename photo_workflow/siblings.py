"""Explicit shared-family enrollment and evidence that both siblings are present."""
from collections import defaultdict
from .recognition import valid_embedding


def enabled(job, child_id):
    child = next((child for child in job['document']['children'] if child['id'] == child_id), {})
    return job['config'].get('sibling_overrides', {}).get(child_id, child.get('with_sibling', False))


def vectors(check):
    if not check or check.get('status') != 'ready':
        return []
    return [value for value in check.get('embeddings', [check.get('embedding')]) if valid_embedding(value)]


def person_references(workflow, job):
    grouped = defaultdict(list)
    for reference in workflow.effective_references(job):
        if enabled(job, reference['child_id']):
            check = workflow.store.cache_get(workflow.reference_key(reference))
            values = vectors(check)
            if values:
                grouped[reference['child_id']].append((reference, values))
    result = {}
    for child_id, rows in grouped.items():
        # A portrait showing both children provides distinct physical-face anchors.
        anchors = sorted((row for row in rows if len(row[1]) > 1), key=lambda row: (-len(row[1]), row[0]['id']))
        if anchors:
            reference, values = anchors[0]
            result[child_id] = {f"{reference['id']}:{index}": [value] for index, value in enumerate(values)}
        else:
            # Merged individual records retain their original reference identity.
            people = defaultdict(list)
            for reference, values in rows:
                if reference.get('person_key') and len(values) == 1:
                    people[reference['person_key']].extend(values)
            if len(people) >= 2:
                result[child_id] = dict(people)
    return result


def present(asset, child_id, asset_map=None):
    people = {face.get('person_id') for face in asset.get('faces', [])
              if face.get('accepted') and face.get('child_id') == child_id and face.get('person_id')}
    if len(people) >= max(2, asset.get('sibling_expected', {}).get(child_id, 2)):
        return True
    source = asset.get('assignment_source', {})
    detected_family_faces = sum(face.get('accepted') and face.get('child_id') == child_id for face in asset.get('faces', []))
    if asset_map and detected_family_faces >= 2 and asset.get('role') == 'calendar' and source.get('kind') == 'approved-photo-filename':
        sources = [asset_map[key] for key in source.get('source_asset_ids', []) if key in asset_map]
        return bool(sources) and all(child_id in row.get('assigned', []) and present(row, child_id) for row in sources)
    return False


def calendar_confirmed(job, child_id, product, asset, asset_map=None):
    return (not enabled(job, child_id) or product['role'] != 'calendar'
            or present(asset, child_id, asset_map)
            or job['config'].get('sibling_calendar_confirmations', {}).get(child_id + ':' + product['product']) == asset['id'])
