"""Build and render Unity scenes through a fixed Editor bridge and validated JSON."""
import hashlib
import json
import math
import struct
from pathlib import Path
import time
import uuid

from . import config
from .jobs import write_json
from .pause_control import checkpoint


def project_directory():
    from .unity_sync import _project
    try:
        settings = json.loads((config.DATA / 'unity-sync.json').read_text(encoding='utf-8'))
        project = _project(settings['project_directory'])
    except (OSError,ValueError,KeyError) as exc:
        raise ValueError('Chưa có project Unity hợp lệ. Cấu hình đồng bộ Unity hoặc chọn Blender trước khi dựng video.') from exc
    manifest = json.loads((project/'Packages/manifest.json').read_text(encoding='utf-8'))
    if 'com.unity.render-pipelines.universal' not in manifest.get('dependencies',{}):
        raise ValueError('Project Unity cần Universal Render Pipeline (URP) để dựng và render video.')
    return project


def install(project=None):
    project = Path(project or project_directory()).resolve()
    source = Path(__file__).parent / 'resources/unity'
    installed = []
    for path in source.rglob('*'):
        if path.suffix not in {'.cs', '.shader'}:
            continue
        target = project / 'Assets/FrameStudio' / path.relative_to(source)
        if target.exists() and target.read_bytes() == path.read_bytes():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # Preserve .meta files and therefore references to bridge components.
        target.write_bytes(path.read_bytes())
        installed.append(str(target))
    inbox = project / 'FrameStudioJobs'
    inbox.mkdir(exist_ok=True)
    write_json(inbox / 'bridge-config.json', {'version': 1, 'output_root': str(config.OUTPUTS.resolve())})
    return {'project': str(project), 'installed': installed}


