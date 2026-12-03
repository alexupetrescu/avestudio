"""Read-only technical suggestions and explicit, revision-checked print choices."""
from collections import defaultdict
from copy import deepcopy
import math

from .bundles import canonical, sha256
from .delivery import confirmed, dimensions, source_role
from .store import now
from .siblings import enabled as sibling_enabled, present as siblings_present, calendar_confirmed

CHOICE_VERSION = 'technical-variety-siblings-v3'


def revision(job, assets):
    return sha256(canonical({'algorithm': CHOICE_VERSION, 'id': job['id'], 'document': job['document'], 'assets': assets,
        'dataset': job['config']['dataset'], 'recipes': job['config']['recipes'],
        'selections': job['config']['print_selections'], 'preferences': job['config'].get('print_preferences', {})}))


def metrics(asset, product, prefer_group=False):
    width, height = asset.get('width', 0), asset.get('height', 0)
    size = dimensions(product)
    adequate = width > 0 and height > 0
    if size:
        adequate = adequate and all(have >= need for have, need in zip(sorted((width, height)),
            sorted(round(cm / 2.54 * 300) for cm in size)))
    # Estimate a centred lab crop, choosing the matching portrait/landscape orientation.
    crop, frame = 1.0, [0.0, 0.0, 1.0, 1.0]
    if size and adequate:
        ratio = max(size) / min(size) if width >= height else min(size) / max(size)
        actual = width / height
        if actual > ratio:
            crop = ratio / actual
            frame[0], frame[2] = (1 - crop) / 2, (1 + crop) / 2
        else:
            crop = actual / ratio
            frame[1], frame[3] = (1 - crop) / 2, (1 + crop) / 2
    faces = [face for face in asset.get('faces', []) if isinstance(face.get('box'), list)
             and len(face['box']) == 4 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in face['box'])]
    clipped = any(face['box'][0] < frame[0] or face['box'][1] < frame[1]
                  or face['box'][2] > frame[2] or face['box'][3] > frame[3] for face in faces)
    qualities = [face.get('quality', {}) for face in faces]
    sharpness = sum(max(0, float(q.get('sharpness', 0))) for q in qualities) / max(1, len(qualities))
    face_pixels = min((min(q.get('width_px', 0), q.get('height_px', 0)) for q in qualities), default=0)
    score = 35 * crop + 15 * min(1, (width * height) / 12000000)
    score += 25 * min(1, math.log1p(sharpness) / math.log1p(200)) + 15 * min(1, face_pixels / 300)
    score += 10 if faces and not clipped else 0
    if prefer_group and len(faces) > 1:
        score += 40
    warnings = []
    if not adequate:
        warnings.append('Too few pixels for this print size at 300 ppi.')
    if clipped:
        warnings.append('A centred lab crop could cut into a face. Check the framing.')
    if not faces:
        warnings.append('No saved face-quality measurements; check the photo visually.')
    reasons = ['Enough pixels for this print size.' if adequate else 'Insufficient print resolution.',
               f'Estimated image area retained: {round(crop * 100)}%.']
    if sharpness:
        reasons.append('Saved face-detail measurements used in ranking.')
    if prefer_group and len(faces) > 1:
        reasons.append('Group photo preferred for this shared package.')
    return {'eligible': adequate, 'safe_to_suggest': adequate and not clipped,
            'score': round(score, 2), 'reasons': reasons, 'warnings': warnings,
            'face_count': len(faces), 'area_retained': round(crop, 4)}


