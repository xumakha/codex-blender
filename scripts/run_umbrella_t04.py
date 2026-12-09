"""Resume the approved umbrella brief in the user's existing t04 Unity Editor."""
import hashlib
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import struct
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codex_blender import config, studio
from codex_blender.asset_preparation import (
    AssetPreparation, POLICY_VERSION, model_inventory, validate_preparation)
from codex_blender.jobs import write_json
from codex_blender.library import catalog
from codex_blender.planning import signature
from codex_blender.unity_sync import configure
from codex_blender.unity_backend import install


TARGET = Path(r'C:\Users\thanh\Documents\t04_template3dvideo')
ORIGINAL = '3e9fdbc950c94c7685a121aa4e8141a8'
BRIEF = Path(r'C:\Users\thanh\.codex\attachments\44e9f167-3866-4e56-8929-0b336df3fcf8\Pasted text.txt')
RECORD = config.DATA / 'umbrella-t04-run.json'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_scenes():
    return {str(path.relative_to(TARGET)): digest(path)
            for namespace in ('TuLanh', 'TroChoi', 'BanTau', 'MayNha', 'Ending')
            for path in (TARGET/'Assets'/namespace).rglob('*.unity')}


def import_umbrellas(root):
    folder = root / 'imported/t04-chiec-o'
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for state in ('open', 'closed'):
        source = TARGET/f'Assets/TroChoi/Models/Props/umbrella_{state}.glb'
        target = folder/source.name
        if target.exists() and digest(target) != digest(source):
            raise ValueError('Existing imported umbrella differs; preserve both versions.')
        if not target.exists():
            shutil.copy2(source, target)
        config.validate_glb(target)
        raw = target.read_bytes()
        document = json.loads(raw[20:20+struct.unpack_from('<I', raw, 12)[0]])
        nodes = [node['name'] for node in document['nodes'] if 'mesh' in node]
        relative = target.relative_to(root).as_posix()
        sidecar = target.with_suffix('.asset.json')
        if not sidecar.exists():
            write_json(sidecar, {'name':f'Chiếc ô {"mở" if state == "open" else "gập"} hoàn chỉnh',
                'description':'Finished original eight-panel umbrella with connected shaft and J handle; '
                    'handle-tip origin. Open and closed share the same shaft and grip dimensions. '
                    'Canopy and frame are selectable named mesh nodes. No physics simulation needed.',
                'tags':['umbrella','ô','canopy','rain','reusable','t04'], 'category':'props',
                'movable_parts':nodes, 'pivot':[0,0,0]})
        result[state] = (relative, nodes)
    return result


def umbrella_row(old, path, nodes, state):
    row = dict(old)
    cloth = [name for name in nodes if any(term in name.lower() for term in
             ('canopy', 'seam', 'rib cap', 'wrap strap'))]
    frame = [name for name in nodes if name not in cloth]
    group = 'umbrella_' + state
    row.update(count=1, objects=[
        {'name':group,'kind':'empty','scale':[3,3,3]},
        {'name':group+'_cloth','kind':'model','asset':path,'asset_nodes':cloth,
         'parent':group,'recolor':'#318BD1'},
        {'name':group+'_frame','kind':'model','asset':path,'asset_nodes':frame,'parent':group},
    ], rigs=[], required_links=[
        {'child':group+'_cloth','parent':group},{'child':group+'_frame','parent':group}], missing='',
        reason='Reuse the finished umbrella from t04 with its exact canopy, shaft and J handle. '
               'Only the cloth instance is blue; retain frame materials and all original mesh parts. '
               'Open/folded states share grip dimensions; use the scripted state transition. '
               'This is one reusable prototype. Place additional instances for villagers; '
               'recolor only their cloth red, yellow or green as requested.')
    return row


