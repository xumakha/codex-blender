"""Bake existing component recipes once as reusable rigged GLBs for Unity."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import shutil

from . import config
from .jobs import write_json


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
    sources = sorted({obj['asset'] for obj in recipe['objects'] if obj.get('asset')})
    for source in sources:
        config.asset_path(source, root)
    thumbnail = path.with_suffix('.png')
    manager = AssetManager(root)
    asset_id = 'unity-prepared-' + path.parent.name
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    existing = next((entry for entry in manager.read()['assets'] if entry['asset_id']==asset_id),None)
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
    root, work = Path(root).resolve(), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    items, result = [], {}
    for requirement in requirements:
        value = requirement.model_dump(mode='json') if hasattr(requirement, 'model_dump') else requirement
        recipe = {key: value.get(key, []) for key in ('objects', 'rigs')}
        sources = sorted({obj['asset'] for obj in recipe['objects'] if obj.get('asset')})
        digest = hashlib.sha256(json.dumps({'revision': 2, 'recipe': recipe,
            'sources': [(name, hashlib.sha256(config.asset_path(name, root).read_bytes()).hexdigest())
                        for name in sources]}, sort_keys=True).encode()).hexdigest()[:24]
        path = root / 'generated/unity-prepared' / digest / 'assembly.glb'
        result[value['id']] = {'id': value['id'], 'name': value['label'],
                               'asset': path.relative_to(root).as_posix(), 'path': path}
        if path.is_file() and path.with_suffix('.unity.json').is_file():
            config.validate_glb(path)
            metadata = json.loads(path.with_suffix('.unity.json').read_text(encoding='utf-8'))
            if metadata.get('spatial_version',0) < 2 or 'rig_geometry' not in metadata:
                items.append({**recipe, 'name': value['label'], 'output': str(path), 'metadata_only': True})
        else:
            items.append({**recipe, 'name': value['label'], 'output': str(path),
                          'calibration': str(work / ('rig-calibration-' + digest + '.glb'))})
    if items:
        request = work / 'unity-assets-request.json'
        write_json(request, {'source_library': str(root), 'assets': items})
        with (work / 'unity-assets-blender.log').open('a', encoding='utf-8') as log:
            subprocess.run(config.blender_command() + [str(config.ROOT / 'codex_blender/bake_unity_assets.py'),
                '--', str(request)], cwd=config.ROOT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                stdout=log, stderr=log, check=True, timeout=900,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    for item in result.values():
        config.validate_glb(item['path'])
        item.update(json.loads(item['path'].with_suffix('.unity.json').read_text(encoding='utf-8')))
        item.pop('path')
    write_json(work / 'unity-asset-catalog.json', result)
    return result
