"""Verify generic assembly actions through the production Blender renderer."""
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

from codex_blender.config import assets_dir,ROOT
from codex_blender.models import SceneSpec,Shot
from codex_blender.asset_preparation import check_scene_assets


def main():
    root=assets_dir()
    registry=json.loads((root/'asset_registry.json').read_text(encoding='utf-8'))
    ids=('universal-examples-table','universal-examples-washing_machine','universal-examples-small_house')
    shots=[];sources=set()
    for index,asset_id in enumerate(ids):
        entry=next(a for a in registry['assets'] if a['asset_id']==asset_id)
        recipe=json.loads((root/entry['assembly_recipe']).read_text(encoding='utf-8'))
        objects=recipe['objects']
        assembly=next(o['name'] for o in objects if o['kind']=='empty' and o.get('parent') is None)
        sources.update(o['asset'] for o in objects if o['kind']=='model')
        motion={'root':assembly,'layout':'radial','distance':.55,'stagger':.2}
        shots.append(Shot(title=entry['name'],start=index*3,end=(index+1)*3,
            setting='Existing library assembly',actions=['Separate components, hold, reassemble'],
            ground=False,objects=objects,rigs=recipe['rigs'],background='#EFE5DF',
            camera={'location':[4,-7,3.2],'target':[0,0,.8],'projection':'orthographic','auto_fit':True},
            assembly_motions=[{**motion,'mode':'explode','start':.2,'end':1.1},
                              {**motion,'mode':'assemble','start':1.6,'end':2.7}]))
    spec=SceneSpec(title='Generic assembly motions',duration=9,fps=6,width=256,height=456,
                   samples=4,shots=shots,speech_enabled=False)
    check_scene_assets(spec,root)
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    hashes={name:digest(root/name) for name in sources}
    output=ROOT/'outputs/assembly-motion-qa'/hashlib.sha256(spec.model_dump_json().encode()).hexdigest()[:12]
    output.mkdir(parents=True,exist_ok=True)
    scene_file=output/'scene.json';scene_file.write_text(spec.model_dump_json(indent=2),encoding='utf-8')
    from codex_blender import render_scene,audio
    render_scene.run(scene_file,root,'video')
    audio.encode_video(output,spec.model_dump(mode='json'),root)
    import bpy
    from PIL import Image,ImageDraw
    sheet=Image.new('RGB',(256*3,456*len(shots)))
    results=[]
    for index,shot in enumerate(shots):
        scene=bpy.data.scenes[f'S{index+1:02d}_'+shot.title]
        def evaluated(frame):
            scene.frame_set(frame);bpy.context.view_layer.update()
            return {o.name:tuple(v for row in o.matrix_world for v in row) for o in scene.objects if o.type=='MESH'}
        bpy.context.window.scene=scene
        final_first=evaluated(18);evaluated(9);final_again=evaluated(18);initial=evaluated(1)
        assert final_first==final_again,'Frame seeking changed motion'
        assert all(max(abs(a-b) for a,b in zip(initial[name],matrix))<1e-5 for name,matrix in final_again.items())
        frames=[output/'frames'/f'frame_{index*18+frame:04d}.png' for frame in (1,9,18)]
        assert digest(frames[0])!=digest(frames[1]),'No visible explosion'
        for column,file in enumerate(frames):
            with Image.open(file) as frame:sheet.paste(frame,(column*256,index*456))
        results.append({'assembly':shot.title,'parts':len(shot.objects),'restored':True,'frame_seek_stable':True})
    for name,value in hashes.items():assert digest(root/name)==value,'Source geometry changed'
    sheet.save(output/'contact-sheet.png')
    bpy.ops.wm.save_as_mainfile(filepath=str(output/'scene.blend'))
    report={'results':results,'source_models_unchanged':True,'frames':54,'video':str(output/'video.mp4')}
    (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2),flush=True)
    # Release Cycles render sessions before the embedded bpy runtime shuts down.
    bpy.ops.wm.read_factory_settings(use_empty=True)


if __name__=='__main__':main()