def compile_packet(scene, root):
    from . import mixamo
    catalog_clips = None
    value = scene.model_dump(mode='json') if hasattr(scene, 'model_dump') else scene
    root = Path(root).resolve()
    shots = value.get('shots') or [{**value, 'title': value['title'], 'start': 0, 'end': value['duration'],
                                   'ambient': .5, 'lights': [], 'node_tracks': []}]
    result = []
    from .asset_manager import AssetManager
    from .unity_assets import rebaked_replacement
    try:
        registry = AssetManager(root).read()['assets']
    except (OSError, ValueError):
        registry = []
    for shot in shots:
        duration = shot['end'] - shot['start']
        if shot.get('ground'):
            raise ValueError('Unity scenes need an existing floor asset; disable generated ground')
        if shot.get('rigs'):
            raise ValueError('Bake prepared rig recipes as reusable GLBs before Unity scene construction')
        objects, documents = [], {}
        for original in shot['objects']:
            item = dict(original)
            if item['kind'] not in {'model', 'empty', 'text'}:
                raise ValueError('Blender must export reusable geometry before Unity placement: ' + item['name'])
            if item.get('repeat'):
                raise ValueError('Expand placement repetitions before building a Unity scene')
            if item['kind'] == 'model':
                replacement = rebaked_replacement(item['asset'], root, registry)
                if replacement:
                    item['replaced_asset'], item['asset'] = item['asset'], replacement
                source = config.asset_path(item['asset'], root)
                config.validate_glb(source)
                if item.get('asset_nodes') or any(item.get('asset_pivot', [])):
                    raise ValueError('Bake selected asset nodes/pivots as a reusable assembly first')
                item['unity_asset'] = 'Assets/FrameStudio/Library/' + source.relative_to(root).as_posix()
                sidecar = source.with_suffix('.unity.json')
                item['assembly_metadata'] = json.loads(sidecar.read_text(encoding='utf-8')) if sidecar.exists() else {}
                raw = source.read_bytes()
                document = json.loads(raw[20:20 + struct.unpack_from('<I', raw, 12)[0]])
                documents[item['name']] = document
                from .unity_assets import validate_node_metadata
                validate_node_metadata(document, item['assembly_metadata'])
                roots = document.get('scenes', [{}])[document.get('scene', 0)].get('nodes', [])
                if len(roots) == 1:
                    item['import_root_name'] = document['nodes'][roots[0]].get('name')
            objects.append(item)
        lookup = {item['name']: item for item in objects}
        clip_uses=[dict(use) for use in shot.get('animation_clips',[])]
        planned_count = len(clip_uses)
        if shot.get('reaches'):
            validate_reaches(shot['reaches'], lookup, clip_uses, duration)
        if clip_uses or any(item.get('assembly_metadata', {}).get('rig_geometry') for item in objects):
            if catalog_clips is None:
                catalog_clips = mixamo.catalog()['clips']
            clip_uses.extend(mixamo.idle_uses(shot, objects, duration, catalog_clips))
        if clip_uses:
            available=mixamo.validate_uses(clip_uses,objects,duration,known=catalog_clips)
            for index, use in enumerate(clip_uses):
                clip=available[use['clip']]
                use['asset_path'],use['clip_name']=clip['asset_path'],clip['clip_name']
                if use.get('match_travel'):
                    use['travel_speed']=round(travel_speed(lookup[use['object']],use['start'],use['end']),4)
                if index < planned_count and any(
                        track['object'] == use['object'] and track.get('rig') in (None, use.get('rig'))
                        and track['node'] in use.get('humanoid_bones', {}).values()
                        for track in shot.get('node_tracks', [])):
                    raise ValueError('Một xương không được điều khiển đồng thời bởi clip và node track')
        seen, tracks, warnings = set(), [], list(shot.get('compile_warnings', []))
        for track in shot.get('node_tracks', []):
            owner = lookup.get(track['object'])
            if not owner or owner['kind'] != 'model':
                raise ValueError('Unity node track references an unknown model')
            metadata = owner['assembly_metadata']
            valid = metadata.get('rigs', {}).get(track['rig'], []) if track.get('rig') else metadata.get('nodes', [])
            if track['node'] not in valid:
                raise ValueError('Unknown movable asset node: ' + track['node'])
            identity = (track['object'], track['node'], track.get('rig'))
            if identity in seen:
                raise ValueError('Duplicate Unity node animation track')
            seen.add(identity)
            times = [key['time'] for key in track['keyframes']]
            if len(set(times)) != len(times) or any(at > duration for at in times):
                raise ValueError('Unity node keyframes must fit their shot with unique times')
            exported = metadata.get('node_aliases', {}).get(track['node'], track['node'])
            if not track.get('rig') and track['object'] in documents and misaligned_spin(
                    documents[track['object']], exported, track):
                # Simplest correct result: the part rides along with its object without spinning.
                warnings.append(f"Dropped spin of {track['object']}/{track['node']}: axis is not the part's own axle")
                continue
            tracks.append(track)
        extra = {'review_times': action_review_times(shot, duration)} if shot.get('direction') else {}
        if warnings:
            extra['compile_warnings'] = warnings
        result.append({**shot, **extra, 'node_tracks': tracks, 'duration': duration, 'objects': objects,
                       'animation_clips':clip_uses,
                       'start_frame': round(shot['start'] * value['fps']),
                       'frame_count': round(shot['end'] * value['fps']) - round(shot['start'] * value['fps'])})
    return {'version': 1, 'renderer': 'unity', 'coordinate_system': 'Blender Z-up meters, front -Y',
            'font': value.get('font'),
            'width': value['width'], 'height': value['height'], 'fps': value['fps'],
            'duration': value['duration'], 'frames_total': max(1, round(value['duration'] * value['fps'])), 'shots': result}