def prepare():
    if RECORD.exists():
        saved = json.loads(RECORD.read_text(encoding='utf-8'))
        if saved.get('unity_project') != str(TARGET):
            raise ValueError('Saved run targets a different Unity project.')
        return saved
    if not (TARGET/'ProjectSettings/ProjectVersion.txt').is_file():
        raise ValueError('The requested t04 Unity project is missing.')
    protected = legacy_scenes()
    root = config.assets_dir()
    original = studio.read_project(ORIGINAL)
    text = BRIEF.read_text(encoding='utf-8')
    if original['draft']['prompt'].strip() != text.strip():
        raise ValueError('Retained umbrella brief differs; do not overwrite it.')
    draft = studio.Draft.model_validate(original['draft'])
    draft.title = 'Chiếc ô · t04'
    # The supplied brief explicitly requests natural speech without acceleration.
    draft.rate = 0
    draft.renderer = 'unity'
    draft.width, draft.height, draft.fps = 720, 1280, 30
    retained = [path.parent.name for path in (config.DATA/'projects').glob('*/source-project.json')
                if json.loads(path.read_text(encoding='utf-8')).get('id') == ORIGINAL
                and studio.read_project(path.parent.name)['draft'].get('title') == draft.title]
    if len(retained) > 1:
        raise ValueError('Multiple retained t04 runs; select explicitly instead of duplicating progress.')
    project = studio.read_project(retained[0]) if retained else studio.create_project(draft)
    pid = project['id']
    folder = studio.project_path(pid)
    write_json(folder/'source-project.json', {'id':ORIGINAL,'prompt_sha256':digest(BRIEF)})
    old_state = json.loads((studio.project_path(ORIGINAL)/'inventory-state.json').read_text(encoding='utf-8'))
    imported = import_umbrellas(root)
    rows = []
    for entry in old_state['entries']:
        row = dict(entry['value'])
        if row['id'] == 'inventor':
            row['role'] = 'character'
        elif row['id'] == 'folded_umbrella':
            row['source'] = 'Các thanh khung nằm sát trục.'
            row = umbrella_row(row, *imported['closed'], 'closed')
        elif row['id'] == 'open_umbrella':
            row = umbrella_row(row, *imported['open'], 'open')
        elif row['id'] == 'weather':
            row['source'] = 'Các dải mưa đơn giản.'
        rows.append(row)
    prepared = AssetPreparation(requirements=rows, constraints=old_state.get('constraints', []))
    models = model_inventory(catalog(root), root)
    validate_preparation(prepared, models, text, root)
    write_json(folder/'inventory-state.json', {'version':1,'source_signature':signature(draft),
        'policy':POLICY_VERSION,'root':str(root.resolve()),'audit_version':0,
        'constraints':prepared.constraints,'entries':[
            {'token':f'r{i:04d}','value':row.model_dump(mode='json')}
            for i,row in enumerate(prepared.requirements,1)]})
    episode = TARGET/'Production/chiec-o'
    episode.mkdir(parents=True, exist_ok=True)
    script = episode/'script.md'
    if script.exists() and script.read_text(encoding='utf-8').strip() != text.strip():
        raise ValueError('Existing chiec-o script differs; preserve it.')
    if not script.exists():
        script.write_text(text, encoding='utf-8')
    backup = folder/'unity-sync-before.json'
    shutil.copy2(config.DATA/'unity-sync.json', backup)
    configure(TARGET)
    installed = install(TARGET)
    saved = {'project_id':pid,'source_project':ORIGINAL,'unity_project':str(TARGET),
        'episode':str(episode),'protected_scenes':protected,
        'installed_bridge':installed['installed'],'created':time.time()}
    write_json(RECORD, saved)
    write_json(episode/'pipeline-project.json', {'project_id':pid,'workspace':str(ROOT),
        'script':'script.md','settings':{'renderer':'unity','width':720,'height':1280,'fps':30,
        'ending':'none','voice_mode':draft.voice_mode,'voice_id':draft.voice_id,'rate':draft.rate}})
    return saved


def configure_planner():
    # This project has already exhausted two 180s layout calls. Keep the app's
    # defaults intact; give only this run's complex rig staging a longer budget.
    from codex_blender import director, planner_policy
    os.environ['CODEX_PLANNER_TIMEOUT_SECONDS'] = '600'
    original_route = planner_policy.choose_model
    def route(stage,task,**options):
        if (stage.startswith('unity-layout') and 'gpt-6.2-astra' not in options.get('excluded', ())
                and 'gpt-6.2-astra' in planner_policy.model_catalog()):
            return planner_policy.PlannerChoice('gpt-6.2-astra','medium','scene_batch',
                'Dựng chuyển động rig sau hai lượt quá hạn; giữ geometry và checkpoint đã có',2)
        return original_route(stage,task,**options)
    planner_policy.choose_model = route
    original_planner = director.call_planner
    def planner(*args,**options):
        stage = args[6] if len(args) > 6 else options.get('stage','')
        if stage.startswith('unity-layout'):
            options['timeout_seconds'] = 600
        return original_planner(*args,**options)
    director.call_planner = planner


