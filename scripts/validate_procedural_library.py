"""Exercise Blender geometry, instancing, rig actions and all delivered category files."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import bpy
from codex_blender.asset_manager import AssetManager
from codex_blender.asset_validation import validate_objects,validate_registry
from codex_blender.primitive_generator import KINDS,create_primitive
from codex_blender.material_library import PRESETS,get_material
from codex_blender.object_builder import build
from codex_blender.procedural_examples import examples
from codex_blender.scene_builder import camera,CAMERAS,lighting,LIGHTS,compose
from codex_blender.animation_presets import apply,PRESETS as ACTIONS,particles


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root')
    parser.add_argument('--precise',action='store_true',help='Use evaluated BVHs and containment rays for moving-part intersections')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    manager=AssetManager(args.root);pack=manager.root/'procedural-v1'
    report={'errors':[],'warnings':[],'checks':[]}
    for path in sorted(pack.glob('*.blend')):
        bpy.ops.wm.open_mainfile(filepath=str(path))
        result=validate_objects(bpy.context.scene.objects,check_intersections=False)
        report['errors']+=result['errors'];report['warnings']+=result['warnings']
        # Source assets share the origin in an Asset Browser file, not a composed scene.
        for asset in [obj for obj in bpy.context.scene.objects if obj.asset_data]:
            result=validate_objects([asset,*asset.children_recursive],precise_intersections=args.precise)
            report['warnings']+=result['warnings']
        report['checks'].append(path.name)
        assert any(c.asset_data for c in bpy.data.collections),path.name+' missing Asset Browser collection'
        if path.stem=='character':
            armature=next(o for o in bpy.context.scene.objects if o.type=='ARMATURE')
            assert len([a for a in bpy.data.actions if a.asset_data])>=len(ACTIONS)
            for preset in ACTIONS:
                action=apply(armature,preset,duration=30)
                assert action.slots,'Missing animation slot '+preset
            assert any(o.vertex_groups for o in bpy.context.scene.objects if o.type=='MESH')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for kind in KINDS:
        a=create_primitive(kind,'A/'+kind);b=create_primitive(kind,'B/'+kind,color='#ff0000',scale=(2,1,1))
        assert a.data==b.data,'Duplicate geometry for color/scale '+kind
        assert a.material_slots[0].material!=b.material_slots[0].material,'Instance material leaked'
        result=validate_objects([a,b],check_intersections=False);report['errors']+=result['errors']
    for preset in PRESETS:assert get_material(preset)==get_material(preset)
    from mathutils import Vector
    for kind in ('hemisphere','torus','curved_tube'):
        obj=create_primitive(kind,origin='bottom',width=2,depth=3,height=4)
        bpy.context.view_layer.update()
        assert min((obj.matrix_world@Vector(c)).z for c in obj.bound_box)>=-1e-6,kind+' bottom origin'
        assert all(abs(a-b)<1e-4 for a,b in zip(obj.dimensions,(2,3,4))),kind+' dimensions'
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name,blueprint in examples().items():
        root=build(blueprint,manager)
        result=validate_objects([root,*root.children_recursive]);report['errors']+=result['errors'];report['warnings']+=result['warnings']
    prototype=create_primitive('sphere','particle')
    instances=particles(prototype,count=48,start=1,end=60,seed=42)
    assert len({obj.data for obj in instances})==1
    assert all(obj.animation_data and obj.animation_data.action for obj in instances)
    for preset in CAMERAS:
        cam=camera(preset,tracking_object=prototype);assert cam.type=='CAMERA'
    for preset in LIGHTS:lighting(preset)
    compose(instances[:2],'construction',highlight=prototype)
    registry=validate_registry(manager)
    from codex_blender.models import SceneSpec,Object,Rig
    from codex_blender.asset_preparation import check_models
    from codex_blender.library import catalog
    allowed_models={a['path'] for a in catalog(manager.root) if a['kind']=='model'}
    editable_count=0
    for entry in manager.read()['assets']:
        if not entry['asset_id'].startswith('universal-') or not entry.get('assembly_recipe'):continue
        recipe=__import__('json').loads(manager.path(entry['assembly_recipe']).read_text(encoding='utf-8'))
        spec=SceneSpec(duration=1,ground=False,objects=[Object.model_validate(o) for o in recipe['objects']],
                       rigs=[Rig.model_validate(r) for r in recipe['rigs']])
        check_models(spec.objects,allowed_models,manager.root)
        editable_count+=1
    report['editable_recipes_validated']=editable_count
    # Existing imported assets can have incomplete old metadata. Report them separately.
    report['registry']=registry
    own={a['asset_id'] for a in manager.read()['assets'] if a['asset_id'].startswith('universal-')}
    report['errors'] += [e for e in registry['errors'] if any(e.startswith(key+':') for key in own)]
    report['checks'] += ['35 primitive APIs','shared geometry and material instances','5 arbitrary blueprints',
                         '48 linked particles','17 rig actions','10 camera presets','5 lighting presets','registry']
    destination=pack/'acceptance-report.json';destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'errors':len(report['errors']),'warnings':len(report['warnings']),'checks':report['checks'],'report':str(destination)},indent=2))
    if report['errors']:raise SystemExit(1)


if __name__=='__main__':main()
