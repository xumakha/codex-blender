"""Round-trip generic blueprints through the real Studio component importer."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import bpy
from mathutils import Vector
from codex_blender.asset_manager import AssetManager
from codex_blender.assembly_export import export_recipe
from codex_blender.object_builder import build
from codex_blender.procedural_examples import examples
from codex_blender.scene_builder import bounds
from codex_blender import render_scene as renderer


def main():
    output=Path('outputs/editable-assembly-qa');output.mkdir(parents=True,exist_ok=True)
    report={'examples':{},'errors':[]}
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        root=Path(temporary).resolve();manager=AssetManager(root)
        for name,blueprint in examples().items():
            bpy.ops.wm.read_factory_settings(use_empty=True)
            source=build(blueprint,manager)
            lo,hi=bounds([source,*source.children_recursive]);expected=[list(lo),list(hi)]
            recipe=export_recipe(source,root/(name+'.json'),root,manager)
            if name=='table':
                # Repeated leg geometry must share one GLB, not four files.
                legs=[o['asset'] for o in recipe['objects'] if o['name'].startswith('leg_')]
                assert len(legs)==4 and len(set(legs))==1,legs
            bpy.ops.wm.read_factory_settings(use_empty=True)
            authored={data['name']:renderer.add_object(data,root,None) for data in recipe['objects']}
            for data in recipe['objects']:
                if data['parent']:authored[data['name']].parent=authored[data['parent']]
            lo,hi=bounds([o for obj in authored.values() for o in [obj,*obj.children_recursive]])
            actual=[list(lo),list(hi)]
            delta=max(abs(a-b) for row_a,row_b in zip(expected,actual) for a,b in zip(row_a,row_b))
            assert delta<.005,(name,expected,actual,delta)
            for moving in recipe['movable_parts']:
                obj=authored[moving]
                assert obj.parent is not None
                base=obj.matrix_world.copy();point=base@Vector((.2,0,0))
                obj.rotation_euler.z+=.4;bpy.context.view_layer.update()
                assert (point-obj.matrix_world@Vector((.2,0,0))).length>.001,moving
            report['examples'][name]={'parts':len(recipe['objects']),'unique_components':len(recipe['component_assets']),
                                      'movable_parts':recipe['movable_parts'],'max_bounds_error':delta}
        # Imported prototypes must resize, recolor and retain pivots on round-trip too.
        sample=next(root.glob('generated/shared-components/*.glb'))
        from codex_blender.asset_manager import FIELDS
        entry={key:None for key in FIELDS}
        entry.update(asset_id='test-prototype',name='Prototype',category='test',description='Test',tags=[],
                     source_file=sample.relative_to(root).as_posix(),dimensions=[1,1,1],version=1)
        manager.register(entry)
        blueprint={'name':'Reuse','parts':[{'name':'part','asset_id':'test-prototype','kind':'cube',
                    'parameters':{'width':2,'depth':3,'height':4,'color':'#FF0000','material':'original'},'pivot':[-.5,0,0]}]}
        bpy.ops.wm.read_factory_settings(use_empty=True);source=build(blueprint,manager)
        lo,hi=bounds([source,*source.children_recursive]);expected=[list(lo),list(hi)]
        recipe=export_recipe(source,root/'reuse.json',root,manager)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        authored={d['name']:renderer.add_object(d,root,None) for d in recipe['objects']}
        for d in recipe['objects']:
            if d['parent']:authored[d['name']].parent=authored[d['parent']]
        lo,hi=bounds([o for obj in authored.values() for o in [obj,*obj.children_recursive]])
        assert max(abs(a-b) for x,y in zip(expected,[list(lo),list(hi)]) for a,b in zip(x,y))<.005
        target=authored['part'];manager.resize(target,(2,3,4));bpy.context.view_layer.update()
        first=tuple(target.scale);manager.resize(target,(2,3,4));bpy.context.view_layer.update()
        assert max(abs(a-b) for a,b in zip(first,target.scale))<1e-6
        report['imported_override_and_resize']='passed'
        from codex_blender.models import Object
        shared=sample.relative_to(root).as_posix()
        a=renderer.add_object(Object(name='red',kind='model',asset=shared,recolor='#FF0000').model_dump(mode='json'),root,None)
        b=renderer.add_object(Object(name='blue',kind='model',asset=shared,recolor='#0000FF').model_dump(mode='json'),root,None)
        c=renderer.add_object(Object(name='red2',kind='model',asset=shared,recolor='#FF0000').model_dump(mode='json'),root,None)
        ma=next(o for o in a.children_recursive if o.type=='MESH')
        mb=next(o for o in b.children_recursive if o.type=='MESH')
        mc=next(o for o in c.children_recursive if o.type=='MESH')
        assert ma.data==mb.data==mc.data,'Renderer duplicated identical imported geometry'
        assert ma.material_slots[0].material==mc.material_slots[0].material
        assert ma.material_slots[0].material!=mb.material_slots[0].material
        fade=Object(name='red',kind='model',asset=shared,opacity=1,keyframes=[{'time':1,'opacity':0}]).model_dump(mode='json')
        renderer.animate_opacity([fade],{'red':a},30,31)
        assert ma.material_slots[0].material!=mc.material_slots[0].material,'Opacity animation leaked to another instance'
        report['shared_imports_colors_and_independent_fade']='passed'
        from codex_blender.primitive_generator import create_primitive
        from codex_blender.asset_validation import validate_objects
        bpy.ops.wm.read_factory_settings(use_empty=True)
        ring=create_primitive('ring',width=2,depth=2,height=.2);ring['movable']=True
        sphere=create_primitive('sphere',width=.3,depth=.3,height=.3)
        assert validate_objects([ring,sphere])['intersections']
        assert not validate_objects([ring,sphere],precise_intersections=True)['intersections'],'Sphere in ring hole is not a collision'
        bpy.ops.wm.read_factory_settings(use_empty=True)
        a=create_primitive('cube');a['movable']=True
        b=create_primitive('cube',location=(.7,0,0))
        assert validate_objects([a,b],precise_intersections=True)['intersections'][0]['kind']=='surface_intersection'
        b.location=(0,0,0);b.scale=(.1,.1,.1)
        assert validate_objects([a,b],precise_intersections=True)['intersections'][0]['kind']=='contained_geometry'
        report['precise_clearance_checks']='passed'
    (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
