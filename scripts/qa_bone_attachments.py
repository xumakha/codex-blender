"""Exercise grip pivot inheritance through the production scene builder and renderer."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from codex_blender.models import SceneSpec
from codex_blender.config import ROOT
from codex_blender.render_scene import build_scene
import bpy
spec = SceneSpec(duration=1, fps=2, width=128, height=128, samples=1, ground=False,
    objects=[{'name':'root','kind':'empty','location':[0,0,0]},
             {'name':'pivot','kind':'empty','parent':'root','location':[1,0,0]},
             {'name':'wing','kind':'cube','parent':'pivot','location':[0.5,0,0], 'scale':[1,.2,.2]}],
    rigs=[{'name':'rig','root':'root','bones':[{'name':'grip','head':[0,0,0],
        'tail':[0,0,1],'attachments':['pivot'],
        'keyframes':[{'time':1,'rotation':[0,90,0]}]}]}])
scene = build_scene(spec.model_dump(mode='json'), ROOT/'assets', 'attachment-qa', 3)
def point(frame):
    scene.frame_set(frame)
    bpy.context.view_layer.update()
    return bpy.data.objects['pivot'].matrix_world.translation.copy()
a=point(1); b=point(3)
wing = bpy.data.objects['wing'].matrix_world.translation.copy()
assert abs(wing.y-1.5)<1e-5, wing
c=point(1)
assert (a-c).length < 1e-5, (a,c)
assert abs(a.x-1)<1e-5 and abs(b.y-1)<1e-5 and abs(b.x)<1e-5, (a,b)
out=ROOT/'outputs/bone-attachment-qa'; out.mkdir(parents=True,exist_ok=True)
for frame in (1,3):
    scene.frame_set(frame)
    scene.render.filepath=str(out/f'frame-{frame}.png')
    bpy.ops.render.render(write_still=True)
print('PASS: pivot follows grip, child follows pivot, frame seeking stable')

