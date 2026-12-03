"""Portable website export format. This module has no Django dependency."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import PurePosixPath
import re
import stat
import zipfile
from .opencv_engine import MODEL

FORMAT = 'avestudio-face-job-v1'
LEGACY_MODEL = 'facenet-inception-resnet-v1-vggface2-512-v1'
RETURN_FORMAT = 'avestudio-album-return-v1'
MAX_MANIFEST = 16 * 1024 * 1024
MAX_MEMBER = 64 * 1024 * 1024
MAX_ARCHIVE = 1024 * 1024 * 1024


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def valid_vector(value, model=MODEL):
    return (isinstance(value, list) and len(value) == (512 if model == LEGACY_MODEL else 128)
            and all(type(x) in (int, float) and math.isfinite(x) for x in value)
            and 0.8 < sum(x * x for x in value) ** 0.5 < 1.2)


def safe_member(name):
    path = PurePosixPath(name)
    if (not name or '\\' in name or ':' in name or path.is_absolute()
            or any(p in ('..', '.') for p in name.split('/')) or name.endswith('/')):
        raise ValueError('Invalid file path in ZIP.')
    return path


def checked_archive(archive):
    members = {}
    total = 0
    for item in archive.infolist():
        safe_member(item.filename)
        if item.filename in members or stat.S_ISLNK(item.external_attr >> 16):
            raise ValueError('Duplicate file or symbolic link in ZIP.')
        total += item.file_size
        if item.file_size > MAX_MEMBER or total > MAX_ARCHIVE or len(members) >= 15000:
            raise ValueError('ZIP exceeds the supported size or file count.')
        members[item.filename] = item
    return members


def read_bundle(archive):
    members = checked_archive(archive)
    if 'manifest.json' not in members or members['manifest.json'].file_size > MAX_MANIFEST:
        raise ValueError('A website export must contain manifest.json.')
    document = json.loads(archive.read('manifest.json'))
    if document.get('format') != FORMAT or document.get('model') not in (MODEL, LEGACY_MODEL):
        raise ValueError('This export format or face model is not supported.')
    classes, children, references = (document.get(key) for key in ('classes', 'children', 'references'))
    if not all(isinstance(v, list) for v in (classes, children, references)):
        raise ValueError('Incomplete website export.')
    class_ids, child_ids, ref_ids = set(), set(), set()
    for row in classes:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in class_ids:
            raise ValueError('Invalid or repeated class ID.')
        class_ids.add(row['id'])
    for row in children:
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in child_ids
                or row.get('class_id') not in class_ids or not isinstance(row.get('name'), str)
                or not isinstance(row.get('orders'), list)):
            raise ValueError('Invalid child or classroom relationship.')
        child_ids.add(row['id'])
        if type(row.get('with_sibling', False)) is not bool:
            raise ValueError('Invalid sibling setting.')
        if any(not isinstance(row.get(key, ''), str) or len(row.get(key, '')) > 120 for key in ('first_name', 'sibling_first_name')):
            raise ValueError('Invalid sibling names.')
        if (not isinstance(row.get('merged_child_ids', []), list)
                or any(not isinstance(value, str) for value in row.get('merged_child_ids', []))):
            raise ValueError('Invalid merged child IDs.')
        for order in row['orders']:
            if (not isinstance(order, dict) or not isinstance(order.get('code'), str)
                    or type(order.get('quantity')) is not int or not 1 <= order['quantity'] <= 99):
                raise ValueError('Invalid package quantity.')
    aliases = set()
    for row in children:
        for alias in row.get('merged_child_ids', []):
            if not alias or alias in child_ids or alias in aliases or len(alias) > 80:
                raise ValueError('Merged child IDs must identify distinct previous records.')
            aliases.add(alias)
    for row in references:
        if any(not isinstance(row.get(key, ''), str) or len(row.get(key, '')) > limit for key, limit in (('person_key', 80), ('person_name', 120))):
            raise ValueError('Invalid reference person label.')
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in ref_ids
                or row.get('child_id') not in child_ids):
            raise ValueError('Invalid reference relationship.')
        ref_ids.add(row['id'])
        path = row.get('image')
        if path:
            safe_member(path)
            if not path.startswith('references/') or path not in members:
                raise ValueError('A reference image is missing from the ZIP.')
            if sha256(archive.read(path)) != row.get('sha256'):
                raise ValueError('Reference image checksum failed.')
        if row.get('embedding') is not None and not valid_vector(row['embedding'], document['model']):
            raise ValueError('Invalid face vector in website export.')
        if not path and row.get('embedding') is None:
            raise ValueError('Reference has neither an image nor a face vector.')
    expected = sha256(canonical({k: v for k, v in document.items() if k != 'revision'}))
    if document.get('revision') != expected:
        raise ValueError('Website export revision checksum failed.')
    allowed = {'manifest.json'} | {r['image'] for r in references if r.get('image')}
    if set(members) != allowed:
        raise ValueError('Unexpected files in website export.')
    return document


def safe_label(value, limit=65):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .')[:limit].rstrip(' .')
    if not value or value.upper().split('.')[0] in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(10)), *(f'LPT{i}' for i in range(10))}:
        value = '_' + value
    return value or '_'