def main():
    configure_planner()
    saved = prepare()
    pid = saved['project_id']
    project = studio.read_project(pid)
    if project['state'] not in {'planning','preparing_audio','exporting','ready'}:
        if project['state'] in {'paused','error'}:
            studio.resume_process(pid)
        else:
            studio.start_plan(pid,auto_render=True,render_mode='video')
    last = None
    while True:
        project = studio.read_project(pid)
        job = project.get('job') or {}
        status = {key:project.get(key) for key in ('state','planning_detail','progress_stage','error')}
        status.update(project_id=pid,job_id=project.get('current_job'),job_state=job.get('state'),
            rendered=job.get('frames_rendered'),frames=job.get('frames_total'))
        if status != last:
            print(json.dumps(status,ensure_ascii=True),flush=True)
            last = status
        if project['state'] in {'error','paused'}:
            raise RuntimeError(project.get('error') or 'User paused the workflow; checkpoint retained.')
        if project['state'] == 'ready' and job.get('state') == 'failed':
            raise RuntimeError(job.get('error') or 'Video job failed; retained frames can be resumed.')
        if project['state'] == 'ready' and job.get('state') == 'completed':
            break
        time.sleep(5)
    changed = {path for path,value in saved['protected_scenes'].items()
               if not (TARGET/path).is_file() or digest(TARGET/path) != value}
    if changed:
        raise RuntimeError('Existing scenes changed: '+str(sorted(changed)))
    video = Path(job.get('video') or config.OUTPUTS/project['current_job']/'video.mp4')
    if not video.is_file():
        raise RuntimeError('Completed job has no final MP4: '+str(video))
    destination = TARGET/'Recordings/chiec-o/final'/f'chieco_full_{project["current_job"][:8]}.mp4'
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists() and digest(destination) != digest(video):
        raise RuntimeError('Preserve the previous final export.')
    if not destination.exists():
        shutil.copy2(video,destination)
    saved.update(state='completed',video=str(destination),job_id=project['current_job'],
        protected_scenes_unchanged=True)
    write_json(RECORD,saved)
    write_json(Path(saved['episode'])/'completed-video.json',saved)
    print(json.dumps({'completed':str(destination),'project_id':pid}),flush=True)


def prepare_audio():
    from codex_blender.audio import synthesize_narration
    from codex_blender.process_control import checkpoint
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    pid = saved['project_id']
    draft = studio.Draft.model_validate(studio.read_project(pid)['draft'])
    text = BRIEF.read_text(encoding='utf-8')
    paragraphs = re.findall(r'\*\*L[^\n]*\*\*\s*'+chr(8220)+'(.*?)'+chr(8221),text,re.S)
    if len(paragraphs) != 7:
        raise ValueError('The approved brief must contain exactly seven narration blocks.')
    report = []
    for index, paragraph in enumerate(paragraphs,1):
        checkpoint(pid)
        output = config.assets_dir()/'voices'/f'umbrella-t04-scene-{index:02d}.wav'
        def progress(done,total):
            checkpoint(pid)
            print(json.dumps({'audio_scene':index,'segments_done':done,'segments_total':total}),flush=True)
        path, duration = asyncio.run(synthesize_narration(paragraph,draft.voice_id,draft.rate,output,
            word_timing=True,on_progress=progress))
        report.append({'scene':index,'text':paragraph,'voice':draft.voice_id,'rate':draft.rate,
                       'path':str(path),'seconds':duration})
        write_json(studio.project_path(pid)/'prepared-audio.json',report)
        print(json.dumps({'audio_scene':index,'seconds':duration,'path':str(path)}),flush=True)


