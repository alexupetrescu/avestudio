"""Explicit, atomic approval of child assignments, including shared photos."""
from .bundles import canonical, sha256
from .store import now
from .delivery import source_role, policy, required


def confirmed(asset):
    return set(asset['assigned']) if asset['review'] == 'approved' else set(asset.get('approved_child_ids', [])) & set(asset['assigned'])


def revision(asset):
    return sha256(canonical(asset))


def requirements(job, assets):
    """Show ordered print copies separately from available source JPEGs."""
    by_child = {}
    for asset in assets:
        if asset.get('blocked') or asset.get('error') or asset['review'] == 'rejected':
            continue
        for child_id in asset['assigned']:
            by_child.setdefault(child_id, {})[asset['id']] = asset
    rules, result = policy(job), {}
    for child in job['document']['children']:
        available = by_child.get(child['id'], {})
        roles, unconfigured = {}, []
        for asset in available.values():
            roles.setdefault(asset['role'], {'role': asset['role'], 'copies': 0, 'files': 0,
                                             'missing': False, 'selected_source': False})['files'] += 1
        for order in child['orders']:
            recipe = job['config']['recipes'].get(order['code'])
            if recipe is None:
                unconfigured.append(order['code'])
                continue
            for product in recipe:
                row = roles.setdefault(product['role'], {'role': product['role'], 'copies': 0, 'files': 0,
                                                         'missing': False, 'selected_source': False})
                row['copies'] += product['copies'] * order['quantity']
                source = source_role(product)
                row['photo_source'] = source == 'photo' and product['role'] != 'photo'
                sources = [asset for asset in available.values() if asset['role'] == source]
                row['source_files'] = len(sources)
                selected = job['config'].get('print_selections', {}).get(child['id'] + ':' + product['product'])
                if selected in {asset['id'] for asset in sources}:
                    row['selected_source'] = True
                elif not sources:
                    row['missing'] = True
        for role, row in roles.items():
            row['required'] = rules[child['id']] is None or role in rules[child['id']]
        extras = [asset['id'] for asset in available.values() if not required(rules, asset, child['id'])]
        result[child['id']] = {'roles': list(roles.values()), 'unconfigured': unconfigured,
                              'has_orders': bool(child['orders']), 'not_ordered': extras}
    return result


def add_to_child(workflow, identifier, payload):
    """Assign selected images atomically, retaining existing shared-photo reviews."""
    with workflow.lock:
        job = workflow.store.get(identifier)
        if job['status'] in ('running', 'queued'):
            raise ValueError('Wait for school processing to finish before adding photos.')
        if not isinstance(payload, dict):
            raise ValueError('Choose a child and images from this school.')
        child_id, items, scope = payload.get('child_id'), payload.get('items'), payload.get('scope', 'unsorted')
        if not isinstance(child_id, str) or child_id not in {child['id'] for child in job['document']['children']}:
            raise ValueError('Choose a child in this school batch.')
        if scope not in ('unsorted', 'all') or not isinstance(items, list) or not 1 <= len(items) <= 500:
            raise ValueError('Choose between 1 and 500 images to add.')
        if not all(isinstance(item, dict) and isinstance(item.get('id'), str) and isinstance(item.get('revision'), str) for item in items) or len({item['id'] for item in items}) != len(items):
            raise ValueError('Choose each image once and refresh the photo picker.')
        assets = []
        for item in items:
            asset = workflow.store.asset(identifier, item['id'])
            if revision(asset) != item['revision']:
                raise ValueError('One of these images changed. Refresh the photo picker and select it again.')
            if asset.get('blocked') or asset.get('error') or asset['review'] == 'rejected' or asset['role'] == 'excluded':
                raise ValueError('Choose readable, eligible images from the photo picker.')
            if scope == 'unsorted' and asset['assigned']:
                raise ValueError('An image is already assigned. Refresh the picker, or choose All school images for a shared photo.')
            assets.append(asset)
        updates = []
        for asset in assets:
            if child_id in asset['assigned']:
                continue
            approved = confirmed(asset)
            asset.update(assigned=sorted(set(asset['assigned']) | {child_id}), approved_child_ids=sorted(approved),
                         review='pending', manual=True, reviewed_at=now())
            asset.pop('recognition_assessment', None)
            updates.append(asset)
        workflow.store.put_assets(identifier, updates)
        return len(updates)


def approve_scope(workflow, identifier, payload):
    with workflow.lock:
        job = workflow.store.get(identifier)
        if job['status'] in ('running', 'queued'):
            raise ValueError('Wait for school processing to finish before approving.')
        if job['config'].get('matching_stale'):
            raise ValueError('Run recognition again after changing classrooms or references before approving.')
        if payload.get('child_id'):
            scope = {child['id'] for child in job['document']['children'] if child['id'] == payload['child_id']}
        else:
            scope = {child['id'] for child in job['document']['children'] if child['class_id'] == payload.get('class_id')}
        if not scope:
            raise ValueError('Choose a classroom or child in this school batch.')
        rules = policy(job)
        assets = [a for a in workflow.store.assets(identifier) if not a.get('blocked') and not a.get('error')
                  and a['review'] != 'rejected' and any(child in scope and required(rules, a, child) for child in a['assigned'])]
        expected = payload.get('items')
        if not isinstance(expected, list) or not all(isinstance(item, dict) for item in expected) or len(expected) != len(assets) or {a['id']: revision(a) for a in assets} != {a.get('id'): a.get('revision') for a in expected}:
            raise ValueError('The displayed assignments changed. Refresh this classroom before approving.')
        if not assets:
            raise ValueError('There are no assigned images to approve here.')
        for asset in assets:
            approved = confirmed(asset) | {child for child in asset['assigned'] if child in scope and required(rules, asset, child)}
            asset.update(approved_child_ids=sorted(approved), review='approved' if approved == set(asset['assigned']) else 'pending', manual=True, reviewed_at=now())
            if asset['review'] == 'approved':
                workflow.assess(asset)
        workflow.store.put_assets(identifier, assets)
        return len(assets)


def remove_child(workflow, identifier, asset_id, payload):
    with workflow.lock:
        if workflow.store.get(identifier)['status'] in ('running', 'queued'):
            raise ValueError('Wait for processing to finish before correcting assignments.')
        asset = workflow.store.asset(identifier, asset_id)
        if payload.get('revision') != revision(asset) or payload.get('child_id') not in asset['assigned']:
            raise ValueError('This assignment changed. Refresh the classroom first.')
        approved = confirmed(asset) - {payload['child_id']}
        assigned = set(asset['assigned']) - {payload['child_id']}
        asset.update(assigned=sorted(assigned), approved_child_ids=sorted(approved),
                     review='approved' if assigned and assigned == approved else 'pending', manual=True, reviewed_at=now())
        asset.pop('recognition_assessment', None)
        if asset['review'] == 'approved':
            workflow.assess(asset)
        workflow.store.put_asset(identifier, asset)