def choices(job, assets):
    asset_map = {asset['id']: asset for asset in assets}
    by_child = defaultdict(list)
    for asset in assets:
        if not asset.get('blocked') and not asset.get('error') and asset['review'] != 'rejected':
            for child in asset['assigned']:
                by_child[child].append(asset)
    rows = []
    for child in job['document']['children']:
        products = {}
        for order in child['orders']:
            for product in job['config']['recipes'].get(order['code'], []):
                if product['product'] not in products:
                    products[product['product']] = {**product, 'copies': 0}
                products[product['product']]['copies'] += product['copies'] * order['quantity']
        group = job['config'].get('print_preferences', {}).get(child['id'], {}).get('prefer_group', False)
        for product in products.values():
            shared_calendar = sibling_enabled(job, child['id']) and product['role'] == 'calendar'
            key = child['id'] + ':' + product['product']
            pool = [asset for asset in by_child[child['id']] if asset['role'] == source_role(product)]
            candidates = []
            for asset in pool:
                candidates.append({'id': asset['id'], 'approved': child['id'] in confirmed(asset),
                                   **metrics(asset, product, group)})
                if shared_calendar:
                    verified = siblings_present(asset, child['id'], asset_map)
                    candidates[-1]['siblings_verified'] = verified
                    candidates[-1]['safe_to_suggest'] = candidates[-1]['safe_to_suggest'] and verified
                    if verified:
                        candidates[-1]['reasons'].append('Both enrolled siblings are present.')
                    else:
                        candidates[-1]['warnings'].append('Both siblings are not verified. Select this calendar only after checking that it shows both children.')
            candidates.sort(key=lambda c: (not c['approved'], not c['eligible'], not c['safe_to_suggest'],
                                           -c['score'], next(a['path'] for a in pool if a['id'] == c['id']).casefold()))
            current = job['config']['print_selections'].get(key)
            approved = [c for c in candidates if c['approved'] and c['eligible']]
            unique = {}
            for candidate in approved:
                digest = next(a['sha256'] for a in pool if a['id'] == candidate['id'])
                unique.setdefault(digest, candidate)
            unique = list(unique.values())
            current_candidate = next((c for c in candidates if c['id'] == current), None)
            suggested = None
            if current:
                status = 'chosen' if current_candidate and current_candidate['approved'] and current_candidate['eligible'] else 'choice_needs_attention'
                message = 'Your saved choice is kept.' if status == 'chosen' else 'Your saved choice needs approval, a larger source, or reassignment.'
                if status == 'chosen' and shared_calendar and not calendar_confirmed(job, child['id'], product, asset_map[current], asset_map):
                    status, message = 'choice_needs_attention', 'Check that this calendar shows both siblings, then explicitly select it again to confirm.'
            elif not pool:
                status, message = 'missing', 'No file of this type is assigned to this child.'
            elif not any(c['approved'] for c in candidates):
                status, message = 'awaiting_approval', f'{len(pool)} assigned file(s) await approval in Match & review.'
            elif not approved:
                status, message = 'resolution', 'Assigned approved files are too small for this print size.'
            elif shared_calendar:
                safe = [candidate for candidate in unique if candidate['safe_to_suggest']]
                if safe:
                    suggested = safe[0]['id']
                    status, message = 'suggested', 'Calendar with both enrolled siblings suggested. Check the thumbnail before applying.'
                else:
                    status, message = 'choose_design', 'No calendar is verified to show both siblings. Add a suitable design or inspect and select one manually.'
            elif len(unique) == 1:
                suggested = unique[0]['id']
                status, message = 'single', 'One suitable approved JPEG.'
            elif source_role(product) != 'photo':
                status, message = 'choose_design', f'Choose one of {len(unique)} approved designs.'
            else:
                safe = [c for c in unique if c['safe_to_suggest']]
                if safe:
                    suggested = safe[0]['id']
                    status, message = 'suggested', 'Technical suggestion—check the thumbnail before applying.'
                    if len(safe) > 1 and safe[0]['score'] - safe[1]['score'] < 3:
                        message = 'Similar technical scores—check which pose you prefer.'
                else:
                    status, message = 'check_framing', 'Check the framing before choosing a photo.'
            rows.append({'child_id': child['id'], 'class_id': child['class_id'], 'key': key,
                         'product': product, 'current_id': current, 'suggested_id': suggested,
                         'status': status, 'message': message, 'candidates': candidates})
    diversify(rows, assets)
    return {'rows': rows, 'revision': revision(job, assets)}


def diversify(rows, assets):
    """Maximise distinct source images, then balance reuse and technical fit.

    A product with two copies still occupies one source slot. Saved choices and
    sole-source products are fixed; only draft ordinary-photo suggestions move.
    Unit-capacity min-cost flow also reserves a scarce, safe fit for the product
    that needs it instead of consuming it greedily for an earlier product.
    """
    asset_map = {asset['id']: asset for asset in assets}
    by_child = defaultdict(list)
    for row in rows:
        if source_role(row['product']) == 'photo':
            by_child[row['child_id']].append(row)
    for child_rows in by_child.values():
        used, drafts = defaultdict(int), []
        for row in child_rows:
            fixed = row['current_id'] if row['status'] == 'chosen' else row['suggested_id'] if row['status'] == 'single' else None
            if fixed:
                used[asset_map[fixed]['sha256']] += 1
            elif row['status'] == 'suggested' and not row['current_id']:
                options = {}
                for candidate in row['candidates']:
                    if candidate['approved'] and candidate['eligible'] and candidate['safe_to_suggest']:
                        options.setdefault(asset_map[candidate['id']]['sha256'], candidate)
                if options:
                    drafts.append((row, options))
        if not drafts:
            continue
        digests = sorted({digest for _, options in drafts for digest in options})
        image_nodes = {digest: 1 + len(drafts) + index for index, digest in enumerate(digests)}
        sink = 1 + len(drafts) + len(digests)
        graph = [[] for _ in range(sink + 1)]

        def edge(start, end, cost):
            forward = [end, len(graph[end]), 1, cost]
            backward = [start, len(graph[start]), 0, -cost]
            graph[start].append(forward)
            graph[end].append(backward)
            return forward

        candidates_by_row = []
        for index, (_, options) in enumerate(drafts):
            node = index + 1
            edge(0, node, 0)
            candidates_by_row.append([(digest, candidate, edge(node, image_nodes[digest], -round(candidate['score'] * 100)))
                                      for digest, candidate in options.items()])
        # A new distinct image outranks any possible total quality-score change.
        quality_bound = max(abs(round(candidate['score'] * 100)) for _, options in drafts for candidate in options.values()) + 1
        balance_cost = quality_bound * (len(drafts) + 1)
        repeat_cost = balance_cost * (len(drafts) + sum(used.values()) + 1) ** 2
        for digest, node in image_nodes.items():
            for slot in range(len(drafts)):
                count = used[digest] + slot
                edge(node, sink, (repeat_cost if count else 0) + count * balance_cost)
        for _ in drafts:
            distance, previous = [math.inf] * len(graph), [None] * len(graph)
            distance[0] = 0
            for _ in range(len(graph) - 1):
                changed = False
                for start, links in enumerate(graph):
                    if distance[start] == math.inf:
                        continue
                    for index, (end, _, capacity, cost) in enumerate(links):
                        if capacity and distance[start] + cost < distance[end]:
                            distance[end], previous[end] = distance[start] + cost, (start, index)
                            changed = True
                if not changed:
                    break
            if previous[sink] is None:
                break
            node = sink
            while node:
                start, index = previous[node]
                link = graph[start][index]
                link[2] -= 1
                graph[node][link[1]][2] += 1
                node = start
        assigned = []
        for (row, _), candidates in zip(drafts, candidates_by_row):
            chosen = next(((digest, candidate) for digest, candidate, link in candidates if link[2] == 0), None)
            if chosen:
                digest, candidate = chosen
                row['suggested_id'] = candidate['id']
                used[digest] += 1
                assigned.append((row, digest, candidate))
        for row, digest, candidate in assigned:
            repeated = used[digest] > 1
            row['diversity'] = 'reused' if repeated else 'different'
            row['message'] = ('Photo reused because the suitable alternatives cannot cover every print product.' if repeated
                              else 'A different approved photo is suggested for this print product.')
            candidate['reasons'].append('Reused where needed for the available print fits.' if repeated
                                        else 'Variety: a different source photo across this child’s print products.')


