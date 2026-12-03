"""Live JSON-planner -> native geometry -> actual Blender -> vision acceptance run.

Unlike the controlled utility fixtures, geometry here is authored by the live
planner from ten natural-language briefs, with no asset registry input. External
code is never executed. Run in a fresh output directory; source/assets stay intact.
"""
import json
from pathlib import Path
import sys
import subprocess
from typing import Literal
from pydantic import Field

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from codex_blender.models import Model, Vec3, Color, Keyframe, ShotDesign, Object, Camera, validate_objects
from codex_blender import studio, director

BRIEFS=[
    ('stilt-house','An original small wooden stilt house with four load-bearing posts, raised living floor, pitched roof and a connected staircase reaching the ground.'),
    ('wooden-bridge','A modest wooden footbridge: connected planks, load-bearing supports and two railings. Show its useful span and passage clearly.'),
    ('water-well','A recognizable open water well with thick hollow walls, two supports, pitched roof, horizontal winding axle, rope and a small hollow suspended bucket.'),
    ('pitched-house','A compact house on a foundation with connected walls, a visibly pitched roof, front entrance and one window.'),
    ('submarine','A simple stylized submarine with elongated ellipsoid hull, conning tower, periscope, round portholes, attached steering fins and rear propeller. These are distinct connected parts.'),
    ('bicycle','A recognizable bicycle with two equal wheels on the ground, connected triangular frame, fork, seat, handlebar and crank. Rotate each wheel around its actual axle with spokes following it.'),
    ('grain-store','A small raised grain store with support posts, enclosed storage body, roof, access door and a coherent way to reach the door.'),
    ('garden','A small coherent garden with raised growing beds, plants rooted in their beds and an access path, at a consistent scale.'),
    ('character-holding-prop','An original simple rounded character with grounded feet, articulated arm and hand visibly gripping a hollow cup. Briefly move the grip and keep the hand and cup together; do not move the whole character to fake the action.'),
    ('incremental-construction','Show a modest structure being built by sequential appearance of foundation, walls and pitched roof at their final connected positions over three seconds. Rigid parts must not stretch.')]


class CandidatePart(Model):
    name: str
    kind: Literal['cube','sphere','cylinder','cone','torus','mesh','curve','empty']
    parent: str | None = 'subject'
    location: Vec3
    rotation: Vec3 = (0,0,0)
    scale: Vec3 = (1,1,1)
    color: Color = '#BC9468'
    profile: list[tuple[float,float]] = Field(default_factory=list,max_length=24)
    vertices: list[Vec3] = Field(default_factory=list,max_length=80)
    faces: list[list[int]] = Field(default_factory=list,max_length=100)
    points: list[Vec3] = Field(default_factory=list,max_length=24)
    radius: float = Field(default=.04,gt=0,le=2)
    visible: bool = True
    keyframes: list[Keyframe] = Field(default_factory=list,max_length=8)


class CandidateScene(Model):
    case: str
    intent: str = Field(max_length=500)
    parts: list[CandidatePart] = Field(min_length=1,max_length=24)


class CandidateBatch(Model):
    scenes: list[CandidateScene] = Field(min_length=10,max_length=10)


class CaseReview(Model):
    case: str
    issues: list[str] = Field(max_length=5)
    warnings: list[str] = Field(max_length=5)


class BatchReview(Model):
    scenes: list[CaseReview] = Field(min_length=10,max_length=10)


class ReviewSubset(Model):
    scenes: list[CaseReview] = Field(min_length=1,max_length=10)


INSTRUCTIONS='''Design all ten independent three-second acceptance scenes from their briefs.
Return compact original editable geometry, no tools/code/asset references. Think about silhouette,
functional parts, contact and connections before coordinates. Simple matte rounded low-poly style.
Z up, front -Y, meters, rotations in degrees, native cube side2, sphere radius1, cylinder depth2,
torus default major radius1 and minor .25 in XY plane. Only positive scales. Root subject already
exists at [0,0,0]; do not redeclare it. Each part has an explicit local parent (normally subject).
Use no more than 24 necessary parts per case. Native ellipsoids are scaled spheres; curved pipes
use curve points and radius. mesh may use a closed radius/Z profile for revolve, or vertices/faces
for arbitrary forms; never both. Other unused geometry arrays are empty. No decorative detail.
Empty objects are available for hinges/axles/grips. Preserve rigid geometry. Local keyframe times
0..3 seconds, with explicit initial/hold/contact/result states when needed. For static subjects
keyframes=[]. Make the silhouette and functional connection clear from 3/4 and side cameras.
Character anatomy can be simple but hands, feet and the prop must be visibly coherent.
case must match the supplied ID exactly, with every case once, in the supplied order.
'''


