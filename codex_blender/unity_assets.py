"""Bake existing component recipes once as reusable rigged GLBs for Unity."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import shutil
import uuid

from . import config
from .jobs import write_json


class UnityNodeMetadataError(ValueError):
    pass


def probe_axis(delta):
    """Resolve q/-q ambiguity using the known positive 10-degree calibration step."""
    w, x, y, z = delta
    length = math.hypot(x, y, z)
    if not math.isclose(math.hypot(w, length), 1, abs_tol=.001) or not math.isclose(
            2 * math.atan2(length, abs(w)), math.radians(10), abs_tol=.001):
        raise ValueError('Expected a 10-degree joint calibration probe')
    return [component / math.copysign(length, w) for component in (x, y, z)]


def validate_joint_axes(axes):
    """The three exported probe rotations must form a right-handed unit basis."""
    for name, basis in axes.items():
        if len(basis) != 3 or any(len(axis) != 3 for axis in basis):
            raise ValueError(f'Invalid calibration shape for {name}')
        x, y, z = basis
        cross = [x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0]]
        if not (all(abs(math.hypot(*axis)-1) < .001 for axis in basis)
                and abs(sum(a*b for a, b in zip(x, y))) < .001
                and math.dist(cross, z) < .001):
            raise ValueError(f'Invalid joint calibration for {name}')


def rebaked_replacement(asset, root, registry):
    """Return the superseding re-bake of ``asset`` when it is the same assembly.

    A re-bake that only corrects data such as joint calibration keeps the recipe, nodes,
    rigs and node aliases. Saved scenes then use the corrected file; any structural change
    keeps the original path so saved layouts and approvals stay valid.
    """
    by_source = {entry['source_file']: entry for entry in registry}
    by_id = {entry['asset_id']: entry for entry in registry}
    entry = by_source.get(asset)
    replacement = by_id.get(entry.get('superseded_by')) if entry else None
    if not replacement or replacement['source_file'] == asset:
        return None
    try:
        old, new = config.asset_path(asset, root), config.asset_path(replacement['source_file'], root)
        read = lambda path, name: json.loads(path.with_name(name).read_text(encoding='utf-8'))
        old_meta, new_meta = read(old, 'assembly.unity.json'), read(new, 'assembly.unity.json')
        if read(old, 'assembly.json') != read(new, 'assembly.json'):
            return None
        validate_joint_axes(new_meta.get('bone_axes', {}))
    except (OSError, ValueError, KeyError):
        return None
    if any(old_meta.get(key) != new_meta.get(key) for key in ('nodes', 'rigs', 'node_aliases')):
        return None
    return replacement['source_file']


def validate_export_attributes(document):
    """Check the actual exported streams. Solid materials need no UV layer."""
    accessors = document.get('accessors', [])

    def texture_sets(block):
        for key, value in block.items():
            if isinstance(value, dict):
                if key.endswith('Texture') and 'index' in value:
                    transform = value.get('extensions', {}).get('KHR_texture_transform', {})
                    yield transform.get('texCoord', value.get('texCoord', 0))
                else:
                    yield from texture_sets(value)

    for mesh in document['meshes']:
        for index, primitive in enumerate(mesh.get('primitives', [])):
            label = f"{mesh.get('name', 'mesh')} primitive {index}"
            attributes = primitive.get('attributes', {})
            required = {'POSITION': 'VEC3'}
            if primitive.get('mode', 4) in (4, 5, 6):
                required['NORMAL'] = 'VEC3'
            if 'material' in primitive:
                material = primitive['material']
                if type(material) is not int or not 0 <= material < len(document.get('materials', [])):
                    raise ValueError(f'{label}: invalid material')
                for uv in texture_sets(document['materials'][material]):
                    required[f'TEXCOORD_{uv}'] = 'VEC2'
            count = None
            for key, kind in required.items():
                ref = attributes.get(key, -1)
                if type(ref) is not int or not 0 <= ref < len(accessors):
                    raise ValueError(f'{label}: missing {key}')
                stream = accessors[ref]
                if count is None:
                    count = stream.get('count')
                if type(count) is not int or count <= 0 or stream.get('count') != count or stream.get('type') != kind:
                    raise ValueError(f'{label}: invalid {key} stream')


def validate_node_metadata(document, metadata):
    """Check the logical component contract against real GLB names before Unity."""
    names = set(metadata.get('nodes', [])) | set(metadata.get('node_defaults', {})) | set(metadata.get('rigs', {}))
    aliases = metadata.get('node_aliases', {})
    try:
        exported_node_aliases(document, {name: aliases.get(name, name) for name in names})
    except ValueError as exc:
        raise UnityNodeMetadataError(str(exc)) from exc


def _read_document(path):
    import struct
    with Path(path).open('rb') as stream:
        stream.seek(12)
        length, kind = struct.unpack('<I4s', stream.read(8))
        if kind != b'JSON':
            raise ValueError('Unity asset needs a GLB JSON chunk')
        return json.loads(stream.read(length))


def _run_bakes(items, root, work):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    request = work / 'unity-assets-request.json'
    log_path = work / 'unity-assets-blender.log'
    progress_path = work / 'unity-assets-progress.json'
    command = config.blender_command() + [str(config.ROOT / 'codex_blender/bake_unity_assets.py'),
                                         '--', str(request)]
    pending = list(items)
    for attempt in range(2):
        token = uuid.uuid4().hex
        write_json(request, {'source_library': str(root), 'assets': pending,
                             'progress': str(progress_path.resolve()), 'token': token})
        try:
            with log_path.open('a', encoding='utf-8') as log:
                subprocess.run(command, cwd=config.ROOT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                               stdout=log, stderr=log, check=True, timeout=900,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            return
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            try:
                progress = json.loads(progress_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                progress = {}
            if progress.get('token') == token:
                pending = pending[progress.get('completed', 0):]
            if not pending:
                return  # Blender recorded every completed export before exiting.
            if isinstance(exc, subprocess.TimeoutExpired) and not attempt:
                continue
            if isinstance(exc, subprocess.TimeoutExpired):
                detail = 'Blender vượt thời gian chờ khi chuẩn bị asset Unity.'
            else:
                with log_path.open('rb') as log:
                    log.seek(max(0, log_path.stat().st_size - 6000))
                    lines = log.read().decode('utf-8', 'replace').strip().splitlines()
                detail = lines[-1] if lines else f'Blender thoát với mã {exc.returncode}.'
            raise RuntimeError(f"Chưa chuẩn bị được asset Unity {pending[0]['name']}. {detail} "
                               f'Asset đã xong được giữ lại. Xem {log_path}') from exc


def repair_scene_node_metadata(scene, root, work):
    """Reconstruct names from saved recipes without rewriting any geometry."""
    value = scene.model_dump(mode='json') if hasattr(scene, 'model_dump') else scene
    objects = [obj for shot in value.get('shots', []) for obj in shot['objects']] if value.get('shots') else value.get('objects', [])
    sources = sorted({obj['asset'] for obj in objects if obj.get('kind') == 'model'
                      and (obj.get('asset') or '').startswith('generated/unity-prepared/')})
    items = []
    for source in sources:
        path = config.asset_path(source, root)
        recipe = json.loads(path.with_name('assembly.json').read_text(encoding='utf-8'))
        metadata = json.loads(path.with_suffix('.unity.json').read_text(encoding='utf-8'))
        items.append({'objects': recipe['objects'], 'rigs': recipe['rigs'],
                      'name': metadata['name'], 'output': str(path), 'metadata_only': True})
    if not items:
        return []
    _run_bakes(items, Path(root).resolve(), work)
    for source in sources:
        path = config.asset_path(source, root)
        validate_node_metadata(_read_document(path), json.loads(path.with_suffix('.unity.json').read_text(encoding='utf-8')))
    return sources


def exported_node_aliases(document, authored_names):
    """Record actual exported object names; never infer Blender suffixes in Unity."""
    from collections import Counter
    names = Counter(node.get('name') for node in document.get('nodes', []))
    for logical, actual in authored_names.items():
        if names[actual] == 0 or (logical != actual and names[actual] != 1):
            raise ValueError(f'Unity assembly node {logical}: expected one exported {actual}, found {names[actual]}')
    if len(set(authored_names.values())) != len(authored_names):
        raise ValueError('Unity authored nodes must map to distinct exported objects')
    return dict(authored_names)


def register_reviewed(root, asset, preview):
    """Register a validated assembly only after an actual Unity render exists."""
    from .asset_manager import AssetManager
    from .jobs import complete_png
    root = Path(root).resolve()
    path = config.asset_path(asset, root)
    metadata = json.loads(path.with_suffix('.unity.json').read_text(encoding='utf-8'))
    validation = metadata.get('validation')
    if not validation or validation.get('errors') or not complete_png(Path(preview)):
        raise ValueError('Registering a Unity assembly requires validated geometry and a rendered preview')
    recipe_path = path.with_name('assembly.json')
    recipe = json.loads(recipe_path.read_text(encoding='utf-8'))
    config.validate_glb(path)
    document = _read_document(path)
    validate_export_attributes(document)
    validate_node_metadata(document, metadata)
    sources = sorted({obj['asset'] for obj in recipe['objects'] if obj.get('asset')})
    for source in sources:
        config.asset_path(source, root)
    thumbnail = path.with_suffix('.png')
    manager = AssetManager(root)
    asset_id = 'unity-prepared-' + path.parent.name
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    existing = next((entry for entry in manager.read()['assets'] if entry['asset_id']==asset_id),None)
    if existing and existing.get('superseded_by'):
        return existing  # Replaying a saved scene must not unarchive or rewrite its source.
    if (existing and existing['source_file']==asset and complete_png(thumbnail)
            and existing.get('validated_glb_sha256') in {None,digest}):
        if not existing.get('validated_glb_sha256'):
            existing = {**existing,'validated_glb_sha256':digest}
            manager.register(existing)
            write_json(path.with_suffix('.asset.json'),{**existing,'preview':existing['preview_image'],'source':'blender'})
        return existing
    shutil.copy2(preview, thumbnail)
    entry = {'asset_id': asset_id, 'validated_glb_sha256':digest,
        'name': metadata['name'], 'category': 'Assembly',
        'description': 'Reusable prepared assembly; original materials, editable component recipe and moving pivots retained.',
        'tags': ['unity-prepared', 'reusable', 'assembly'], 'source_file': asset,
        'object_name': path.stem,
        'dimensions': [high-low for low,high in zip(*metadata['bounds'])],
        'default_material': 'original', 'available_parameters': ['location','rotation','scale'],
        'attachment_points': {}, 'pivot': [0,0,0],
        'animation_support': ['transform','named_nodes'] + (['rig'] if metadata['rigs'] else []),
        'preview_image': thumbnail.relative_to(root).as_posix(), 'version': 1,
        'assembly_recipe': recipe_path.relative_to(root).as_posix(),
        'reuse_key': 'unity-prepared:' + path.parent.name, 'reuse_sources': sources}
    manager.register(entry)
    write_json(path.with_suffix('.asset.json'), {**entry, 'preview':entry['preview_image'], 'source':'blender'})
    return entry


def register_scene_assets(packet, root, output, mode):
    registered = set()
    for index, shot in enumerate(packet['shots']):
        preview = (Path(output) / 'review' / f'shot_{index+1:02d}_0.50.png' if mode == 'preview'
                   else Path(output) / 'frames' / f"frame_{shot['start_frame'] + shot['frame_count']//2 + 1:04d}.png")
        for item in shot['objects']:
            asset = item.get('asset') or ''
            if asset in registered or not asset.startswith('generated/unity-prepared/'):
                continue
            metadata = json.loads(config.asset_path(asset, root).with_suffix('.unity.json').read_text(encoding='utf-8'))
            if not metadata.get('validation'):
                continue
            register_reviewed(root, asset, preview)
            registered.add(asset)
    return sorted(registered)


def prepare(requirements, root, work):
    from .asset_manager import AssetManager
    root, work = Path(root).resolve(), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    manager = AssetManager(root)
    registry = {a['asset_id']: a for a in manager.read()['assets']}
    items, result = [], {}
    for requirement in requirements:
        value = requirement.model_dump(mode='json') if hasattr(requirement, 'model_dump') else requirement
        recipe = {key: value.get(key, []) for key in ('objects', 'rigs')}
        sources = sorted({obj['asset'] for obj in recipe['objects'] if obj.get('asset')})
        digest = hashlib.sha256(json.dumps({'revision': 2, 'recipe': recipe,
            'sources': [(name, hashlib.sha256(config.asset_path(name, root).read_bytes()).hexdigest())
                        for name in sources]}, sort_keys=True).encode()).hexdigest()[:24]
        path = root / 'generated/unity-prepared' / digest / 'assembly.glb'
        # Only new recipe lookups follow a reviewed replacement. Explicit saved
        # scene paths still resolve to their original GLB and calibration.
        old = registry.get('unity-prepared-' + digest, {})
        replacement = registry.get(old.get('superseded_by'))
        if replacement and replacement.get('category') == 'Assembly':
            candidate = manager.path(replacement['source_file'])
            if candidate.is_file() and candidate.with_suffix('.unity.json').is_file():
                path = candidate
        result[value['id']] = {'id': value['id'], 'name': value['label'],
                               'asset': path.relative_to(root).as_posix(), 'path': path}
        if path.is_file() and path.with_suffix('.unity.json').is_file():
            config.validate_glb(path)
            metadata = json.loads(path.with_suffix('.unity.json').read_text(encoding='utf-8'))
            try:
                validate_node_metadata(_read_document(path), metadata)
                valid_names = True
            except UnityNodeMetadataError:
                valid_names = False
            if (metadata.get('spatial_version',0) < 2 or 'rig_geometry' not in metadata
                    or 'node_aliases' not in metadata or not valid_names):
                items.append({**recipe, 'name': value['label'], 'output': str(path), 'metadata_only': True})
        else:
            items.append({**recipe, 'name': value['label'], 'output': str(path),
                          'calibration': str(work / ('rig-calibration-' + digest + '.glb'))})
    if items:
        _run_bakes(items, root, work)
    for item in result.values():
        config.validate_glb(item['path'])
        item.update(json.loads(item['path'].with_suffix('.unity.json').read_text(encoding='utf-8')))
        validate_node_metadata(_read_document(item['path']), item)
        item.pop('path')
    write_json(work / 'unity-asset-catalog.json', result)
    return result
