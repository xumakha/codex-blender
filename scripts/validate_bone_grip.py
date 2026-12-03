"""Actual Blender rest-space bone attachments, movement, and GLB round-trip probe."""
import json
import math
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'codex_blender')]


def main():
    import bpy
    from codex_blender.models import Object,Rig,validate_rigs
    import render_scene as renderer
    from rigging import build_rigs
    objects=[Object(name='root',kind='empty',location=(0,0,0)),
             Object(name='grip',kind='empty',parent='root',location=(0,0,1)),
             Object(name='prop',kind='cube',parent='grip',location=(.3,0,0),scale=(.1,.1,.1))]
    rig=Rig(name='armature',root='root',bones=[{'name':'hand','head':[0,0,0],'tail':[0,0,1],
        'attachments':['grip'],'keyframes':[{'time':1,'rotation':[0,45,0]}]}])
    validate_rigs([rig],objects,1)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    authored={obj.name:renderer.add_object(obj.model_dump(mode='json'),ROOT/'assets',None) for obj in objects}
    for obj in objects:
        if obj.parent:authored[obj.name].parent=authored[obj.parent]
    bpy.context.view_layer.update()
    build_rigs([rig.model_dump(mode='json')],authored,30,31)
    states=[]
    for frame in (1,16,31):
        bpy.context.scene.frame_set(frame);bpy.context.view_layer.update()
        a,b=authored['grip'].matrix_world.translation.copy(),authored['prop'].matrix_world.translation.copy()
        states.append({'frame':frame,'grip':list(a),'prop':list(b),'offset':(a-b).length})
    assert abs(states[0]['grip'][2]-1)<1e-5
    assert max(s['offset'] for s in states)-min(s['offset'] for s in states)<1e-5
    assert math.dist(states[0]['prop'],states[-1]['prop'])>.1
    # Adding an editable pivot must retain an existing bone attachment and
    # preserve the rest world pose without touching shared source geometry.
    from codex_blender.blender_utilities import create_pivot
    bpy.context.scene.frame_set(1);bpy.context.view_layer.update()
    before=authored['grip'].matrix_world.copy()
    pivot=create_pivot(authored['grip'],before.translation,'extra_pivot')
    bpy.context.view_layer.update()
    assert pivot.parent_type=='BONE' and pivot.parent_bone=='hand'
    assert authored['grip'].parent is pivot and authored['grip'].parent_type=='OBJECT'
    assert max(abs(a-b) for row_a,row_b in zip(before,authored['grip'].matrix_world)
               for a,b in zip(row_a,row_b))<1e-5
    output=ROOT/'studio-data/validation/bone-grip';output.mkdir(parents=True,exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=str(output/'grip.glb'),export_format='GLB',export_animations=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(output/'grip.glb'))
    assert bpy.data.objects.get('prop') is not None
    assert bpy.data.objects['prop'].parent is not None
    (output/'report.json').write_text(json.dumps({'blender':bpy.app.version_string,'states':states,
        'glb_reimport':'prop hierarchy retained; sampled transforms checked before export',
        'continuous_collision_validation':'NOT_TESTED'},indent=2),encoding='utf-8')
    print('BONE_GRIP_PASS',output,flush=True)


if __name__=='__main__':main()