def compile_scene(scene):
    parts=[Object(name='subject',kind='empty',location=(0,0,0))]
    for part in scene.parts:
        data={key:getattr(part,key) for key in ('name','kind','parent','location','rotation','scale','color','visible','keyframes')}
        data.update(metallic=0,roughness=.8)
        if part.kind=='mesh':
            data['mesh']=({'revolve':{'profile':part.profile,'segments':24}} if part.profile
                          else {'vertices':part.vertices,'faces':part.faces})
        if part.kind=='curve':
            data['curve']={'points':part.points,'radius':part.radius,'mode':'poly'}
        parts.append(Object(**data))
    result=ShotDesign(objects=parts,background='#DAD7C9',floor='#B4AE98',
        camera=Camera(auto_fit=True,subjects=['subject'],projection='orthographic',
                      location=(6,-10,6),target=(0,0,1),ortho_scale=5))
    validate_objects(result.objects,result.camera,3)
    return result


def render_worker(request):
    sys.path.insert(0,str(ROOT/'codex_blender'))
    import bpy
    import render_scene as renderer
    from mathutils import Vector
    from codex_blender.blender_utilities import evaluated_bounds
    directory=Path(request['directory'])
    design=request['design']
    bpy.ops.wm.read_factory_settings(use_empty=True)
    data={**design,'font':None,'width':270,'height':480,'fps':30,'samples':4}
    scene=renderer.build_scene(data,ROOT/'assets',request['case'],90)
    paths=[]
    for frame in (1,45,90):
        scene.frame_set(frame)
        scene.render.filepath=str(directory/f'frame-{frame:03d}.png')
        renderer.render_still(scene);paths.append(scene.render.filepath)
    camera=scene.camera;camera.animation_data_clear();camera.data.animation_data_clear()
    meshes=[obj for obj in scene.objects if obj.type=='MESH' and obj.name!='Studio Floor']
    lo,hi=evaluated_bounds(meshes);center=Vector([(a+b)/2 for a,b in zip(lo,hi)])
    camera.location=center+Vector((8,-.3,.8));renderer.track(camera,center)
    scene.render.filepath=str(directory/'side.png');renderer.render_still(scene);paths.append(scene.render.filepath)
    (directory/'renders.json').write_text(json.dumps({'images':paths,'blender':bpy.app.version_string}),encoding='utf-8')


