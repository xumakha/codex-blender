"""Deterministic checks on actual Unity preview telemetry and rendered pixels."""
from . import mixamo, standard_sets as sets
from .spatial_relations import world_box


def plain_upper_band(frame):
    """SoftSky is horizontally uniform with a smooth vertical gradient."""
    band = frame.crop((0, 0, frame.width, round(.35 * frame.height))).convert('RGB')
    previous = None
    for y in range(band.height):
        ranges = band.crop((0, y, band.width, y + 1)).getextrema()
        if any(hi - lo > 8 for lo, hi in ranges):
            return False
        row = [lo for lo, hi in ranges]
        if previous and max(abs(a-b) for a, b in zip(previous, row)) > 8:
            return False
        previous = row
    return True


def _soles(item, measured, mapping, rig, joints):
    """Use measured ankles with authored ankle-to-sole offsets when unambiguous.
    For shared bone names use the placement's own transformed foot bounds.
    """
    meta = item['assembly_metadata']
    x, z, y = measured['position']
    scale = item.get('scale', (1, 1, 1))
    transform = ((-x, -y, z), item.get('rotation', (0, 0, 0)), scale)
    for role in ('LeftFoot', 'RightFoot'):
        bone = mapping[role]
        bounds = meta.get('spatial', {}).get(bone, {}).get('bounds')
        if not bounds:
            continue
        head = meta['rig_geometry'][rig][bone].get('head')
        positions = [j['position'] for j in joints if j['name'] == bone]
        if head and len(positions) == 1:
            ax, az, ay = positions[0]
            yield -ax, -ay, az - (head[2] - bounds[0][2]) * scale[2]
        else:
            low, high = world_box(transform, bounds)
            yield (low[0]+high[0])/2, (low[1]+high[1])/2, low[2]


def _unsupported(key, backdrop, soles, airborne):
    support = sets.CHARACTER_SUPPORTS.get(key, sets.STAGES[key])
    spatial = backdrop.get('assembly_metadata', {}).get('spatial', {})
    surfaces = spatial.get(support.surface, {}).get('support_surfaces', [])
    floor = max(surfaces, key=lambda s: s['area'], default=None)
    height = floor['z'] if floor else support.support_height
    # One foot can be in swing. The planted foot has to reach the floor.
    x, y, z = min(soles, key=lambda point: point[2])
    stage = sets.STAGES[key]
    if not stage.walkable:
        # A disabled foot lock permits flight, never a resting pose on the bench.
        tops = spatial.get(stage.surface, {}).get('support_surfaces', [])
        for sx, sy, sz in soles:
            for surface in tops:
                x0, y0, x1, y1 = surface['xy_bounds']
                if x0 <= sx <= x1 and y0 <= sy <= y1 and abs(sz-surface['z']) <= .08:
                    return f'sole Z {sz:.2f} m on non-walkable stage, walkable Z {height:.2f} m'
    if airborne:
        return None
    if floor:
        left, front, right, back = floor['xy_bounds']
        if not (left <= x <= right and front <= y <= back):
            return 'outside the walkable footprint'
    if abs(z-height) > .08:
        return f'sole Z {z:.2f} m, walkable Z {height:.2f} m'
    return None


def direction_issues(shot, samples):
    """shot is the compiled preview packet, including automatically inserted idles."""
    camera = shot['camera']
    intent = shot.get('direction') or {}
    key = sets.backdrop_key(shot['objects']) or shot.get('standard_set')
    kind = camera.get('framing_kind') or intent.get('shot')
    close = kind in ('close_up', 'extreme_close_up')
    minimum = .55 if close else .35 if kind == 'medium' else .20
    focus = camera.get('framing_focus') or ('head' if close else 'whole')
    items = {o['name']: o for o in shot['objects'] if o['kind'] == 'model'}
    identities = shot.get('prepared_placements', {})
    subjects = camera.get('subjects') or [
        name for req in intent.get('subjects', []) for name in items
        if req in (name, identities.get(name))]
    if kind == 'over_the_shoulder':
        subjects = subjects[1:]
    if not subjects and len(items.keys() - {sets.ROOT}) == 1:
        subjects = list(items.keys() - {sets.ROOT})
    profiles = {n: mixamo.rig_profiles(o.get('assembly_metadata', {})) for n, o in items.items()}
    issues = {}
    for sample in samples:
        t = sample['time']
        if key not in sets.IDS and sample.get('plain_upper_band') and any(
                obj.get('name') in items for obj in sample.get('objects', [])):
            issues.setdefault('sky', f'{t:.2f}s: no standard set and plain sky across the upper 35%. '
                              'Use location scenery or reframe down.')
        for obj in sample.get('objects', []):
            name = obj.get('name')
            if name not in items or name == sets.ROOT or obj.get('nearest_depth', 1) <= 0:
                continue
            if not any(start <= t < end for start, end in mixamo.visible_intervals(
                    items[name], shot.get('duration', float('inf')))):
                continue
            l, b, r, top = obj['screen_rect']
            w, h = min(1, r)-max(0, l), min(1, top)-max(0, b)
            visible = w > 0 and h > 0
            prefix = f'{name} at {t:.2f}s'
            if name in subjects:
                lead = name == subjects[0]
                share = max(w, h) if visible else 0
                if lead and share < minimum - 1e-6:
                    issues.setdefault(('size', name), f'{prefix}: primary screen share {share:.1%} '
                                      f'below {minimum:.0%}. Move closer.')
                # A deliberately framed head or torso can extend below the frame.
                crop = lead and focus != 'whole'
                if not visible or top > 1.01 or min(l, 1-r) < -.01 or (not crop and b < -.01):
                    issues.setdefault(('cut', name), f'{prefix}: important subject cut by frame edge '
                                      f'{[round(v, 3) for v in obj["screen_rect"]]}. Reframe.')
            if not visible or not profiles[name]:
                continue
            clips = [u for u in shot.get('animation_clips', []) if u['object'] == name
                     and u['start']-.001 <= t <= u['end']+.001]
            if not clips:
                issues.setdefault(('clip', name), f'{prefix}: visible humanoid has no clip coverage. '
                                  'Cover visible intervals with available_animation_clips including idle.')
            if (key not in sets.IDS or 'position' not in obj
                    or identities.get(name) in (intent.get('elevated_support') or [])):
                continue
            rig = (clips[0].get('rig') if clips else None) or next(iter(profiles[name]))
            if rig not in profiles[name]:
                continue
            soles = list(_soles(items[name], obj, profiles[name][rig], rig, sample.get('joints', [])))
            airborne = any(not u.get('ground_feet', True) for u in clips)
            if soles and (reason := _unsupported(key, items.get(sets.ROOT, {}), soles, airborne)):
                issues.setdefault(('feet', name), f'{prefix}: {reason}. Place feet on character_support '
                                  'beside raised surfaces.')
    return list(issues.values())
