"""Render controlled before/after acceptance fixtures through the real renderer.

These ten subjects are TEST DATA, never runtime topic branches. Baselines are
deliberately deficient fixtures, not claims about an earlier production model.
No downloads, registry changes, source-asset edits or generated-code execution.
Run with the configured Blender Python, output to a new report directory.
"""
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'codex_blender')]


def fixtures():
    from codex_blender.models import Object
    from codex_blender.blender_utilities import hollow_vessel, path_keyframes
    def part(name, kind='cube', at=(0,0,0), size=(1,1,1), color='#C88A53', parent='subject', **extra):
        return Object(name=name, kind=kind, location=at, scale=size, color=color,
                      roughness=.8, metallic=0, parent=parent, **extra).model_dump(mode='json')
    def beam(name, a, b, width=.065, color='#A7764C'):
        from mathutils import Vector
        midpoint = (Vector(a)+Vector(b))/2
        rotation = (Vector(b)-Vector(a)).to_track_quat('Z','Y').to_euler()
        return part(name, 'cylinder', midpoint, (width,width,math.dist(a,b)/2),
                    color, rotation=[math.degrees(v) for v in rotation])
    def roof(z=2.5, width=1.2, depth=1):
        return part('roof','mesh', (0,0,z), color='#A64D35', mesh={
            'vertices':[[-width,-depth,0],[width,-depth,0],[0,-depth,.7],
                        [-width,depth,0],[width,depth,0],[0,depth,.7]],
            'faces':[[0,2,1],[3,4,5],[0,1,4,3],[1,2,5,4],[2,0,3,5]]})
    def house(stilt=False):
        z = 1.2 if stilt else .1
        pieces = [part('floor',at=(0,0,z),size=(1.1,.9,.1)),
                  part('walls',at=(0,0,z+.65),size=(.95,.75,.55),color='#E3BB78'),
                  part('door',at=(0,-.756,z+.48),size=(.22,.025,.38),color='#6F493B'),roof(z+1.2)]
        if stilt:
            for i,(x,y) in enumerate([(-.8,-.6),(.8,-.6),(-.8,.6),(.8,.6)]):
                pieces.append(part('post'+str(i),at=(x,y,z/2),size=(.085,.085,z/2)))
            for i in range(5):
                pieces.append(part('stair'+str(i),at=(0,-1.05-i*.18,z-.2-i*.2),size=(.35,.12,.1)))
        return pieces
    rows=[]
    rows.append(('stilt-house',house(True)))
    bridge=[]
    for i in range(10):
        bridge.append(part('plank'+str(i),at=(-1.8+i*.4,0,.65),size=(.19,.7,.065)))
    for i,x in enumerate((-1.6,1.6)):
        for j,y in enumerate((-.64,.64)):
            bridge.append(part(f'bridge_post{i}{j}',at=(x,y,.65),size=(.075,.075,.65)))
    bridge += [beam('rail_left',(-1.7,-.64,1.25),(1.7,-.64,1.25)),
               beam('rail_right',(-1.7,.64,1.25),(1.7,.64,1.25))]
    rows.append(('wooden-bridge',bridge))
    well=[part('well_wall','mesh',mesh=hollow_vessel(.8,.8,.16),color='#B6ABA0'),
          part('shaft','cylinder',at=(0,0,1.4),size=(.07,.07,1),rotation=(0,90,0)),
          part('rope','curve',curve={'points':[(0,0,1.4),(0,0,.4)],'mode':'poly','radius':.025}),
          part('bucket','mesh',at=(0,0,.4),mesh=hollow_vessel(.22,.3,.035),color='#B27741'),roof(2,1.1,.9)]
    well += [part('well_post'+str(i),at=(x,0,1),size=(.07,.07,1)) for i,x in enumerate((-.95,.95))]
    rows.append(('water-well',well))
    rows.append(('pitched-house',house()))
    sub=[part('hull','sphere',at=(0,0,1),size=(1.8,.65,.65),color='#D5A338'),
         part('conning_tower',at=(0,0,1.75),size=(.4,.3,.3),color='#D5A338'),
         beam('periscope_stem',(.15,0,2.05),(.15,0,2.5),.06),
         beam('periscope_head',(.15,0,2.5),(.45,0,2.5),.06),
         part('tail',at=(-1.75,0,1),size=(.25,.055,.6),color='#AF7F29')]
    for i,x in enumerate((-.75,0,.75)):
        sub.append(part('porthole'+str(i),'sphere',at=(x,-.61,1.1),size=(.18,.07,.18),color='#517C88'))
    rows.append(('submarine',sub))
    bike=[]
    for i,x in enumerate((-1,1)):
        bike.append(part('wheel'+str(i),'torus',at=(x,0,.65),size=(.55,.55,.55),color='#373C40',rotation=(90,0,0),
                         keyframes=[{'time':0,'rotation':[90,0,0]},{'time':3,'rotation':[90,0,-360]}]))
        for j in range(6):
            a=j*math.tau/6
            bike.append(beam(f'spoke{i}{j}',(x,0,.65),(x+.52*math.cos(a),0,.65+.52*math.sin(a)),.012,'#A4ADB0'))
    for i,(a,b) in enumerate([((-1,0,.65),(-.4,0,1.4)),((-.4,0,1.4),(.35,0,1.4)),
        ((.35,0,1.4),(0,0,.65)),((0,0,.65),(-1,0,.65)),((-.4,0,1.4),(0,0,.65)),
        ((.35,0,1.4),(1,0,.65)),((.35,0,1.4),(.3,0,1.75))]):
        bike.append(beam('frame'+str(i),a,b,.045,'#4A9086'))
    bike += [part('seat',at=(-.45,0,1.52),size=(.22,.16,.055),color='#55433B'),
             beam('handle',(.3,-.25,1.75),(.3,.25,1.75),.04)]
    rows.append(('bicycle',bike))
    store=house(True)
    for i in range(3):
        store.append(part('sack'+str(i),'sphere',at=(-.5+i*.5,-.9,1.5),size=(.22,.2,.3),color='#CCAF73'))
    rows.append(('grain-store',store))
    garden=[]
    for i in range(4):
        x,y=(i%2)*1.6-.8,(i//2)*1.4-.7
        garden.append(part('bed'+str(i),at=(x,y,.1),size=(.6,.5,.1),color='#70543D'))
        for j in range(3):
            px=x-.4+j*.4
            garden += [part(f'stem{i}{j}','cylinder',at=(px,y,.4),size=(.025,.025,.2),color='#65804C'),
                       part(f'leaves{i}{j}','sphere',at=(px,y,.65),size=(.23,.2,.25),color='#79955A')]
    rows.append(('garden',garden))
    human=[part('body',at=(0,0,1.1),size=(.32,.2,.45),color='#DEAA41'),
           part('head','sphere',at=(0,0,1.85),size=(.28,.25,.3),color='#E2BB91'),
           part('hair','sphere',at=(0,.02,2.06),size=(.29,.25,.14),color='#604338')]
    for i,x in enumerate((-.18,.18)):
        human += [part('leg'+str(i),at=(x,0,.42),size=(.1,.12,.35),color='#785D43'),
                  part('foot'+str(i),at=(x,-.08,.09),size=(.13,.23,.09),color='#5A4336')]
    human += [beam('upper_arm',(.35,0,1.4),(.65,-.1,1.1),.1,'#DEAA41'),
              beam('forearm',(.65,-.1,1.1),(.65,-.5,1.2),.085,'#E2BB91'),
              part('hand','sphere',at=(.65,-.5,1.2),size=(.105,.1,.1),color='#E2BB91'),
              part('grip','empty',at=(.65,-.53,1.25),keyframes=[{'time':0,'rotation':[0,0,0]},{'time':3,'rotation':[0,0,20]}]),
              part('cup','mesh',at=(0,0,0),parent='grip',mesh=hollow_vessel(.14,.24,.025),color='#729B9F')]
    # Grip carries both hand and prop with an invariant local offset.
    human[-3]['parent']='grip';human[-3]['location']=[0,.03,-.05]
    rows.append(('character-holding-prop',human))
    construction=house()
    for i,item in enumerate(construction):
        item['visible']=i==0
        if i:
            item['keyframes']=[{'time':0,'visible':False},{'time':i*.7,'visible':True}]
    rows.append(('incremental-construction',construction))
    return rows


def main():
    import bpy
    from mathutils import Vector
    import render_scene as renderer
    from codex_blender.models import ShotDesign, Camera, Object, validate_objects
    from codex_blender.blender_utilities import evaluated_bounds, place_on_surface, align_anchors
    args=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    output=Path(args[0]).resolve()
    if output.exists():
        raise ValueError('Use a new output directory; preserve earlier evidence')
    output.mkdir(parents=True)
    started=time.perf_counter()
    report={'blender':bpy.app.version_string,'fixture_scope':'controlled acceptance data; not historical production renders',
            'vision_status':'pending actual image inspection','cases':[]}
    for name,parts in fixtures():
        folder=output/name;folder.mkdir()
        root=Object(name='subject',kind='empty',location=(0,0,0)).model_dump(mode='json')
        ground=Object(name='terrain',kind='cube',location=(0,0,-.1),scale=(30,30,.1),color='#B9B499',roughness=.8).model_dump(mode='json')
        design=ShotDesign(ground=False,background='#DDD7C4',objects=[root,*parts,ground],
            camera=Camera(auto_fit=True,projection='orthographic',subjects=['subject'],location=(6,-10,6),target=(0,0,1),ortho_scale=5))
        validate_objects(design.objects,design.camera,3)
        source=design.model_dump(mode='json')
        (folder/'recipe.json').write_text(json.dumps(source,indent=2),encoding='utf-8')
        row={'name':name,'images':[],'geometry':'validated','visual_status':'pending'}
        for version in ('before','after'):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            data={**source,'font':None,'width':216,'height':384,'fps':30,'samples':4}
            if version=='before':
                # Controlled defect: an environment extent masks the subject.
                data['camera']={**data['camera'],'subjects':[]}
            scene=renderer.build_scene(data,ROOT/'assets',name+'-'+version,90)
            scene.frame_set(90)
            path=folder/(version+'.png');scene.render.filepath=str(path)
            renderer.render_still(scene);row['images'].append(str(path))
            if version=='after':
                camera=scene.camera
                bounds=evaluated_bounds([scene.objects[item['name']] for item in parts])
                row['bounds']=bounds
                row['ortho_scale']=camera.data.ortho_scale
                scene.render.filepath=str(folder/'after-side.png')
                center=Vector([(a+b)/2 for a,b in zip(*bounds)])
                camera.animation_data_clear();camera.data.animation_data_clear()
                camera.location=center+Vector((8,-.5,1));renderer.track(camera,center)
                renderer.render_still(scene);row['images'].append(scene.render.filepath)
                if name in ('character-holding-prop','incremental-construction','bicycle'):
                    for frame in (1,45):
                        scene.frame_set(frame);scene.render.filepath=str(folder/f'action-{frame:03d}.png')
                        renderer.render_still(scene);row['images'].append(scene.render.filepath)
                if name=='character-holding-prop':
                    distances=[]
                    for frame in range(1,91,3):
                        scene.frame_set(frame);bpy.context.view_layer.update()
                        a,b=scene.objects['hand'],scene.objects['cup']
                        distances.append((a.matrix_world.translation-b.matrix_world.translation).length)
                    row['grip_offset_drift']=max(distances)-min(distances)
                    assert row['grip_offset_drift'] < 1e-5
        report['cases'].append(row)
        print('RENDERED',name,flush=True)
        (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    # Real geometry regression: an open vessel's center hits its base, not rim bounds.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from codex_blender.blender_utilities import hollow_vessel
    bowl=renderer.add_object(Object(name='cavity',kind='mesh',location=(0,0,0),mesh=hollow_vessel(1,2,.1)).model_dump(mode='json'),ROOT/'assets',None)
    marker=renderer.add_object(Object(name='marker',kind='sphere',location=(0,0,4),scale=(.1,.1,.1)).model_dump(mode='json'),ROOT/'assets',None)
    contact=place_on_surface(marker,bowl)
    assert abs(evaluated_bounds([marker])[0][2]-.1)<1e-4
    report['surface_probe']=contact
    report['elapsed_seconds']=round(time.perf_counter()-started,2)
    (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('REPORT',output,flush=True)


if __name__=='__main__':
    main()