def export_prepared_audio():
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    report = json.loads((studio.project_path(saved['project_id'])/'prepared-audio.json').read_text(encoding='utf-8'))
    if len(report) != 7:
        raise ValueError('Wait until all seven narration blocks finish.')
    destination = Path(saved['episode'])/'audio'
    destination.mkdir(parents=True,exist_ok=True)
    for row in report:
        source = Path(row['path'])
        target = destination/f'scene_{row["scene"]:02d}.wav'
        if target.exists() and digest(target) != digest(source):
            raise ValueError('Preserve the previous narration export: '+str(target))
        if not target.exists():
            shutil.copy2(source,target)
        row['episode_path'] = str(target)
    write_json(destination/'narration-measurements.json',{
        'scenes':report,'seconds':sum(row['seconds'] for row in report),
        'timing_note':'Measured audio durations; final scene timing is paced by the video pipeline.'})
    print(json.dumps({'audio_directory':str(destination),'seconds':sum(row['seconds'] for row in report)}))


def finish_foley():
    """Add only the foley explicitly requested by this approved brief."""
    import imageio_ffmpeg
    from codex_blender.sounddesign import write_sound
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    if saved.get('state') != 'completed':
        raise ValueError('The Unity quality gate and video render must finish first.')
    project = studio.read_project(saved['project_id'])
    if (project.get('unity_quality') or {}).get('failed_shots'):
        raise ValueError('Unresolved visual issues must be repaired before the final export.')
    plan = project['screenplay']
    scene = project['draft']['scene']
    duration = float(scene['duration'])
    folder = studio.project_path(saved['project_id'])/'requested-foley'
    folder.mkdir(exist_ok=True)
    rain = TARGET/'Assets/Feel/NiceVibrations/HapticSamples/Nature/RainonUmbrella1.wav'
    events = []
    def interval(shot, action):
        rows = [b for b in scene['shots'][shot].get('bindings', []) if b['action_index'] == action]
        if not rows:
            raise ValueError(f'Missing authored action interval: shot {shot+1}, action {action}')
        return min(b['start'] for b in rows), max(b['end'] for b in rows)
    def event(shot, action, kind, volume, fraction=1):
        a,b = interval(shot, action)
        start = plan['shots'][shot]['start']+a
        end = min(duration, start+(b-a)*fraction)
        if end > start:
            events.append({'start':start,'end':end,'kind':kind,'volume':volume})
    for shot,action in ((0,0),(1,2),(5,0),(5,2),(6,0)):
        event(shot,action,'footstep',.09,.65)
    for shot,action in ((0,2),(1,1),(2,2),(3,1),(4,2),(6,0)):
        event(shot,action,'water_drop',.15,.8)
    for shot,action in ((4,0),(5,1)):
        a,b = interval(shot,action)
        start = plan['shots'][shot]['start']+a+(b-a)*.45
        events.append({'start':start,'end':min(duration,start+.45),'kind':'whoosh','volume':.08})
        events.append({'start':start+.1,'end':min(duration,start+.3),'kind':'mechanical','volume':.05})
    windows = [(0, plan['shots'][1]['end']),
               (plan['shots'][3]['start'],plan['shots'][3]['end'])]
    sunny_start = interval(6,2)[0]+plan['shots'][6]['start']
    windows.append((plan['shots'][6]['start'],sunny_start))
    expression = '+'.join(f'between(t,{a:.6f},{b:.6f})' for a,b in windows)
    command = [imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-y','-i',saved['video'],
               '-stream_loop','-1','-i',str(rain)]
    filters = [f"[1:a]atrim=duration={duration:.6f},asetpts=PTS-STARTPTS,volume='if({expression},0.5,0)':eval=frame[rain]"]
    labels = ['[0:a]','[rain]']
    for index,item in enumerate(events,2):
        seconds = item['end']-item['start']
        source = folder/f'{index:02d}-{item["kind"]}.wav'
        write_sound(source,item['kind'],seconds)
        command += ['-i',str(source)]
        delay = round(item['start']*1000)
        filters.append(f'[{index}:a]volume={item["volume"]},adelay={delay}:all=1[s{index}]')
        labels.append(f'[s{index}]')
    filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95:level=false[a]')
    output = Path(saved['video']).with_name(Path(saved['video']).stem+'_foley.mp4')
    if output.exists():
        raise ValueError('Preserve the existing foley export: '+str(output))
    subprocess.run(command+['-filter_complex',';'.join(filters),'-map','0:v:0','-map','[a]',
        '-c:v','copy','-c:a','aac','-b:a','192k','-t',f'{duration:.6f}','-movflags','+faststart',str(output)],
        check=True,timeout=300)
    saved['video_with_foley'] = str(output)
    write_json(RECORD,saved)
    write_json(Path(saved['episode'])/'completed-video.json',saved)
    write_json(Path(saved['episode'])/'audio/requested-foley.json',{
        'rain_source':str(rain),'rain_windows':windows,'events':events,'final_video':str(output)})
    print(json.dumps({'final_video':str(output),'duration':duration,'foley_events':len(events)}),flush=True)