def main():
    if len(sys.argv)>1 and sys.argv[1]=='--render':
        render_worker(json.loads(Path(sys.argv[2]).read_text(encoding='utf-8')))
        return
    output=Path(sys.argv[1]).resolve();output.mkdir(parents=True,exist_ok=True)
    studio.DATA=output/'data'
    draft=studio.Draft(prompt='\n'.join(f'{i+1}. {case}: {brief}' for i,(case,brief) in enumerate(BRIEFS)),
                       title='Runtime intelligence acceptance',font=None,voice_mode='none',max_repair_attempts=1)
    marker=output/'project-id.txt'
    pid=marker.read_text().strip() if marker.exists() else studio.create_project(draft)['id']
    marker.write_text(pid)
    studio.save_project(pid,state='planning',pause_requested=False)
    expected=[case for case,brief in BRIEFS]
    def valid(batch):
        if [scene.case for scene in batch.scenes]!=expected:
            raise ValueError('Return each requested case in order')
        for scene in batch.scenes:compile_scene(scene)
    batch_path=output/'batch.json'
    if batch_path.exists():
        batch=CandidateBatch.model_validate_json(batch_path.read_text(encoding='utf-8'))
    elif all((output/case/'candidate.json').exists() for case in expected):
        batch=CandidateBatch(scenes=[CandidateScene.model_validate_json(
            (output/case/'candidate.json').read_text(encoding='utf-8')) for case in expected])
    else:
        batch=director.call_planner(pid,draft,ROOT/'assets',CandidateBatch,{'cases':BRIEFS},INSTRUCTIONS,
            'generate-acceptance-batch',valid,images=[],attempts=2,timeout_seconds=240)
    valid(batch)
    batch_path.write_text(batch.model_dump_json(indent=2),encoding='utf-8')
    images=[]
    for candidate in batch.scenes:
        folder=output/candidate.case;folder.mkdir(exist_ok=True)
        design=compile_scene(candidate)
        (folder/'candidate.json').write_text(candidate.model_dump_json(indent=2),encoding='utf-8')
        request=folder/'request.json'
        request.write_text(json.dumps({'case':candidate.case,'directory':str(folder),
                                      'design':design.model_dump(mode='json')}),encoding='utf-8')
        if not (folder/'renders.json').exists():
            with (folder/'blender.log').open('w',encoding='utf-8') as log:
                subprocess.run([sys.executable,str(Path(__file__).resolve()),'--render',str(request)],
                    cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,check=True,timeout=120)
        images.append(case_sheet(folder,candidate.case))
        print('LIVE_RENDERED',candidate.case,flush=True)
    def valid_review(value):
        if [scene.case for scene in value.scenes]!=expected:
            raise ValueError('Review every supplied case once in order')
    if (output/'vision-review.json').exists():
        review=BatchReview.model_validate_json((output/'vision-review.json').read_text(encoding='utf-8'))
    else:
        review=director.call_planner(pid,draft,ROOT/'assets',BatchReview,
        {'cases':BRIEFS,'image_order':expected,'timestamps':[0,1.467,2.967,'side at 2.967'],
         'limitation':'Sampled stills do not establish continuous collision-free motion'},
        director.REVIEW+'\nReturn one independent review per case, in supplied order. Never approve unseen images.',
        'acceptance-batch-review',valid_review,images=images,attempts=1,timeout_seconds=180)
    (output/'vision-review.json').write_text(review.model_dump_json(indent=2),encoding='utf-8')
    # Preserve successful cases and every earlier render. Only failed cases get
    # a bounded local design edit and new evidence; each edit is vision-reviewed.
    current={row.case:row for row in review.scenes}
    candidates={row.case:row for row in batch.scenes}
    briefs=dict(BRIEFS)
    for attempt in range(1,3):
        failed=[case for case in expected if current[case].issues]
        if not failed:break
        repaired_images=[]
        for case in failed:
            def valid_case(value):
                if value.case!=case:raise ValueError('Repair only this case')
                compile_scene(value)
            previous=candidates[case]
            folder=output/case/f'repair-{attempt}';folder.mkdir(exist_ok=True)
            before=output/case/'frames.jpg' if attempt==1 else output/case/f'repair-{attempt-1}'/'frames.jpg'
            if (folder/'candidate.json').exists():
                fixed=CandidateScene.model_validate_json((folder/'candidate.json').read_text(encoding='utf-8'))
                valid_case(fixed)
            else:
                fixed=director.call_planner(pid,draft,ROOT/'assets',CandidateScene,
                {'case':case,'brief':briefs[case],'previous_design':previous.model_dump(mode='json'),
                 'repair_feedback':{'issues':current[case].issues,'error':'; '.join(current[case].issues),
                                    'repair_attempt':attempt}},
                INSTRUCTIONS+'\nRepair only the visible reported defects in this ONE case. Preserve '
                'correct parts and motion. Curves with two endpoints are useful for connected frame '
                'members. Match supports and wheel bottoms to actual ground height. Return one scene.',
                f'generate-acceptance-{case}-repair-{attempt}',valid_case,
                images=[before],attempts=1,timeout_seconds=180)
            candidates[case]=fixed
            (folder/'candidate.json').write_text(fixed.model_dump_json(indent=2),encoding='utf-8')
            request=folder/'request.json'
            request.write_text(json.dumps({'case':case,'directory':str(folder),
                'design':compile_scene(fixed).model_dump(mode='json')}),encoding='utf-8')
            if not (folder/'renders.json').exists():
                with (folder/'blender.log').open('w',encoding='utf-8') as log:
                    subprocess.run([sys.executable,str(Path(__file__).resolve()),'--render',str(request)],
                        cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,check=True,timeout=120)
            repaired_images.append(case_sheet(folder,case))
            print('LIVE_REPAIRED',case,attempt,flush=True)
        def valid_subset(value):
            if [row.case for row in value.scenes]!=failed:raise ValueError('Review only failed cases in order')
        update=director.call_planner(pid,draft,ROOT/'assets',ReviewSubset,
            {'cases':[(case,briefs[case]) for case in failed],'image_order':failed,
             'timestamps':[0,1.467,2.967,'side at 2.967']},director.REVIEW,
            f'acceptance-repair-{attempt}-review',valid_subset,images=repaired_images,attempts=1,timeout_seconds=180)
        current.update({row.case:row for row in update.scenes})
        review=BatchReview(scenes=[current[case] for case in expected])
        (output/f'vision-review-repair-{attempt}.json').write_text(review.model_dump_json(indent=2),encoding='utf-8')
    studio.save_project(pid,state='ready' if not any(row.issues for row in review.scenes) else 'error',
                        error=None if not any(row.issues for row in review.scenes) else 'Acceptance cases have unresolved visual issues')
    print('LIVE_REVIEW',review.model_dump_json(),flush=True)


def case_sheet(folder,label):
    from PIL import Image,ImageDraw
    paths=json.loads((folder/'renders.json').read_text())['images']
    sheet=Image.new('RGB',(270*4,510),'#242A30');draw=ImageDraw.Draw(sheet)
    for i,path in enumerate(paths):
        with Image.open(path) as image:sheet.paste(image.convert('RGB'),(i*270,30))
        draw.text((i*270+4,8),label+' '+['start','middle','end','side'][i],fill='white')
    target=folder/'frames.jpg';sheet.save(target,quality=92)
    return target


if __name__=='__main__':
    main()