def _node_matrix(node):
    """4x4 row-major local matrix of a glTF node (TRS or matrix)."""
    if 'matrix' in node:
        m = node['matrix']
        return [[m[c*4+r] for c in range(4)] for r in range(4)]
    x, y, z, w = node.get('rotation', [0, 0, 0, 1])
    sx, sy, sz = node.get('scale', [1, 1, 1])
    tx, ty, tz = node.get('translation', [0, 0, 0])
    r = [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
         [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
         [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]
    return [[r[0][0]*sx, r[0][1]*sy, r[0][2]*sz, tx], [r[1][0]*sx, r[1][1]*sy, r[1][2]*sz, ty],
            [r[2][0]*sx, r[2][1]*sy, r[2][2]*sz, tz], [0, 0, 0, 1]]


def _node_local_extents(document, index):
    """Size of a node's geometry measured in that node's own axes (its rest rotation excluded)."""
    nodes, meshes, accessors = document.get('nodes', []), document.get('meshes', []), document.get('accessors', [])
    low, high = [math.inf]*3, [-math.inf]*3
    sx, sy, sz = nodes[index].get('scale', [1, 1, 1])  # Own scale counts; Unity spins after scaling.
    stack = [(index, [[sx, 0, 0, 0], [0, sy, 0, 0], [0, 0, sz, 0], [0, 0, 0, 1]])]
    while stack:
        current, matrix = stack.pop()
        node = nodes[current]
        for primitive in meshes[node['mesh']].get('primitives', []) if 'mesh' in node else []:
            accessor = accessors[primitive['attributes']['POSITION']]
            lo, hi = accessor.get('min'), accessor.get('max')
            if not lo or not hi:
                continue
            for corner in ((a, b, c) for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])):
                point = [sum(matrix[r][k]*corner[k] for k in range(3)) + matrix[r][3] for r in range(3)]
                low = [min(a, b) for a, b in zip(low, point)]
                high = [max(a, b) for a, b in zip(high, point)]
        for child in node.get('children', []):
            local = _node_matrix(nodes[child])
            stack.append((child, [[sum(matrix[r][k]*local[k][c] for k in range(4)) for c in range(4)] for r in range(4)]))
    return None if low[0] == math.inf else [b-a for a, b in zip(low, high)]


# Blender Euler axis -> the node-local glTF axis FrameStudioTimeline.Rotation spins about.
SPIN_LOCAL_AXIS = {0: 0, 1: 2, 2: 1}


def misaligned_spin(document, exported_name, track):
    """True when a continuous spin (>360 deg) does not turn a disc-like part about its own thin axis.

    Unity applies node rotations in the part's local axes after its rest rotation, so a wheel
    authored as a rotated cylinder spun about the assembly's axle axis wobbles instead of rolling.
    Parts that are not disc-like, or that cannot be measured, are left alone.
    """
    keys = [key['rotation'] for key in track.get('keyframes', []) if key.get('rotation') is not None]
    if len(keys) < 2:
        return False
    ranges = [max(k[i] for k in keys) - min(k[i] for k in keys) for i in range(3)]
    spinning = [i for i, value in enumerate(ranges) if value > 360]
    if len(spinning) != 1:
        return False
    index = next((i for i, node in enumerate(document.get('nodes', [])) if node.get('name') == exported_name), None)
    extents = _node_local_extents(document, index) if index is not None else None
    if not extents:
        return False
    order = sorted(range(3), key=lambda i: extents[i])
    if extents[order[0]] > .6 * extents[order[1]]:
        return False  # Not disc-like: the spin axis cannot be judged from the shape.
    return SPIN_LOCAL_AXIS[spinning[0]] != order[0]


STANDARD_REVIEW_FRACTIONS = (0, .25, .5, .75, .99)


def _location_at(item, time):
    location = list(item.get('location') or (0, 0, 0))
    keys = sorted((k for k in item.get('keyframes') or [] if k.get('location') is not None), key=lambda k: k['time'])
    if not keys:
        return location
    if time <= keys[0]['time']:
        return list(keys[0]['location'])
    for a, b in zip(keys, keys[1:]):
        if a['time'] <= time <= b['time']:
            u = 0 if b['time'] == a['time'] else (time-a['time'])/(b['time']-a['time'])
            return [x+(y-x)*u for x, y in zip(a['location'], b['location'])]
    return list(keys[-1]['location'])


def travel_speed(item, start, end, step=1/15):
    """Average horizontal speed (m/s) of a placement over [start, end], following its location keys."""
    if end <= start:
        return 0.0
    times = sorted({start, end, *(k['time'] for k in item.get('keyframes') or [] if start < k['time'] < end)})
    dense = []
    for a, b in zip(times, times[1:]):
        count = max(1, int((b-a)/step))
        dense += [a+(b-a)*i/count for i in range(count)]
    dense.append(end)
    path = 0.0
    previous = _location_at(item, dense[0])
    for time in dense[1:]:
        current = _location_at(item, time)
        path += ((current[0]-previous[0])**2 + (current[1]-previous[1])**2) ** .5
        previous = current
    return path/(end-start)