def preview_first(index=0, revision=''):
    from codex_blender import jobs
    from codex_blender.models import VideoPlan
    from codex_blender.unity_planner import UnityLayouts, build_scene
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    pid = saved['project_id']
    folder = studio.project_path(pid)
    if revision and not re.fullmatch(r'[a-z0-9-]+',revision):
        raise ValueError('Use a simple preview revision name.')
    name = 'first-shot-preview-job' if index == 0 else f'early-shot-{index+1:02d}-preview-job'
    existing = folder/(name+('-'+revision if revision else '')+'.json')
    if existing.exists():
        job = jobs.status(json.loads(existing.read_text())['id'])
    else:
        draft = studio.Draft.model_validate(studio.read_project(pid)['draft'])
        plan = VideoPlan.model_validate_json((folder/'screenplay.json').read_text(encoding='utf-8'))
        plan.shots = [plan.shots[index]]
        offset = plan.shots[0].start
        plan.duration = plan.shots[0].end-offset
        plan.shots[0].start, plan.shots[0].end = 0,plan.duration
        for cue in plan.shots[0].narration:
            cue.start, cue.end = cue.start-offset,cue.end-offset
        layouts = UnityLayouts.model_validate(json.loads((folder/'unity-layout.json').read_text(encoding='utf-8')))
        layouts.shots = [next(shot for shot in layouts.shots if shot.shot_index == index)]
        layouts.shots[0].shot_index = 0
        catalog = json.loads((folder/'unity-preparation/unity-asset-catalog.json').read_text(encoding='utf-8'))
        scene = build_scene(layouts,plan,catalog,draft)
        scene.width, scene.height = 360,640
        job = jobs.submit(scene,'preview',config.assets_dir())
        write_json(existing,{'id':job['id']})
    last = None
    while True:
        value = jobs.status(job['id'])
        status = {key:value.get(key) for key in ('id','state','error','artifacts','unity_frames')}
        if status != last:
            print(json.dumps(status),flush=True)
            last = status
        if value['state'] == 'completed':
            return
        if value['state'] in {'failed','paused','pausing'}:
            raise RuntimeError(value.get('error') or value['state'])
        time.sleep(5)


def repair_roof_connection():
    import psutil
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    pid = saved['project_id']
    project = studio.read_project(pid)
    owner = (project.get('planning_owner') or {}).get('pid')
    if project['state'] == 'planning':
        studio.control_render(pid,'pause')
        while studio.read_project(pid)['state'] == 'planning':
            time.sleep(2)
    project = studio.read_project(pid)
    if project['state'] not in {'paused','error'}:
        raise ValueError('Wait for a durable planning checkpoint before editing the assembly.')
    if owner and owner != os.getpid():
        try:
            psutil.Process(owner).wait(timeout=20)
        except psutil.NoSuchProcess:
            pass
    folder = studio.project_path(pid)
    paths = [folder/'inventory-state.json',folder/'asset-preparation.json']
    for path in paths:
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = [entry['value'] for entry in data['entries']] if 'entries' in data else data['requirements']
        row = next(row for row in rows if row['id'] == 'wood_roof')
        if not any(obj['name'] == 'ridge_connector' for obj in row['objects']):
            backup = folder/'geometry-repairs'/('wood-roof-before-'+path.name)
            backup.parent.mkdir(exist_ok=True)
            if not backup.exists():
                shutil.copy2(path,backup)
            handle = next(obj for obj in row['objects'] if obj['name'] == 'wood_handle')
            # The measured existing handle ends at z=2.00; the two roof undersides
            # meet at approximately z=2.495. Reuse its cylinder for that gap.
            connector = deepcopy(handle)
            connector.update(name='ridge_connector',location=[0,0,2.25],scale=[.045,.045,.25],
                             repeat=None,keyframes=[])
            row['objects'].append(connector)
            row.setdefault('required_links',[]).append({'child':'ridge_connector','parent':handle['parent']})
            row['reason'] += ' Added a matching cylinder from z=2.00 to 2.50 to join the handle to the roof ridge.'
            write_json(path,data)
    data = json.loads((folder/'asset-preparation.json').read_text(encoding='utf-8'))
    draft = studio.Draft.model_validate(project['draft'])
    validate_preparation(AssetPreparation(requirements=data['requirements'],constraints=data['constraints']),
        model_inventory(catalog(config.assets_dir()),config.assets_dir()),draft.prompt,config.assets_dir())
    write_json(folder/'geometry-repairs/wood-roof-contact.json',{
        'evidence_job':'7a1807b3aaa84d9a9c3fa57b04fc040c','handle_top_z':2.0,
        'roof_underside_ridge_z':2.495,'connector_bounds_z':[2.0,2.5],
        'unchanged':'All existing objects, rigs, pivots and root motion.'})
    print('Retained checkpoint; added only the measured roof-to-handle connector.',flush=True)
    main()


