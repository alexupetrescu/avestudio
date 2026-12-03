"""Preview and explicitly apply refreshed website snapshots to a saved batch."""
from copy import deepcopy
from datetime import datetime
import json
import shutil
import uuid
import zipfile

from .bundles import canonical, read_bundle, sha256
from .classroom_review import confirmed
from .store import now


def reference_content(document, child_id):
    # SFace uses image bytes, not the website's FaceNet embeddings or ZIP paths.
    return sorted(sha256(canonical({'content': r.get('sha256') or sha256(canonical(r.get('embedding'))), 'person': r.get('person_key', '')}))
                  for r in document['references'] if r['child_id'] == child_id)


def timestamp(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None:
            raise ValueError()
        return result
    except (ValueError, TypeError, AttributeError):
        raise ValueError('The export has an invalid date. Download a fresh website ZIP.')


def prepare(job, assets, incoming):
    old = job['document']
    classes = {c['id']: c for c in old['classes']}
    included = {c['id']: c for c in incoming['classes'] if c['id'] in classes}
    if not included:
        raise ValueError('This ZIP has no classrooms from this batch. Use Start a school or Add classrooms instead.')
    for identifier, classroom in included.items():
        previous = classes[identifier]
        if any(previous.get(k) != classroom.get(k) for k in ('school_id', 'session_id')):
            raise ValueError('A classroom changed school or session. Import it as a new batch instead.')
    previous_children = {c['id']: c for c in old['children']}
    refreshed_children = {c['id']: c for c in incoming['children'] if c['class_id'] in included}
    previous_scope = {c['id'] for c in old['children'] if c['class_id'] in included}
    if any(identifier in previous_children and previous_children[identifier]['class_id'] not in included
           for identifier in refreshed_children):
        raise ValueError('Include both the old and new classrooms in the ZIP for a child who moved classrooms.')
    added = set(refreshed_children) - previous_scope
    removed = previous_scope - set(refreshed_children)
    aliases = {source: child['id'] for child in refreshed_children.values() for source in child.get('merged_child_ids', []) if source in removed}
    for source, target in aliases.items():
        if previous_children[source]['class_id'] != refreshed_children[target]['class_id'] or not refreshed_children[target].get('with_sibling'):
            raise ValueError('Sibling merges must stay in the same classroom and be explicitly marked.')
    sibling_changes = set()
    identity_changed = set()
    reference_changes = set()
    rows = []
    metadata_changes = []
    for identifier, classroom in included.items():
        if classroom != classes[identifier]:
            metadata_changes.append({'id': identifier, 'name': classroom['name']})
    for identifier in sorted(previous_scope | set(refreshed_children)):
        before, after = previous_children.get(identifier), refreshed_children.get(identifier)
        fields = []
        if identifier in added:
            fields.append('Added child')
        elif identifier in removed:
            fields.append('Merged into shared family: ' + refreshed_children[aliases[identifier]]['name'] if identifier in aliases else 'Removed from this classroom')
        else:
            if before['name'] != after['name']:
                fields.append(f"Name: {before['name']} → {after['name']}")
            if before['orders'] != after['orders']:
                def orders(child):
                    return ', '.join(f"{o['code']} ×{o['quantity']}" for o in child['orders']) or 'none'
                fields.append(f'Packages: {orders(before)} → {orders(after)}')
            if before.get('with_sibling', False) != after.get('with_sibling', False):
                fields.append('Cu frate/soră: ' + ('yes' if after.get('with_sibling') else 'no'))
                sibling_changes.add(identifier)
            if before.get('sibling_first_name', '') != after.get('sibling_first_name', ''):
                fields.append('Sibling name: ' + (after.get('sibling_first_name') or 'not supplied'))
            if any(before.get(k) != after.get(k) for k in ('profile_id', 'class_id')):
                fields.append('Identity or classroom changed; assignments need review')
                identity_changed.add(identifier)
            if reference_content(old, identifier) != reference_content(incoming, identifier):
                reference_changes.add(identifier)
                fields.append('Website portrait updated')
        if fields:
            child = after or before
            rows.append({'id': identifier, 'name': child['name'], 'class_id': child['class_id'], 'changes': fields})
    replacements = job['config'].get('reference_replacements', {})
    effective_reference_changes = reference_changes - set(replacements)
    sibling_evidence_changed = sibling_changes | {child for child in reference_changes if refreshed_children[child].get('with_sibling')}
    changed = bool(rows or metadata_changes)
    sources = job['config'].get('sources', [{'revision': old['revision'], 'exported_at': old['exported_at'],
                                           'class_ids': list(classes)}])
    if changed:
        exported = timestamp(incoming['exported_at'])
        if any(timestamp(source['exported_at']) > exported for source in sources
               if set(source['class_ids']) & set(included)):
            raise ValueError('This ZIP is older than the saved data for these classrooms. Download a fresh export from admin.')
    document = deepcopy(old)
    if set(included) == set(classes):
        document['model'] = incoming['model']
    document['classes'] = [deepcopy(included.get(c['id'], c)) for c in old['classes']]
    document['children'] = [deepcopy(c) for c in old['children'] if c['class_id'] not in included] + list(deepcopy(refreshed_children).values())
    retained_refs = [deepcopy(r) for r in old['references'] if r['child_id'] not in previous_scope]
    incoming_refs = [deepcopy(r) for r in incoming['references'] if r['child_id'] in refreshed_children]
    if {r['id'] for r in retained_refs} & {r['id'] for r in incoming_refs}:
        raise ValueError('Reference IDs overlap other classrooms. Export the affected classrooms together.')
    document['references'] = retained_refs + incoming_refs
    # Old notices may concern a classroom absent from this partial refresh.
    scope_ids = previous_scope | set(included)
    document['warnings'] = list(dict.fromkeys(
        [notice for notice in old.get('warnings', []) if not any(value in notice for value in scope_ids)]
        + [notice for notice in incoming.get('warnings', []) if not any(c['id'] in notice for c in incoming['children'] if c['class_id'] not in included)]))
    document['exported_at'] = max(old['exported_at'], incoming['exported_at'], key=timestamp)
    config = deepcopy(job['config'])
    config['sibling_overrides'] = {key: value for key, value in config.get('sibling_overrides', {}).items() if key not in removed | sibling_changes}
    config['print_preferences'] = {key: value for key, value in config.get('print_preferences', {}).items()
                                   if key in {child['id'] for child in document['children']}}
    config['reference_replacements'] = {key: value for key, value in replacements.items() if key not in removed | identity_changed}
    supplements = [ref for ref in config.get('reference_supplements', []) if ref['child_id'] not in removed | identity_changed]
    for source, target in aliases.items():
        if source in replacements:
            supplements.append({**replacements[source], 'child_id': target, 'person_key': source})
        if target in config['reference_replacements']:
            config['reference_replacements'][target] = {**config['reference_replacements'][target], 'person_key': target}
    config['reference_supplements'] = supplements
    config['reference_exclusions'] = [key for key in config.get('reference_exclusions', []) if key not in removed | identity_changed]
    invalidated = (removed - set(aliases)) | identity_changed
    config['print_selections'] = {key: value for key, value in config.get('print_selections', {}).items()
                                  if not any(key.startswith(child + ':') for child in invalidated | set(aliases))}
    config['sibling_calendar_confirmations'] = {key: value for key, value in config.get('sibling_calendar_confirmations', {}).items()
                                               if not any(key.startswith(child + ':') for child in removed | sibling_changes | set(aliases.values()))}
    if changed:
        # Existing output is immutable; its summary must not imply it covers new orders.
        config['last_export'] = None
        config['sources'] = sources + [{'revision': incoming['revision'], 'exported_at': incoming['exported_at'],
                                        'class_ids': sorted(included), 'kind': 'resync'}]
    recognition_changed = bool(added or removed or identity_changed or effective_reference_changes or sibling_changes)
    config['matching_stale'] = bool(config.get('matching_stale') or (assets and recognition_changed))
    updated_assets = []
    for asset in assets:
        if not (set(asset['assigned']) | set(asset.get('suggested', []))) & (invalidated | set(aliases) | sibling_evidence_changed):
            continue
        updated = deepcopy(asset)
        approved = {aliases.get(child, child) for child in confirmed(asset) - invalidated}
        updated['assigned'] = sorted({aliases.get(child, child) for child in asset['assigned'] if child not in invalidated})
        updated['suggested'] = sorted({aliases.get(child, child) for child in asset.get('suggested', []) if child not in invalidated})
        for face in updated.get('faces', []):
            if face.get('child_id') in aliases:
                face['child_id'] = aliases[face['child_id']]
            if face.get('child_id') in sibling_evidence_changed:
                face.pop('person_id', None)
        if sibling_evidence_changed & set(updated['assigned']):
            updated.pop('sibling_expected', None)
        updated['approved_child_ids'] = sorted(approved)
        if updated['review'] != 'rejected':
            updated['review'] = 'approved' if updated['assigned'] and set(updated['assigned']) == approved else 'pending'
        if not updated['assigned']:
            updated['manual'] = False
        updated.pop('recognition_assessment', None)
        updated_assets.append(updated)
    from .delivery import reopen_new_requirements
    updated_by_id = {asset['id']: asset for asset in updated_assets}
    current_assets = [updated_by_id.get(asset['id'], asset) for asset in assets]
    for asset in reopen_new_requirements(job, {'document': document, 'config': config}, current_assets):
        updated_by_id[asset['id']] = asset
    updated_assets = list(updated_by_id.values())
    report = {'changed': changed, 'classrooms': [{'id': c['id'], 'name': c['name']} for c in included.values()],
              'ignored_classrooms': len(incoming['classes']) - len(included), 'classroom_changes': metadata_changes,
              'children_added': len(added), 'children_removed': len(removed), 'children_changed': len(rows) - len(added) - len(removed),
              'children_merged': len(aliases),
              'portrait_changes': len(reference_changes), 'local_portraits_kept': len(set(replacements) & set(refreshed_children) - identity_changed),
              'requires_matching': bool(assets and recognition_changed), 'changes': rows,
              'preview_revision': sha256(canonical({'document': old, 'config': job['config'], 'assets': assets, 'incoming_revision': incoming['revision']})),
              'source_revision': incoming['revision']}
    return document, config, updated_assets, report


def resync_bundle(workflow, identifier, stream, *, apply=False, expected=None):
    with workflow.lock:
        job = workflow.store.get(identifier)
        if job['status'] in ('running', 'queued'):
            raise ValueError('Finish or pause this school before resyncing.')
        with zipfile.ZipFile(stream) as archive:
            incoming = read_bundle(archive)
            assets = workflow.store.assets(identifier)
            document, config, updates, report = prepare(job, assets, incoming)
            if not apply:
                return report
            if expected != report['preview_revision']:
                raise ValueError('Saved data or reviews changed. Preview the resync again before applying it.')
            if not report['changed']:
                return report
            receipt_id = uuid.uuid4().hex
            relative = f'resync/{receipt_id}'
            folder = workflow.store.root / 'imports' / config['import_folder'] / relative
            folder.mkdir(parents=True)
            try:
                (folder / 'before.json').write_bytes(canonical({'job': job, 'assets': assets}))
                (folder / 'manifest.json').write_bytes(canonical(incoming))
                scope = {child['id'] for child in incoming['children'] if child['class_id'] in {c['id'] for c in report['classrooms']}}
                for reference in document['references']:
                    if reference['child_id'] in scope and reference.get('image'):
                        name = reference['image']
                        destination = folder / name
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(archive.read(name))
                        reference['image'] = relative + '/' + name
                document['revision'] = sha256(canonical({key: value for key, value in document.items() if key != 'revision'}))
                config['last_resync'] = {**report, 'at': now(), 'backup': relative + '/before.json'}
                workflow.store.commit_resync(identifier, document, config, updates)
            except Exception:
                shutil.rmtree(folder)
                raise
            return report