def apply_choices(workflow, identifier, payload):
    with workflow.lock:
        job = workflow.store.get(identifier)
        if job['status'] in ('running', 'queued'):
            raise ValueError('Wait for processing to finish before choosing print photos.')
        if not isinstance(payload, dict) or payload.get('mode', 'manual') not in ('manual', 'suggested', 'preference', 'siblings'):
            raise ValueError('Choose print photos from the current preview.')
        assets = workflow.store.assets(identifier)
        preview = choices(job, assets)
        if payload.get('revision') != preview['revision']:
            raise ValueError('The print preview changed. Refresh print choices before applying.')
        if payload.get('mode') == 'siblings':
            child, value = payload.get('child_id'), payload.get('with_sibling')
            if child not in {row['id'] for row in job['document']['children']} or type(value) is not bool:
                raise ValueError('Choose a child in this batch and a sibling setting.')
            config = deepcopy(job['config'])
            if sibling_enabled(job, child) != value:
                config.setdefault('sibling_overrides', {})[child] = value
                config['matching_stale'] = True
                config['last_export'] = None
                config['sibling_calendar_confirmations'] = {key: asset for key, asset in config.get('sibling_calendar_confirmations', {}).items() if not key.startswith(child + ':')}
            workflow.store.commit_resync(identifier, job['document'], config, [], message=job['message'])
            return {'siblings_updated': 1}
        if payload.get('mode') == 'preference':
            child, prefer_group = payload.get('child_id'), payload.get('prefer_group')
            if not isinstance(child, str) or child not in {c['id'] for c in job['document']['children']} or type(prefer_group) is not bool:
                raise ValueError('Choose a child in this batch and a group-photo preference.')
            config = deepcopy(job['config'])
            config.setdefault('print_preferences', {})[child] = {'prefer_group': prefer_group}
            workflow.store.commit_resync(identifier, job['document'], config, [], message=job['message'])
            return {'preferences_updated': 1}
        items = payload.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= 1000 or not all(isinstance(item, dict) for item in items):
            raise ValueError('Choose between 1 and 1000 print products.')
        rows = {row['key']: row for row in preview['rows']}
        selected, seen = {}, set()
        for item in items:
            key, asset_id = item.get('key'), item.get('asset_id')
            if not isinstance(key, str) or key in seen or key not in rows or not isinstance(asset_id, str):
                raise ValueError('Choose each ordered print product once.')
            seen.add(key)
            row = rows[key]
            candidate = next((c for c in row['candidates'] if c['id'] == asset_id), None)
            if not candidate or not candidate['approved'] or not candidate['eligible']:
                raise ValueError('Choose an approved, correctly assigned JPEG with sufficient print resolution.')
            if payload.get('mode') == 'suggested' and (row['current_id'] or row['suggested_id'] != asset_id):
                raise ValueError('A suggestion changed or a choice is already saved. Refresh before applying.')
            selected[key] = asset_id
        config = deepcopy(job['config'])
        config['print_selections'] = {**config['print_selections'], **selected}
        if payload.get('mode', 'manual') == 'manual':
            for key, asset in selected.items():
                row = rows[key]
                if sibling_enabled(job, row['child_id']) and row['product']['role'] == 'calendar':
                    config.setdefault('sibling_calendar_confirmations', {})[key] = asset
        config['last_export'] = None
        workflow.store.commit_resync(identifier, job['document'], config, [], message=job['message'])
        return {'applied': len(selected)}
