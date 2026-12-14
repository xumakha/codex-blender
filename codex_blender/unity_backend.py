"""Build and render Unity scenes through a fixed Editor bridge and validated JSON."""
import hashlib
import json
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
    for path in source.rglob('*.cs'):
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
    value = scene.model_dump(mode='json') if hasattr(scene, 'model_dump') else scene
    root = Path(root).resolve()
    shots = value.get('shots') or [{**value, 'title': value['title'], 'start': 0, 'end': value['duration'],
                                   'ambient': .5, 'lights': [], 'node_tracks': []}]
    result = []
    for shot in shots:
        duration = shot['end'] - shot['start']
        if shot.get('ground'):
            raise ValueError('Unity scenes need an existing floor asset; disable generated ground')
        if shot.get('rigs'):
            raise ValueError('Bake prepared rig recipes as reusable GLBs before Unity scene construction')
        objects = []
        for original in shot['objects']:
            item = dict(original)
            if item['kind'] not in {'model', 'empty', 'text'}:
                raise ValueError('Blender must export reusable geometry before Unity placement: ' + item['name'])
            if item.get('repeat'):
                raise ValueError('Expand placement repetitions before building a Unity scene')
            if item['kind'] == 'model':
                source = config.asset_path(item['asset'], root)
                config.validate_glb(source)
                if item.get('asset_nodes') or any(item.get('asset_pivot', [])):
                    raise ValueError('Bake selected asset nodes/pivots as a reusable assembly first')
                item['unity_asset'] = 'Assets/FrameStudio/Library/' + source.relative_to(root).as_posix()
                sidecar = source.with_suffix('.unity.json')
                item['assembly_metadata'] = json.loads(sidecar.read_text(encoding='utf-8')) if sidecar.exists() else {}
                raw = source.read_bytes()
                document = json.loads(raw[20:20 + struct.unpack_from('<I', raw, 12)[0]])
                from .unity_assets import validate_node_metadata
                validate_node_metadata(document, item['assembly_metadata'])
                roots = document.get('scenes', [{}])[document.get('scene', 0)].get('nodes', [])
                if len(roots) == 1:
                    item['import_root_name'] = document['nodes'][roots[0]].get('name')
            objects.append(item)
        lookup = {item['name']: item for item in objects}
        clip_uses=[dict(use) for use in shot.get('animation_clips',[])]
        if clip_uses:
            from .mixamo import validate_uses
            available=validate_uses(clip_uses,objects,duration)
            for use in clip_uses:
                clip=available[use['clip']]
                use['asset_path'],use['clip_name']=clip['asset_path'],clip['clip_name']
                if any(track['object']==use['object'] and track['node'] in use.get('humanoid_bones',{}).values()
                       for track in shot.get('node_tracks',[])):
                    raise ValueError('Một xương không được điều khiển đồng thời bởi clip và node track')
        seen = set()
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
        extra = {'review_times': action_review_times(shot, duration)} if shot.get('direction') else {}
        result.append({**shot, **extra, 'duration': duration, 'objects': objects, 'animation_clips':clip_uses,
                       'start_frame': round(shot['start'] * value['fps']),
                       'frame_count': round(shot['end'] * value['fps']) - round(shot['start'] * value['fps'])})
    return {'version': 1, 'renderer': 'unity', 'coordinate_system': 'Blender Z-up meters, front -Y',
            'font': value.get('font'),
            'width': value['width'], 'height': value['height'], 'fps': value['fps'],
            'duration': value['duration'], 'frames_total': max(1, round(value['duration'] * value['fps'])), 'shots': result}


STANDARD_REVIEW_FRACTIONS = (0, .25, .5, .75, .99)


def action_review_times(shot, duration, limit=3):
    """Contact/peak moments the fixed review fractions can miss: binding start, middle and end."""
    standard = [duration*f for f in STANDARD_REVIEW_FRACTIONS]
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
    for time in candidates:
        time = round(min(max(time, 0), duration*.99), 3)
        if all(abs(time-t) >= spacing for t in [*standard, *chosen]):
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