def validate_reaches(reaches, lookup, clip_uses, duration):
    """Reaches are layered on a playing Humanoid clip; targets must be real models (and nodes)."""
    busy = {}
    for reach in reaches:
        owner, target = lookup.get(reach['object']), lookup.get(reach['target'])
        if not owner or not target or target is owner:
            raise ValueError('Reach cần nhân vật và mục tiêu là hai model có trong cảnh')
        if reach['end'] > duration + 1e-6:
            raise ValueError('Reach phải nằm trong thời lượng cảnh')
        covered = sorted((u['start'], u['end']) for u in clip_uses if u['object'] == reach['object'])
        cursor = reach['start']
        for a, b in covered:
            if a <= cursor + 1e-6 and b > cursor:
                cursor = b
        if cursor < reach['end'] - 1e-6:
            raise ValueError('Reach chỉ dùng khi nhân vật đang phát clip Humanoid trong suốt khoảng đó')
        if reach.get('node') and reach['node'] not in (target.get('assembly_metadata') or {}).get('nodes', []):
            raise ValueError('Reach node không có trong asset mục tiêu: ' + reach['node'])
        key = (reach['object'], reach['hand'])
        for a, b in busy.get(key, []):
            if max(a, reach['start']) < min(b, reach['end']):
                raise ValueError('Một bàn tay không reach hai mục tiêu cùng lúc')
        busy.setdefault(key, []).append((reach['start'], reach['end']))
        if any(u['object'] == reach['object'] and (u.get('grip') or {}).get('hand') == reach['hand']
               and max(u['start'], reach['start']) < min(u['end'], reach['end']) for u in clip_uses):
            raise ValueError('Bàn tay đang cầm đạo cụ (grip) không thể reach cùng lúc')


def _node_extremes(track):
    """Find reversals and hold boundaries independently on sparse delta channels."""
    keys = sorted(track['keyframes'], key=lambda key: key['time'])
    for channel in ('location', 'rotation', 'scale', 'opacity'):
        samples = [key for key in keys if key.get(channel) is not None]
        for a, b, c in zip(samples, samples[1:], samples[2:]):
            values = [key[channel] for key in (a, b, c)]
            axes = [values] if channel == 'opacity' else zip(*values)
            if any(x != y and (y-x)*(z-y) <= 0 for x, y, z in axes):
                yield b['time']


def action_review_times(shot, duration, limit=3):
    """Prioritize exact contacts and node extremes over approximate action windows."""
    if limit <= 0:
        return []
    standard = [duration*f for f in STANDARD_REVIEW_FRACTIONS]
    reaches = shot.get('reaches') or []
    precise = [reach['contact'] for reach in reaches]
    for track in shot.get('node_tracks', []):
        precise.extend(_node_extremes(track))
    precise.extend(reach['release'] for reach in reaches)
    candidates = []
    for binding in shot.get('bindings', []):
        start, end = binding['start'], min(binding['end'], duration)
        candidates += [start, (start+end)/2, end]
    for use in shot.get('animation_clips', []):
        if use.get('grip'):
            candidates += [use['start'], use['end']]
    # Where a keyed object starts or stops moving (lift-off, landing, contact), plus mid-motion.
    for item in shot.get('objects', []):
        keys = sorted(item.get('keyframes') or [], key=lambda k: k['time'])
        for a, b in zip(keys, keys[1:]):
            if any(a.get(f) != b.get(f) and b.get(f) is not None for f in ('location', 'rotation', 'scale')):
                candidates += [(a['time']+b['time'])/2, b['time'], a['time']]
    chosen = []
    spacing = max(.25, duration*.06)
    # A nearby fixed sample can miss a short touch completely. Preserve the
    # wider spacing for estimated windows and keep the same total image budget.
    for index, time in enumerate(precise + candidates):
        time = round(min(max(time, 0), duration*.99), 3)
        gap = min(1/30, duration*.01) if index < len(precise) else spacing
        if all(abs(time-t) >= gap for t in [*standard, *chosen]):
            chosen.append(time)
        if len(chosen) == limit:
            break
    return sorted(chosen)


