"""Recognize designs using verified single-person photos from the same batch."""
from collections import defaultdict
from copy import deepcopy
from pathlib import PurePosixPath
import re

from .recognition import FACE_CACHE_TAG, valid_embedding

DESIGN_ROLES = ('calendar', 'card_1', 'card_3')
CAMERA_NAME = re.compile(r'_?(?:DSCF?|IMG|MG)[_-]?\d+', re.IGNORECASE)


def camera_name(asset):
    stem = PurePosixPath(asset['name']).stem
    if asset['role'] in DESIGN_ROLES:
        parts = stem.rsplit('__', 1)
        if len(parts) != 2:
            return None
        stem = parts[1]
    return stem.casefold() if CAMERA_NAME.fullmatch(stem) else None


def confirmed_design_references(workflow, job, references):
    """Only human-approved, single-face photos teach design matching; never guesses."""
    from .service import checksum
    from .siblings import enabled, person_references
    from .recognition import suggestions
    assets = workflow.store.assets(job['id'])
    allowed = {c['id'] for c in job['document']['children'] if c['class_id'] in job['config']['class_ids']}
    allowed -= set(job['config'].get('reference_exclusions', []))
    gallery = deepcopy(references)
    labels = defaultdict(set)
    camera_sources = defaultdict(list)
    for asset in assets:
        if asset['role'] == 'photo':
            token = camera_name(asset)
            if token:
                camera_sources[token].append(asset)
            if asset['review'] == 'approved':
                labels[asset['sha256']].update(asset['assigned'])
    trusted, seen, taught = {}, set(), set()
    people = person_references(workflow, job)
    for asset in assets:
        if (asset['role'] != 'photo' or asset['review'] != 'approved' or not asset.get('manual')
                or asset.get('blocked') or asset.get('error') or len(asset['assigned']) != 1
                or asset['assigned'][0] not in allowed or len(labels[asset['sha256']]) != 1):
            continue
        if workflow.paused(job['id']):
            return None
        faces = workflow.store.cache_get(f"faces:{FACE_CACHE_TAG}:{asset['sha256']}")
        if faces is None:
            path = workflow.source_path(job, asset)
            if checksum(path) != asset['sha256']:
                continue
            faces = workflow.load_engine(job).faces(path)
            workflow.store.cache_set(f"faces:{FACE_CACHE_TAG}:{asset['sha256']}", faces)
        if not faces or not all(face.get('usable', True) and valid_embedding(face.get('embedding')) for face in faces):
            continue
        if len(faces) > 1:
            if not enabled(job, asset['assigned'][0]):
                continue
            found, details = suggestions(faces, references, float(job['config']['threshold']), float(job['config']['margin']), people)
            if found != asset['assigned'] or not all(face.get('accepted') and face.get('person_id') for face in details):
                continue
        # A previous scan's cache cannot authorize changed source pixels.
        if checksum(workflow.source_path(job, asset)) != asset['sha256']:
            continue
        trusted[asset['id']] = asset
        key = (asset['sha256'], asset['assigned'][0])
        if key not in seen:
            gallery.setdefault(asset['assigned'][0], []).extend(face['embedding'] for face in faces)
            seen.add(key)
            taught.add(asset['assigned'][0])
    return {'references': gallery, 'trusted': trusted, 'camera_sources': camera_sources,
            'photos': len(seen), 'children': len(taught)}


def confirmed_source_for_design(asset, examples):
    """Use a camera filename only when every distinct source is accounted for."""
    token = camera_name(asset)
    sources = examples['camera_sources'].get(token, []) if token else []
    trusted = [source for source in sources if source['id'] in examples['trusted']]
    if not trusted:
        return None
    children = {source['assigned'][0] for source in trusted}
    # Identical exports may occur in multiple folders; different unexplained
    # source images with the same camera filename are ambiguous.
    if len(children) != 1 or {source['sha256'] for source in sources} != {source['sha256'] for source in trusted}:
        return None
    return {'child_ids': sorted(children), 'source_asset_ids': [source['id'] for source in trusted],
            'camera_name': token}