def export_editables():
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    folder = studio.project_path(saved['project_id'])
    destination = Path(saved['episode'])/'models'
    destination.mkdir(exist_ok=True)
    copied = []
    for state_file in folder.glob('asset-repairs/*/state.json'):
        value = json.loads(state_file.read_text(encoding='utf-8'))
        if value.get('state') != 'completed' or not value.get('output'):
            continue
        source = config.assets_dir()/value['output']
        target = destination/source.name
        target.mkdir(exist_ok=True)
        for name in ('assembly.blend','assembly.json','assembly.glb','assembly.asset.json',
                     'preview.png','preview-side.png','preview-top.png'):
            item = source/name
            output = target/name
            if output.exists() and digest(output) != digest(item):
                raise ValueError('Preserve previous editable asset: '+str(output))
            if not output.exists():
                shutil.copy2(item,output)
        copied.append(str(target))
    preparation = json.loads((folder/'asset-preparation.json').read_text(encoding='utf-8'))
    write_json(destination/'component-recipes.json',preparation)
    write_json(destination/'source-manifest.json',{'assemblies':copied,
        'unity_library':'Assets/FrameStudio/Library','source_models_preserved':True,
        'source_library':str(config.assets_dir()),'component_recipes':'component-recipes.json'})
    print(json.dumps({'editable_assemblies':len(copied),'models_directory':str(destination)}),flush=True)


