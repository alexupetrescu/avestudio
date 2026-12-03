"""Order-based delivery rules, separate from a file's saved identity match."""
from copy import deepcopy
import re

from .store import now


def source_role(product):
    # Older saved recipes used the product type as the source type as well.
    return product.get('source_role', 'photo' if product['role'] in ('retro', 'magnet') else product['role'])


def policy(job):
    result = {}
    for child in job['document']['children']:
        roles = {'photo'}  # Every approved ordinary photo belongs in the album.
        for order in child['orders']:
            recipe = job['config']['recipes'].get(order['code'])
            if recipe is None:
                roles = None  # Keep unknown packages visible until configured.
                break
            roles.update(source_role(product) for product in recipe)
        result[child['id']] = roles
    return result


def required(rules, asset, child_id):
    return child_id in rules and (rules[child_id] is None or asset['role'] in rules[child_id])


def confirmed(asset):
    return set(asset['assigned']) if asset['review'] == 'approved' else set(asset.get('approved_child_ids', [])) & set(asset['assigned'])


def pending(asset, rules):
    if asset.get('blocked') or asset['review'] == 'rejected':
        return False
    return not asset['assigned'] or any(required(rules, asset, child) and
        (asset.get('error') or child not in confirmed(asset)) for child in asset['assigned'])


def reopen_new_requirements(old_job, new_job, assets):
    old_rules, new_rules = policy(old_job), policy(new_job)
    updates = []
    for asset in assets:
        newly_needed = {child for child in asset['assigned']
                        if required(new_rules, asset, child) and not required(old_rules, asset, child)}
        if not newly_needed or asset['review'] == 'rejected' or asset.get('blocked'):
            continue
        updated = deepcopy(asset)
        approved = confirmed(asset) - newly_needed
        updated.update(approved_child_ids=sorted(approved), review='pending', delivery_changed_at=now())
        updates.append(updated)
    return updates


def dimensions(product):
    match = re.search(r'(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)', product['product'])
    if match:
        return [float(value) for value in match.groups()]
    if product['role'] == 'magnet':
        return [7.0, 7.0]
    return None
