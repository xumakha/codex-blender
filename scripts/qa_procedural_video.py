"""Offline end-to-end motion/voice-mix QA using the real multi-shot renderer and FFmpeg."""
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

from codex_blender.asset_manager import AssetManager
from codex_blender.asset_preparation import check_scene_assets
from codex_blender.models import Object,SceneSpec,Shot
from codex_blender import render_scene,audio


def fixture(path,manager):
    # Reuse an existing standard-voice preview; no network/account/token consumption.
    import imageio_ffmpeg
    candidates=[p for p in sorted((manager.root/'voices').glob('preview-edge-*.mp3')) if p.stat().st_size>0]
    if not candidates:raise ValueError('No cached Edge speech preview. Use Nghe thử giọng once before running this audio integration check.')
    source=candidates[0]
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-y','-i',str(source),'-t','6','-ar','24000','-ac','1',str(path)],
                   check=True,timeout=30,capture_output=True)
    if not path.is_file() or path.stat().st_size<100:raise ValueError('Speech fixture conversion failed')
    return source.name


def main():
    manager=AssetManager();pack=manager.root/'procedural-v1'
    output=Path('outputs/procedural-motion-qa').resolve();output.mkdir(parents=True,exist_ok=True)
    names=['table','handcart','washing_machine','small_house','windmill','inventor']
    motions={'table':('leg_-0.8_-0.35','location',(-1.3,-.7,.5)),
             'handcart':('wheel_1','rotation',(90,160,0)),
             'washing_machine':('door_group','rotation',(0,0,-65)),
             'small_house':('door','rotation',(0,0,-65)),
             'windmill':('rotor','rotation',(0,160,0))}
    shots=[]
    for index,name in enumerate(names):
        recipe=json.loads((pack/('inventor-rig.recipe.json' if name=='inventor' else 'examples-'+name+'.recipe.json')).read_text(encoding='utf-8'))
        objects=[Object.model_validate(o) for o in recipe['objects']]
        rigs=recipe['rigs']
        if name in motions:
            moving,property,value=motions[name];part=next(o for o in objects if o.name==moving)
            values=part.model_dump(mode='json')
            values['keyframes']=[{'time':0,property:getattr(part,property)},{'time':1,property:value}]
            part=Object.model_validate(values)
            objects=[part if o.name==moving else o for o in objects]
        else:
            for rig in rigs:
                for bone in rig['bones']:
                    if bone['name'].startswith(('upper_leg','upper_arm')):
                        sign=1 if bone['name'].endswith('L') else -1
                        bone['keyframes']=[{'time':t,'rotation':[sign*35*math.sin(t*math.tau),0,0]} for t in (0,.25,.5,.75,1)]
        shots.append(Shot(title=name,start=index,end=index+1,setting='Reusable procedural assembly',
            actions=['Demonstrate independent component motion'],objects=objects,rigs=rigs,ground=False,
            camera={'projection':'orthographic','auto_fit':True,'ortho_scale':4.8,'location':[4,-7,3.4],'target':[0,0,1]},background='#EFE5DF'))
    spec=SceneSpec(title='Procedural motion and spoken audio QA',duration=6,fps=12,width=256,height=456,
        samples=8,shots=shots,voice_audio='voice-fixture.wav',speech_enabled=False,music_style='none')
    check_scene_assets(spec,manager.root)
    signature=hashlib.sha256(spec.model_dump_json().encode()).hexdigest()[:12]
    folder=output/signature;folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        assets=Path(temporary)
        for relative in {o.asset for shot in shots for o in shot.objects if o.asset}:
            destination=assets/relative;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(manager.path(relative),destination)
        speech_source=fixture(assets/'voice-fixture.wav',manager)
        scene_file=folder/'scene.json';scene_file.write_text(spec.model_dump_json(indent=2),encoding='utf-8')
        render_scene.run(scene_file,assets,'video')
        audio.encode_video(folder,spec.model_dump(mode='json'),assets)
    frames=sorted((folder/'frames').glob('frame_*.png'))
    assert len(frames)==72,len(frames)
    motion={}
    for index,name in enumerate(names):
        first=folder/'frames'/f'frame_{index*12+1:04d}.png'
        middle=folder/'frames'/f'frame_{index*12+7:04d}.png'
        changed=hashlib.sha256(first.read_bytes()).digest()!=hashlib.sha256(middle.read_bytes()).digest()
        assert changed,'No visible motion in '+name
        motion[name]=changed
        shutil.copy2(middle,folder/(name+'-motion.png'))
    import imageio_ffmpeg
    probe=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-i',str(folder/'video.mp4')],capture_output=True,text=True)
    assert 'Audio: aac' in probe.stderr,'Spoken audio stream missing'
    assert (folder/'video.mp4').stat().st_size>1000
    report={'video':str(folder/'video.mp4'),'blend':str(folder/'scene.blend'),'frames':len(frames),'duration':6,
        'motion':motion,'spoken_audio':'Cached Edge speech preview mixed as uploaded voice; AAC verified','speech_source':speech_source,
        'online_ai_calls':0,'errors':[]}
    (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