def refine_requested_views():
    from codex_blender import director,jobs
    from codex_blender.models import VideoPlan
    from codex_blender.unity_planner import UnityLayouts,build_scene
    from codex_blender.unity_quality import UnityShotRepair,REPAIR,repair_task,apply_shot_repair
    configure_planner()
    saved = json.loads(RECORD.read_text(encoding='utf-8'))
    pid = saved['project_id']
    folder = studio.project_path(pid)
    work = folder/'requested-view-refinements'
    work.mkdir(exist_ok=True)
    draft = studio.Draft.model_validate(studio.read_project(pid)['draft'])
    plan = VideoPlan.model_validate_json((folder/'screenplay.json').read_text(encoding='utf-8'))
    catalog = json.loads((folder/'unity-preparation/unity-asset-catalog.json').read_text(encoding='utf-8'))
    layouts_file = work/'layouts.json'
    layouts = UnityLayouts.model_validate_json((layouts_file if layouts_file.exists() else folder/'unity-layout.json').read_text(encoding='utf-8'))
    evidence = config.OUTPUTS/'863344d0b9594467b2f5a63a451c4a5c/review'
    issues = {
        6:['The main subject is badly hidden by the bakery awning/roof in the wide start and finish. '
           'The explicitly requested red, yellow and green neighboring umbrellas are not readable in the actual frames. '
           'Retain all existing geometry and motion. Stage the Inventor/Blue, Neighbors/Parasols, Loaf and Drop '
           'together in the open foreground OUTSIDE the awning footprint, with feet on an actual measured support '
           'surface. Shift corresponding root motion consistently and keep the umbrella grips. '
           'Use a clear front three-quarter camera and a moderate pullback; the three colored umbrellas and '
           'people must remain visible beside the blue hero. Put the bakery behind them. Avoid a steep overhead '
           'finish with a roof covering everyone. Parasols already contains the requested colors; expose it.'],
        4:['The educational water-flow explanation is not readable: supplied frames show the dome and an arrow, '
           'but droplets are tiny or off the visible canopy. Preserve the eight ribs and canopy assembly action. '
           'Use the supplied exact water nodes and actual dome bounds to show a clearly visible small drop '
           'contacting the higher center, traveling continuously down the OUTSIDE slope to a rim and falling beyond '
           'the rim, with a readable arrow following that direction. Increase only the illustrative drop/arrow '
           'visibility/size as necessary (small relative to the canopy, not huge spheres). Hide any unrelated '
           'pool/extra drops in this scientific shot. Use the side/three-quarter angle that exposes the slope. '
           'Keep the comparison with the flat canopy visible at its intended beat; no text.']}
    preview_jobs = []
    for index in (6,4):
        patch_file = work/f'shot-{index+1:02d}-patch.json'
        if patch_file.exists():
            patch = UnityShotRepair.model_validate_json(patch_file.read_text(encoding='utf-8'))
        else:
            before = layouts.shots[index]
            images = [evidence/f'shot_{index+1:02d}_{t}.png' for t in ('0.00','0.25','0.50','0.75','0.99')]
            task = repair_task(plan.shots[index],before,issues[index],catalog)
            task['prompt'] = draft.prompt
            def valid(value):
                candidate = layouts.model_copy(deep=True)
                candidate.shots[index] = apply_shot_repair(before,value,catalog)
                build_scene(candidate,plan,catalog,draft)
            patch = director.call_planner(pid,draft,config.assets_dir(),UnityShotRepair,task,REPAIR,
                f'unity-layout-requested-shot-{index+1:02d}-repair',valid,
                images=images,attempts=2,timeout_seconds=600)
            write_json(patch_file,patch.model_dump(mode='json'))
        layouts.shots[index] = apply_shot_repair(layouts.shots[index],patch,catalog)
        write_json(layouts_file,layouts.model_dump(mode='json'))
        manifest = work/f'shot-{index+1:02d}-preview.json'
        if manifest.exists():
            preview_jobs.append(json.loads(manifest.read_text())['id'])
            continue
        local_plan = plan.model_copy(deep=True)
        local_plan.shots = [local_plan.shots[index]]
        offset = local_plan.shots[0].start
        local_plan.duration = local_plan.shots[0].end-offset
        local_plan.shots[0].start,local_plan.shots[0].end = 0,local_plan.duration
        for cue in local_plan.shots[0].narration:
            cue.start,cue.end = cue.start-offset,cue.end-offset
        local_layout = layouts.shots[index].model_copy(deep=True)
        local_layout.shot_index = 0
        scene = build_scene(UnityLayouts(shots=[local_layout]),local_plan,catalog,draft)
        scene.width,scene.height = 360,640
        job = jobs.submit(scene,'preview',config.assets_dir())
        write_json(manifest,{'id':job['id'],'shot':index+1})
        preview_jobs.append(job['id'])
        print(json.dumps({'refined_shot':index+1,'preview_job':job['id']}),flush=True)
    while True:
        states = [jobs.status(jid) for jid in preview_jobs]
        print(json.dumps([{'id':s['id'],'state':s['state']} for s in states]),flush=True)
        if any(s['state']=='failed' for s in states):
            raise RuntimeError(str([s.get('error') for s in states if s['state']=='failed']))
        if all(s['state']=='completed' for s in states):
            return
        time.sleep(5)


if __name__ == '__main__':
    if '--audio-only' in sys.argv:
        prepare_audio()
    elif '--export-audio' in sys.argv:
        export_prepared_audio()
    elif '--finish-foley' in sys.argv:
        finish_foley()
    elif '--preview-first' in sys.argv:
        preview_first()
    elif '--preview-shot' in sys.argv:
        revision = sys.argv[sys.argv.index('--revision')+1] if '--revision' in sys.argv else ''
        preview_first(int(sys.argv[sys.argv.index('--preview-shot')+1])-1,revision)
    elif '--repair-roof' in sys.argv:
        repair_roof_connection()
    elif '--export-editables' in sys.argv:
        export_editables()
    elif '--refine-views' in sys.argv:
        refine_requested_views()
    else:
        main()