def render(path, spec, root, mode, update):
    """Recover known node/import failures twice, keeping a durable retry budget."""
    from .unity_assets import UnityNodeMetadataError, repair_scene_node_metadata
    report_path = Path(path) / 'unity-recovery.json'
    report = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {'attempts': []}
    while True:
        checkpoint(path)
        try:
            result = _render_once(path, spec, root, mode, update)
            if report['attempts']:
                report['state'] = 'completed'
                write_json(report_path, report)
            return result
        except (RuntimeError, UnityNodeMetadataError) as exc:
            known = isinstance(exc, UnityNodeMetadataError) or any(message in str(exc) for message in (
                'Missing asset node:', 'Missing or ambiguous exported node:', 'Unity model has not imported:'))
            if not known or len(report['attempts']) >= 2:
                if report['attempts']:
                    report.update(state='failed', error=str(exc))
                    write_json(report_path, report)
                raise
            checkpoint(path)
            attempt = {'number': len(report['attempts']) + 1, 'error': str(exc), 'state': 'repairing'}
            report['attempts'].append(attempt)
            write_json(report_path, report)
            update(state='rendering', recovery_attempt=attempt['number'],
                   recovery_detail='Unity: tự sửa ánh xạ node và thử lại')
            try:
                repaired = repair_scene_node_metadata(spec, root, Path(path) / 'node-recovery')
            except Exception as repair_error:
                attempt.update(state='failed', repair_error=str(repair_error))
                write_json(report_path, report)
                raise RuntimeError('Unity node recovery failed: ' + str(repair_error)) from exc
            attempt.update(state='repaired' if repaired else 'unavailable', assets=repaired)
            write_json(report_path, report)
            if not repaired:
                raise
            print(f'Unity: repaired node metadata; retry {attempt["number"]}/2', flush=True)


def _render_once(path, spec, root, mode, update):
    print('Unity: checking project and Editor bridge', flush=True)
    project = project_directory()
    from .unity_editor import check_project, unresponsive_message
    check_project(project)
    install(project)
    print('Unity: synchronizing reusable assets', flush=True)
    from .unity_sync import sync_once
    sync = sync_once()
    if sync.get('errors'):
        raise RuntimeError('Unity asset synchronization has conflicts; see unity-sync-status.json')
    packet = compile_packet(spec, root)
    print('Unity: queueing scene construction', flush=True)
    write_json(path / 'unity-scene.json', packet)
    inbox = project / 'FrameStudioJobs' / path.name
    inbox.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    write_json(inbox / 'request.json', {'version': 1, 'token': token,
        'output_directory': str(path.resolve()), 'mode': mode})
    print('Unity constructing scenes and rendering; Blender is only used for reusable assets.', flush=True)
    started, last_heartbeat, last_frames = time.monotonic(), time.monotonic(), -1
    status_path = path / 'unity-status.json'
    while True:
        before_checkpoint = time.monotonic()
        checkpoint(path)
        if time.monotonic() - before_checkpoint > .5:
            last_heartbeat = time.monotonic()
        try:
            state = json.loads(status_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            state = {}
        if state.get('token') == token:
            heartbeat = state.get('heartbeat_unix_ms', 0) / 1000
            if time.time() - heartbeat < 30:
                last_heartbeat = time.monotonic()
            if state.get('state') == 'failed':
                raise RuntimeError(state.get('error') or 'Unity render failed')
            if state.get('state') == 'cancelled':
                raise RuntimeError('Unity render cancelled')
            if state.get('frames_rendered') != last_frames:
                last_frames = state.get('frames_rendered')
                update(state='rendering', unity_shot=state.get('shot'), unity_frames=last_frames)
            if state.get('state') == 'completed':
                from .unity_assets import register_scene_assets
                registered = register_scene_assets(packet, root, path, mode)
                if registered:
                    print(f'Unity: registered {len(registered)} validated reusable assemblies', flush=True)
                write_json(path / 'unity-scenes.json', {'project_directory': str(project),
                    'scenes': [json.loads(p.read_text(encoding='utf-8')) for p in sorted(path.glob('unity-shot-*.json'))],
                    'render_seconds': state.get('elapsed_seconds')})
                return
        if time.monotonic() - started > 180 and time.monotonic() - last_heartbeat > 180:
            raise RuntimeError(unresponsive_message(project))
        time.sleep(.25)


def complete_scene(path):
    try:
        packet = json.loads((path / 'unity-scene.json').read_text(encoding='utf-8'))
        result = json.loads((path / 'unity-scenes.json').read_text(encoding='utf-8'))
        return packet['renderer'] == 'unity' and bool(result['scenes'])
    except (OSError, ValueError, KeyError):
        return False
