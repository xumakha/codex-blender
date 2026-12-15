"""Explicit maintenance only. Bake and preview, inspect the PNGs, then --register."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codex_blender import config, unity_assets, unity_backend, unity_sync
from codex_blender.asset_manager import AssetManager
from codex_blender.jobs import write_json, complete_png
from codex_blender.models import Camera, Object, Shot, SceneSpec
from codex_blender.standard_sets import PACKS, ROOT, asset, version
from scripts.standard_set_recipes import Recipe, TOY

PREVIEW = config.OUTPUTS / 'standard-sets-preview'


def bake(root, keys, work):
    sources = {row['source_file'] for row in AssetManager(root).read()['assets']}
    pending = []
    for key in keys:
        objects, _ = Recipe(key).build()
        for obj in objects:
            if obj['asset']:
                if obj['asset'] not in sources:
                    raise ValueError('Unregistered source '+obj['asset'])
                config.validate_glb(config.asset_path(obj['asset'],root))
        path = root / asset(key)
        if path.exists():
            if json.loads(path.with_name('assembly.json').read_text(encoding='utf8'))['objects'] == objects:
                continue
            if asset(key) in sources:
                raise ValueError('Version the changed set before replacing a registered assembly')
        pending.append(dict(name='Standard '+key, objects=objects, rigs=[], output=str(path)))
    if pending:
        unity_assets._run_bakes(pending, root, work)


def portrait(keys, *, character=False):
    from codex_blender.models import VideoPlan
    from codex_blender.studio import Draft
    from codex_blender.unity_planner import UnityLayouts, build_scene
    plan = VideoPlan(title='Stage check', style='Warm', duration=len(keys), width=720, height=1280,
        shots=[dict(title=k, start=i, end=i+1, setting=k, actions=[], animate=False,
                    standard_set=k, location_id=k) for i,k in enumerate(keys)])
    catalog = {'actor': {'asset': TOY+'inventor-smile.glb',
               'bounds': [[-.496,-.365,0],[.496,.365,1.902]]}}
    catalog['motor'] = {'asset': TOY+'electric-motor.glb',
                        'bounds': [[-.78,-.475,0],[.78,.475,1.195]]}
    layouts = UnityLayouts(shots=[dict(shot_index=i, background='#FFFFFF', ambient=.5,
        lights=[], camera={}, framing=dict(shot='medium', subjects=['Lead'], side='front'),
        placements=[dict(name='Lead', requirement='motor' if keys[i]=='workshop' and not character else 'actor',
                         on_stage=True, scale=((.38 if keys[i]=='workshop' and not character else 1.7/1.902),)*3)])
        for i in range(len(keys))])
    return build_scene(layouts, plan, catalog, Draft(renderer='unity'))


def landscape(keys):
    shots = []
    for i,key in enumerate(keys):
        _, meta = Recipe(key).build()
        wide = {'street': (1.6,-12,2.65), 'park': (2,-10,2.3), 'room': (1.4,-8,2.5),
                'workshop': (.85,-4.4,1.52), 'studio': (2.3,-8,2.5)}
        motor = key == 'workshop'
        shots.append(Shot(title=key, start=i, end=i+1, setting=key, actions=[], animate=False,
            ground=False, **meta.look.model_dump(), camera=Camera(location=wide[key],
            target=(0,0,1.85 if key=='street' else .39 if motor else 1.15), lens=45, subjects=['Lead']),
            objects=[Object(name=ROOT, kind='model', asset=asset(key), location=(0,0,0)),
                     Object(name='Lead', kind='model', asset=TOY+('electric-motor.glb' if motor else 'inventor-smile.glb'),
                            location=(0,0,0), scale=((.38 if motor else 1.7/1.902),)*3)]))
    return SceneSpec(renderer='unity', width=768, height=480, duration=len(keys), shots=shots)


def valley_preview(keys, vertical, root, work):
    from codex_blender.models import VideoPlan
    from codex_blender.studio import Draft
    from codex_blender.unity_planner import UnityLayouts, build_scene
    # Share faceted rock and cap profiles across the three peaks.
    profile = dict(revolve=dict(profile=[(0,-1),(1,-1),(.66,-.45),(.34,.38),
                                         (.14,.82),(0,1)], segments=9))
    cap = dict(revolve=dict(profile=[(0,-1),(1,-1),(.83,-.55),(.46,.32),(0,1.08)], segments=9))
    parts = []
    for i, (x,y,r,h) in enumerate([(0,0,5,10.5),(-3,1,3.2,6.4),(2.6,.6,3.4,7.8)]):
        for layer, fraction, color in [('stone',1,'#786B67'), ('snow',.24,'#FFF4DF'),
                                       ('grass',.43,'#678B50')]:
            z = h*fraction/2
            if layer == 'snow':
                z += h*(1-fraction)
            width = r*({'stone':1, 'snow':.31, 'grass':1.22}[layer])
            parts.append(Object(name=f'{layer}_{i}', kind='mesh',
                mesh=cap if layer == 'snow' else profile, color=color,
                metallic=0, roughness=.92, rotation=(0,0,i*37),
                location=(x,y,z), scale=(width,width,h*fraction/2)).model_dump(mode='json'))
    catalog = unity_assets.prepare([dict(id='peak', label='Snowcapped mountain range', objects=parts)], root, work)
    catalog['actor'] = dict(asset=TOY+'inventor-smile.glb', bounds=[[-.496,-.365,0],[.496,.365,1.902]])
    plan = VideoPlan(title='Valley', style='Warm', duration=len(keys),
        width=540 if vertical else 960, height=960 if vertical else 540,
        shots=[dict(title=k, start=i, end=i+1, setting='Valley', setting_type='outdoor',
                    standard_set='none' if k=='auto-ground' else k, actions=[], animate=False)
               for i,k in enumerate(keys)])
    layouts = UnityLayouts(shots=[dict(shot_index=i, background='#FFFFFF', ambient=.5, lights=[],
        camera=dict(location=(0,-24,4) if vertical else (0,-27,5), target=(0,0,4.1),
                    subjects=['Guide','Peak'], lens=31 if vertical else 36),
        placements=[dict(name='Peak', requirement='peak', location=(.6,2,0), scale=(1,1,1)),
                    dict(name='Guide', requirement='actor', location=(-2,-10 if vertical else -6,0))])
        for i in range(len(keys))])
    return build_scene(layouts, plan, catalog, Draft(renderer='unity'))


def preview(root, keys, work, vertical=False, *, character=False):
    project = unity_backend.project_directory()
    valleys = [key for key in keys if key in ('countryside','auto-ground')]
    if valleys and len(valleys) != len(keys):
        preview(root, valleys, work, vertical)
        keys = [key for key in keys if key not in valleys]
        valleys = []
    spec = (valley_preview(keys, vertical, root, work) if valleys else
            portrait(keys, character=character) if vertical else landscape(keys))
    # Sync only the models used in this review. Keep all sync bookkeeping outside studio-data.
    for relative in {obj.asset for shot in spec.shots for obj in shot.objects}:
        src = config.asset_path(relative, root)
        dest = project / unity_sync.ASSET_FOLDER / relative
        if not dest.exists() or unity_sync._digest(dest) != unity_sync._digest(src):
            if dest.exists() and relative.startswith(TOY):
                raise ValueError('Conflicting source model in Unity library')
            unity_sync._copy(src, dest, unity_sync._stamp(src))
    saved = config.DATA
    write_json(Path(work)/'unity-sync.json', dict(project_directory=str(project), enabled=False))
    out = config.OUTPUTS / uuid.uuid4().hex
    out.mkdir()
    print(out, flush=True)
    try:
        config.DATA = Path(work)
        unity_backend.render(out, spec, root, 'preview', lambda **kw: None)
        PREVIEW.mkdir(exist_ok=True)
        for i,key in enumerate(keys):
            suffix = '-character' if character else '-portrait' if vertical else ''
            image = PREVIEW/(key+suffix+'.png')
            shutil.copy2(out/'review'/f'shot_{i+1:02d}_0.50.png', image)
            write_json((root/asset(key)).with_name(image.stem+'.review.json'), evidence(root,key,image))
    finally:
        config.DATA = saved
        for parent in (config.OUTPUTS, project/'FrameStudioJobs', project/'Assets/FrameStudio/Scenes'):
            folder = parent/out.name
            if folder.exists() and folder.resolve().parent == parent.resolve():
                shutil.rmtree(folder)
        (project/'Assets/FrameStudio/Scenes'/(out.name+'.meta')).unlink(missing_ok=True)


def evidence(root, key, image):
    path = root/asset(key)
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
            (path, path.with_suffix('.unity.json'), path.with_name('assembly.json'), image)}


def validate(root, key):
    path = config.asset_path(asset(key), root)
    config.validate_glb(path)
    doc = unity_assets._read_document(path)
    data = json.loads(path.with_suffix('.unity.json').read_text(encoding='utf8'))
    unity_assets.validate_node_metadata(doc, data)
    objects, meta = Recipe(key).build()
    if (data['validation']['errors'] or not doc.get('materials') or doc.get('animations')
            or json.loads(path.with_name('assembly.json').read_text(encoding='utf8')) != dict(objects=objects,rigs=[])
            or set(data['nodes']) != {n for nodes in meta.layers.values() for n in nodes}):
        raise ValueError('Invalid baked set '+key)
    stage = meta.stage
    limits = [stage.centre[i]+sign*stage.size[i]/2 for sign in (-1,1) for i in (0,1)]
    faces = data['spatial'][stage.surface]['support_surfaces']
    if not any(abs(f['z']-stage.support_height)<.001 and all(
            a <= b if i<2 else a >= b for i,(a,b) in enumerate(zip(f['xy_bounds'], limits))) for f in faces):
        raise ValueError('Unsupported stage '+key)
    for name, node in data['spatial'].items():
        lo, hi = node['bounds']
        if (name != stage.surface and hi[2] > stage.support_height+.001
                and lo[2] < stage.support_height+stage.size[2]
                and all(lo[i]<limits[i+2] and hi[i]>limits[i] for i in (0,1))):
            raise ValueError('Stage obstructed by '+name)
    return data, meta, sorted({obj['asset'] for obj in objects if obj['asset']})


def register(root, key):
    data, meta, sources = validate(root,key)
    path = root/asset(key)
    for source in sources:
        config.asset_path(source,root)
    for suffix in ('-portrait',''):
        image = PREVIEW/(key+suffix+'.png')
        record = path.with_name(image.stem+'.review.json')
        if not complete_png(image) or json.loads(record.read_text()) != evidence(root,key,image):
            raise ValueError('Re-render changed assembly before registration')
    thumbnail = path.with_suffix('.png')
    shutil.copy2(image,thumbnail)
    entry = dict(asset_id=f'standard-set-{key}-v{version(key)}', name=data['name'], category='Environment',
        description='Reusable empty stage with fixed scenery, support, camera zones and warm lighting.',
        tags=['standard-set',key,'unity'], source_file=asset(key), object_name='assembly',
        dimensions=[b-a for a,b in zip(*data['bounds'])], default_material='original',
        available_parameters=['location','rotation'], attachment_points={}, pivot=[0,0,0],
        animation_support=[], preview_image=thumbnail.relative_to(root).as_posix(), version=version(key),
        assembly_recipe=path.with_name('assembly.json').relative_to(root).as_posix(),
        reuse_sources=sources, standard_set=meta.model_dump(mode='json'),
        validated_glb_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    manager = AssetManager(root)
    manager.register(entry)
    write_json(path.with_suffix('.asset.json'), {**entry,'preview':entry['preview_image'],'source':'blender'})
    # Keep superseded versions addressable by saved paths, out of the current set menu.
    for old in manager.read()['assets']:
        if (old.get('standard_set', {}).get('set_id') == key and old['version'] < entry['version']
                and old['asset_id'] == f"standard-set-{key}-v{old['version']}"):
            old.pop('standard_set')
            old.update(internal=True, superseded_by=entry['asset_id'], tags=['archived-set',key])
            manager.register(old)
            write_json(manager.path(old['source_file']).with_suffix('.asset.json'),
                       {**old,'preview':old['preview_image'],'source':'blender'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--register', action='store_true', help='Register after inspecting both views')
    parser.add_argument('--sets', nargs='+', choices=PACKS, default=PACKS)
    args = parser.parse_args()
    root = config.assets_dir()
    if args.register:
        for key in args.sets:
            register(root,key)
    else:
        with tempfile.TemporaryDirectory() as work:
            bake(root,args.sets,work)
            for key in args.sets:
                validate(root,key)
            preview(root,args.sets,work)
            preview(root,args.sets,work,vertical=True)
            if 'workshop' in args.sets:
                preview(root,['workshop'],work,vertical=True,character=True)
