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
                roots = document.get('scenes', [{}])[document.get('scene', 0)].get('nodes', [])
                if len(roots) == 1:
                    item['import_root_name'] = document['nodes'][roots[0]].get('name')
            objects.append(item)
        lookup = {item['name']: item for item in objects}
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
        result.append({**shot, 'duration': duration, 'objects': objects,
                       'start_frame': round(shot['start'] * value['fps']),
                       'frame_count': round(shot['end'] * value['fps']) - round(shot['start'] * value['fps'])})
    return {'version': 1, 'renderer': 'unity', 'coordinate_system': 'Blender Z-up meters, front -Y',
            'font': value.get('font'),
            'width': value['width'], 'height': value['height'], 'fps': value['fps'],
            'duration': value['duration'], 'frames_total': max(1, round(value['duration'] * value['fps'])), 'shots': result}


def render(path, spec, root, mode, update):
    print('Unity: checking project and Editor bridge', flush=True)
    project = project_directory()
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
            raise RuntimeError('Unity Editor is not responding. Open FrameStudioUnity and check its Console; saved frames are retained.')
        time.sleep(.25)


def complete_scene(path):
    try:
        packet = json.loads((path / 'unity-scene.json').read_text(encoding='utf-8'))
        result = json.loads((path / 'unity-scenes.json').read_text(encoding='utf-8'))
        return packet['renderer'] == 'unity' and bool(result['scenes'])
    except (OSError, ValueError, KeyError):
        return False
