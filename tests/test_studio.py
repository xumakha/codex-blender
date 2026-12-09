import struct
import json
import subprocess
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from starlette.testclient import TestClient

from codex_blender import config, studio, library, jobs, audio, credentials
from codex_blender.models import SceneSpec, VideoPlan, ShotDesign
from codex_blender.webapp import app

HEADERS={"X-Studio-Request":"1"}


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config.OUTPUTS.mkdir(exist_ok=True)

    def setUp(self):
        self.enterContext(patch('codex_blender.runtime_skills.context_for', return_value=''))
        self.enterContext(patch('codex_blender.visual_validation.review_prepared_shot',
            side_effect=lambda pid,draft,root,plan,brief,design,*args: (design, [])))
        config.OUTPUTS.mkdir(exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=config.ROOT/"outputs")
        self.root=Path(self.tmp.name)
        self.assets=self.root/"assets"
        self.assets.mkdir()
        self.data=self.root/"data"
        self.patches=[patch.object(config,"DATA",self.data),patch.object(studio,"DATA",self.data),
                      patch.object(credentials,'ENV_FILE',self.root/'.env'),
                      patch.object(library,"DATA",self.data),patch.object(config,"ASSETS",self.assets),
                      patch.object(library,"ASSETS",self.assets)]
        for item in self.patches:item.start()
        self.client=TestClient(app,headers=HEADERS)

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):item.stop()
        # The temporary root is created directly beneath the workspace outputs directory.
        assert self.root.resolve().is_relative_to(config.ROOT.resolve())
        self.tmp.cleanup()

    def test_ui_and_persistent_project(self):
        self.assertEqual(self.client.get('/').status_code,200)
        p=self.client.post('/api/projects',json={}).json()
        draft=p['draft'];draft['title']='Dự án kiểm thử';draft['prompt']='một chiếc hộp xanh'
        saved=self.client.put('/api/projects/'+p['id'],json=draft)
        self.assertEqual(saved.status_code,200)
        self.assertEqual(self.client.get('/api/projects/'+p['id']).json()['draft']['title'],'Dự án kiểm thử')

    def test_shutdown_requires_confirmation_and_acknowledges_before_stopping(self):
        with patch('codex_blender.webapp.schedule_shutdown') as stop:
            self.assertIn('shutdown_server',self.client.get('/api/bootstrap').json()['capabilities'])
            self.assertEqual(self.client.get('/api/server/shutdown').status_code,404)
            self.assertEqual(self.client.post('/api/server/shutdown',json={}).status_code,400)
            self.assertEqual(self.client.post('/api/server/shutdown',json={'confirm':True},headers={'X-Studio-Request':''}).status_code,403)
            stop.assert_not_called()
            response=self.client.post('/api/server/shutdown',json={'confirm':True})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json(),{'state':'stopping'})
            stop.assert_called_once_with()

    def test_delete_project_removes_listing_and_preserves_saved_files(self):
        self.assertIn('delete_project',self.client.get('/api/bootstrap').json()['capabilities'])
        first=studio.create_project(studio.Draft(title='Delete me'))
        other=studio.create_project(studio.Draft(title='Keep me'))
        path=studio.project_path(first['id'])
        (path/'checkpoint.json').write_text('saved progress')
        response=self.client.delete('/api/projects/'+first['id'])
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['deleted'],first['id'])
        self.assertEqual([p['id'] for p in self.client.get('/api/projects').json()],[other['id']])
        self.assertFalse(path.exists())
        self.assertEqual((self.data/'deleted-projects'/first['id']/'checkpoint.json').read_text(),'saved progress')
        self.assertEqual(self.client.delete('/api/projects/'+first['id']).status_code,400)
        self.assertEqual(self.client.delete('/api/projects/invalid').status_code,400)

    def test_delete_allows_active_paused_and_failed_projects(self):
        for state in ('planning','preparing_audio','exporting','paused'):
            project=studio.create_project()
            studio.save_project(project['id'],state=state)
            with patch.object(studio,'stop_project_processes') as stop:
                response=self.client.delete('/api/projects/'+project['id'])
            self.assertEqual(response.status_code,200,response.text)
            stop.assert_called_once()
            with self.assertRaises(studio.ProjectDeleted):
                studio.checkpoint(project['id'])
        for state in ('queued','rendering','encoding','pausing','paused'):
            project=studio.create_project()
            studio.save_project(project['id'],state='ready',current_job='f'*32)
            with patch.object(studio,'status',return_value={'state':state}), \
                 patch.object(studio,'stop_project_processes') as stop:
                self.assertEqual(self.client.delete('/api/projects/'+project['id']).status_code,200)
            self.assertEqual(stop.call_args.args[1],['f'*32])

    def test_deleted_project_cannot_publish_or_restart_and_shared_jobs_are_preserved(self):
        project=studio.create_project()
        other=studio.create_project()
        for item in (project,other):
            studio.save_project(item['id'],current_job='f'*32,jobs=['f'*32])
        with patch.object(studio,'stop_project_processes') as stop:
            studio.delete_project(project['id'])
        self.assertEqual(stop.call_args.args[1],[])
        with self.assertRaises(studio.ProjectDeleted):
            studio.save_project(project['id'],state='ready')
        with self.assertRaises(studio.ProjectDeleted):
            studio.start_plan(project['id'])

    def test_delete_survives_windows_open_file_handles(self):
        project=studio.create_project()
        path=studio.project_path(project['id'])
        with patch.object(Path,'rename',side_effect=PermissionError('Open log')), \
             patch.object(studio,'stop_project_processes'):
            studio.delete_project(project['id'])
        self.assertTrue(path.exists())
        self.assertEqual(studio.projects(),[])
        with self.assertRaises(studio.ProjectDeleted):studio.checkpoint(project['id'])

    def test_create_project_uses_supplied_name(self):
        response=self.client.post('/api/projects',json={'draft':{'title':'Câu chuyện mới'}})
        self.assertEqual(response.status_code,201)
        self.assertEqual(response.json()['draft']['title'],'Câu chuyện mới')

    def test_api_returns_json_for_missing_routes_and_unhandled_failures(self):
        response=self.client.get('/api/unknown-feature')
        self.assertEqual(response.status_code,404)
        self.assertIn('start-studio.cmd',response.json()['error'])
        response=self.client.patch('/api/library',json={})
        self.assertEqual(response.status_code,405)
        self.assertIsInstance(response.json()['error'],str)
        with patch.object(library,'catalog',side_effect=TypeError('internal-test-detail')),patch('codex_blender.webapp.LOGGER.exception'):
            response=self.client.get('/api/library')
        self.assertEqual(response.status_code,500)
        self.assertIn('request_id',response.json())
        self.assertNotIn('internal-test-detail',response.text)

    def test_bootstrap_identifies_loaded_server_revision(self):
        from codex_blender.webapp import SERVER_REVISION
        response=self.client.get('/api/bootstrap')
        self.assertEqual(response.json()['server_revision'],SERVER_REVISION)
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(self.client.get('/app.js').headers['cache-control'],'no-cache')

    def test_health_does_not_load_library_projects_or_voices(self):
        from codex_blender.webapp import SERVER_REVISION
        with patch.object(library, 'catalog', side_effect=AssertionError('No asset scan')), \
             patch.object(studio, 'projects', side_effect=AssertionError('No project scan')), \
             patch('codex_blender.webapp.voice_options', side_effect=AssertionError('No voice scan')):
            response = self.client.get('/api/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'application': 'frame-studio', 'server_revision': SERVER_REVISION,
        })
        self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_health_stays_responsive_during_bootstrap_library_scan(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        scanning, release = threading.Event(), threading.Event()
        def slow_catalog():
            scanning.set()
            if not release.wait(5):
                raise RuntimeError('Test did not release the library scan')
            return []
        with patch.object(library, 'catalog', side_effect=slow_catalog), self.client:
            with ThreadPoolExecutor(max_workers=2) as pool:
                bootstrap = pool.submit(self.client.get, '/api/bootstrap')
                try:
                    self.assertTrue(scanning.wait(5))
                    health = pool.submit(self.client.get, '/api/health').result(timeout=2)
                    self.assertEqual(health.status_code, 200)
                finally:
                    release.set()
                self.assertEqual(bootstrap.result(timeout=5).status_code, 200)

    def test_elevenlabs_key_is_saved_used_and_never_returned(self):
        from codex_blender import credentials
        with patch.dict(os.environ, {'ELEVENLABS_API_KEY': ''}):
            endpoint = '/api/credentials/elevenlabs'
            self.assertFalse(self.client.get(endpoint).json()['configured'])
            self.assertEqual(self.client.post(endpoint, json={'api_key': 'bad key'}).status_code, 400)
            response = self.client.post(endpoint, json={'api_key': 'test-secret'})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['configured'])
            self.assertEqual(credentials.elevenlabs_key(), 'test-secret')
            for url in [endpoint, '/api/bootstrap', '/api/library']:
                self.assertNotIn('test-secret', self.client.get(url).text)
            self.assertEqual(self.client.post(endpoint, json={'api_key': ''}, headers={'Origin': 'https://example.com'}).status_code, 403)
            self.assertFalse(self.client.delete(endpoint).json()['configured'])
            self.assertFalse((self.data / 'credentials.json').exists())

    def test_elevenlabs_key_id_cannot_replace_existing_secret(self):
        from codex_blender import credentials
        credentials.save_elevenlabs('sk_test-existing')
        response=self.client.post('/api/credentials/elevenlabs',json={'api_key':'a'*64})
        self.assertEqual(response.status_code,400)
        self.assertIn('ID của API key',response.json()['error'])
        self.assertEqual(credentials.elevenlabs_key(),'sk_test-existing')
        (self.data/'credentials.json').write_text(json.dumps({'elevenlabs_api_key':'a'*64}))
        result=self.client.get('/api/credentials/elevenlabs').json()
        self.assertFalse(result['configured'])
        self.assertIn('warning',result)
        self.assertNotIn('a'*64,json.dumps(result))

    def test_library_upload_and_folder_switch(self):
        response=self.client.post('/api/uploads',data={'category':'references'},files={'file':('mood.png',b'png-test','image/png')})
        self.assertEqual(response.status_code,200,response.text)
        name=response.json()['path']
        self.assertEqual(self.client.get('/api/assets/file',params={'path':name}).content,b'png-test')
        self.assertEqual(self.client.get('/api/assets/file',params={'path':'../settings.json'}).status_code,400)
        other=self.root/'other';other.mkdir()
        self.assertEqual(self.client.post('/api/settings',json={'assets_directory':str(other)}).status_code,200)
        self.assertEqual(config.assets_dir(),other)
        self.assertTrue((self.assets/name).exists())
        self.assertEqual(self.client.get('/api/library').json()['assets'],[])

    def test_cross_origin_and_unknown_files_rejected(self):
        self.assertEqual(self.client.post('/api/projects',json={},headers={'Origin':'https://example.com'}).status_code,403)
        plain=TestClient(app)
        self.assertEqual(plain.post('/api/projects',json={}).status_code,403)
        response=self.client.post('/api/uploads',data={'category':'models'},files={'file':('malicious.blend',b'bad')})
        self.assertEqual(response.status_code,400)

    def test_references_reach_asset_preparation_then_screenplay_and_scene(self):
        document=json.dumps({'asset':{'version':'2.0'},'meshes':[{'primitives':[]}]}).encode()
        document+=b' '*((-len(document))%4)
        (self.assets/'box.glb').write_bytes(struct.pack('<4sIII4s',b'glTF',2,20+len(document),len(document),b'JSON')+document)
        image=self.assets/'reference.png';image.write_bytes(b'image')
        p=studio.create_project(studio.Draft(prompt='Hộp xanh',references=['reference.png'],voice_id=audio.ELEVENLABS_VOICE_ID))
        captured={};stages=[]
        def fake_run(cmd,**kwargs):
            captured['cmd']=cmd;captured['task']=kwargs['input']
            output=Path(cmd[cmd.index('-o')+1])
            stages.append(output.name.split('-')[0])
            if output.name.startswith('assets-audit-'):
                from codex_blender.inventory_planning import InventoryAudit
                value=InventoryAudit()
            elif output.name.startswith('assets-'):
                from codex_blender.asset_preparation import AssetPreparation
                value=AssetPreparation(requirements=[{'id':'box','label':'Box','source':'Hộp xanh','role':'prop','reason':'Matching blue box','objects':[{'name':'box','kind':'model','asset':'box.glb','location':[0,0,0]}]}])
            elif output.name.startswith('screenplay-'):
                from codex_blender.director import ScreenplayPlan
                from tests.screenplay_fixtures import screenplay_value
                value=ScreenplayPlan(title='The blue box turns around',project_name='HỘP XANH',duration=12,style='Library',shots=[{'title':'Rotate','start':0,'end':12,'setting':'Studio','actions':['Rotate the box'],'elements':[{'id':'box','label':'Box','source':'Hộp xanh','role':'prop','appearance':'Blue box','construction':'asset','requirement_id':'box'}]}])
                task=json.loads(kwargs['input'].split('INPUT:\n',1)[1])
                if output.name.startswith('screenplay-outline-'):
                    captured['screenplay']=task
                elif output.name.startswith('screenplay-scenes-'):
                    captured['screenplay-scenes']=task
                value=screenplay_value(value,'Hộp xanh',task,output.name.rsplit('-',1)[0])
            else:
                from codex_blender.prepared_layout import PreparedShotLayout
                value=PreparedShotLayout(object_edits=[{'name':'box','keyframes':[{'time':12,'rotation':[0,0,90]}]}],bindings=[{'action_index':0,'objects':['box'],'elements':['box'],'start':0,'end':12}],element_bindings=[{'element_id':'box','objects':['box']}])
            output.write_text(value.model_dump_json(),encoding='utf-8')
            class Result:returncode=0
            return Result()
        with patch('codex_blender.director.codex_command',return_value=['codex']),patch.object(studio.subprocess,'run',side_effect=fake_run),patch.object(studio,'render_project') as render:
            studio.plan_scene(p['id'],studio.Draft.model_validate(p['draft']),self.assets,auto_render=True)
            render.assert_called_once_with(p['id'],'video')
        saved=studio.read_project(p['id'])
        self.assertEqual(saved['state'],'ready',saved.get('error'))
        self.assertEqual(stages,['assets','assets','screenplay','screenplay','shot'])
        self.assertTrue(saved['asset_preparation']['ready'])
        self.assertEqual(saved['draft']['title'], 'HỘP XANH')
        self.assertEqual(saved['draft']['scene']['title'], 'The blue box turns around')
        self.assertEqual(saved['draft']['scene']['project_name'], 'HỘP XANH')
        self.assertIn(str(image),captured['cmd'])
        self.assertIn('art-direction references',captured['task'])
        self.assertEqual(saved['draft']['scene']['shots'][0]['objects'][0]['name'],'box')
        self.assertEqual(saved['draft']['duration'],12)
        voice_task=captured['screenplay']
        self.assertEqual(voice_task['preferred_voice_id'],audio.ELEVENLABS_VOICE_ID)
        # The outline has no voice field; scene scripts choose and validate voices.
        self.assertNotIn('voices',voice_task)
        scene_task=captured['screenplay-scenes']
        self.assertEqual(scene_task['preferred_voice_id'],audio.ELEVENLABS_VOICE_ID)
        self.assertIn(audio.ELEVENLABS_VOICE_ID,{voice['id'] for voice in scene_task['voices']})
        task=json.loads(captured['task'].split('INPUT:\n',1)[1])
        self.assertNotIn('support_assets',task)
        self.assertNotIn('duration',task)
        self.assertNotIn('script',task)
        rendered=studio.scene_for_render(studio.Draft.model_validate(saved['draft']))
        self.assertEqual(rendered.duration,12)
        self.assertEqual(rendered.shots[0].objects[0].keyframes[0].time,12)

    def test_references_reach_screenplay_and_shot_and_preview_reaches_review(self):
        image = self.assets / 'reference.png'
        image.write_bytes(b'image')
        preview = self.assets / 'preview.png'
        preview.write_bytes(b'preview fixture')
        p = studio.create_project(studio.Draft(generation_workflow='direct', asset_generation_mode='full_ai', prompt='Hộp xanh', references=['reference.png'], voice_id=audio.ELEVENLABS_VOICE_ID))
        requests = {}

        def fake_run(cmd, **kwargs):
            output = Path(cmd[cmd.index('-o') + 1])
            stage = output.name.rsplit('-', 1)[0]
            requests[stage] = (cmd, json.loads(kwargs['input'].split('INPUT:\n', 1)[1]))
            if stage.startswith('screenplay'):
                from tests.screenplay_fixtures import screenplay_value
                value = VideoPlan(title='The blue box turns around', project_name='HỘP XANH', duration=12, style='Soft voxel', shots=[
                    {'title': 'Rotate', 'start': 0, 'end': 12, 'setting': 'Studio', 'actions': ['Rotate the box'],
                     'elements': [{'id': 'box', 'label': 'Box', 'source': 'Hộp xanh', 'role': 'prop', 'appearance': 'Blue box'}]}])
                value=screenplay_value(value,'Hộp xanh',requests[stage][1],stage)
            elif stage == 'shot-01':
                value = ShotDesign(objects=[{'name': 'box', 'kind': 'cube', 'keyframes': [{'time': 12, 'rotation': [0, 0, 90]}]}],
                                   bindings=[{'action_index': 0, 'objects': ['box'], 'elements': ['box'], 'start': 0, 'end': 12}],
                                   element_bindings=[{'element_id': 'box', 'objects': ['box']}])
            else:
                value = {'issues': [], 'warnings': []}
            output.write_text(json.dumps(value) if isinstance(value, dict) else value.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(cmd, 0)

        report = ({'visible_times': {'box': [0]}, 'images': []}, [preview])
        with patch('codex_blender.director.codex_command', return_value=['codex']), \
             patch('codex_blender.director.blender_command', return_value=['blender']), \
             patch('codex_blender.director.render_shot_review', return_value=report), \
             patch.object(studio.subprocess, 'run', side_effect=fake_run), patch.object(studio, 'render_project') as render:
            studio.plan_scene(p['id'], studio.Draft.model_validate(p['draft']), self.assets, auto_render=True)
            render.assert_called_once_with(p['id'], 'video')
        saved = studio.read_project(p['id'])
        self.assertEqual(saved['state'], 'ready', saved.get('error'))
        self.assertEqual(list(requests), ['screenplay-outline', 'screenplay-scenes-scene_01', 'shot-01', 'shot-01-review'])
        self.assertIn(str(image), requests['screenplay-outline'][0])
        self.assertIn(str(image), requests['screenplay-scenes-scene_01'][0])
        self.assertIn(str(image), requests['shot-01'][0])
        self.assertEqual(requests['shot-01-review'][0].count('-i'), 1)
        self.assertIn(str(preview), requests['shot-01-review'][0])
        self.assertEqual(saved['generation']['generated'], 1)
        self.assertEqual(saved['draft']['title'], 'HỘP XANH')
        self.assertEqual(saved['draft']['scene']['title'], 'The blue box turns around')
        self.assertEqual(saved['draft']['scene']['project_name'], 'HỘP XANH')
        task = requests['screenplay-outline'][1]
        self.assertEqual(task['preferred_voice_id'], audio.ELEVENLABS_VOICE_ID)
        self.assertNotIn('voices', task)
        self.assertNotIn('duration', task)
        scene_task = requests['screenplay-scenes-scene_01'][1]
        self.assertIn(audio.ELEVENLABS_VOICE_ID, {voice['id'] for voice in scene_task['voices']})
        rendered = studio.scene_for_render(studio.Draft.model_validate(saved['draft']))
        self.assertEqual(rendered.duration, 12)
        self.assertEqual(rendered.shots[0].objects[0].keyframes[0].time, 12)


    def test_legacy_script_merges_without_losing_content(self):
        draft=studio.Draft(prompt='Idea',script='Full script')
        self.assertEqual(draft.prompt,'Idea\n\nFull script')
        self.assertEqual(draft.script,'')
        self.assertEqual(studio.Draft.model_validate(draft.model_dump()).prompt,draft.prompt)
        long_draft=studio.Draft(prompt='a'*20000,script='b'*50000)
        SceneSpec(prompt=long_draft.prompt,objects=[{'name':'box','kind':'cube'}])

    def test_plan_endpoint_requests_automatic_video_render(self):
        p=studio.create_project(studio.Draft(prompt='A moving box'))
        with patch.object(studio.POOL,'submit') as submit:
            response=self.client.post('/api/projects/'+p['id']+'/plan',json={'auto_render':True})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['state'],'planning')
        self.assertTrue(submit.call_args.args[-2])

    def test_elevenlabs_voice_is_listed_saved_and_available_for_preview(self):
        voices=self.client.get('/api/bootstrap').json()['voices']
        selected=next(voice for voice in voices if voice['id']==audio.ELEVENLABS_VOICE_ID)
        self.assertEqual(selected['provider'],'elevenlabs')
        p=studio.create_project()
        draft=p['draft'];draft['voice_id']=audio.ELEVENLABS_VOICE_ID
        saved=self.client.put('/api/projects/'+p['id'],json=draft)
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(self.client.get('/api/projects/'+p['id']).json()['draft']['voice_id'],audio.ELEVENLABS_VOICE_ID)
        with patch.dict(os.environ,{'ELEVENLABS_API_KEY':''}):
            response=self.client.post('/api/voice-preview',json={'voice':audio.ELEVENLABS_VOICE_ID,'text':'Xin chào!'})
        self.assertEqual(response.status_code,400)
        self.assertIn('ELEVENLABS_API_KEY',response.json()['error'])

    def test_edge_preview_reuses_success_only_for_matching_voice_rate_and_text(self):
        import codex_blender.webapp as webapp
        async def generate(text,voice,rate,destination):
            destination.write_bytes(b'generated audio')
        body={'voice':'vi-VN-NamMinhNeural','text':'Xin chào!','rate':0}
        with patch.object(webapp,'synthesize_narration',side_effect=generate) as synthesize:
            first=self.client.post('/api/voice-preview',json=body)
            self.assertEqual(first.status_code,200,first.text)
            second=self.client.post('/api/voice-preview',json=body)
            self.assertEqual(first.json()['path'],second.json()['path'])
            self.assertEqual(synthesize.call_count,1)
            for change in [{'rate':20},{'text':'Nội dung khác'},{'voice':'vi-VN-HoaiMyNeural'}]:
                result=self.client.post('/api/voice-preview',json={**body,**change})
                self.assertEqual(result.status_code,200,result.text)
                self.assertNotEqual(first.json()['path'],result.json()['path'])
            self.assertEqual(synthesize.call_count,4)
            (self.assets/first.json()['path']).write_bytes(b'')
            result=self.client.post('/api/voice-preview',json=body)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(synthesize.call_count,5)

    def test_retime_and_audio_configuration(self):
        scene=SceneSpec(duration=5,objects=[{'name':'box','kind':'cube','keyframes':[{'time':5,'rotation':[0,0,90]}]}])
        draft=studio.Draft(scene=scene,duration=10,voice_mode='upload',voice_file='voice.wav',music='music.wav',voice_volume=.8,music_volume=.15)
        (self.assets/'voice.wav').write_bytes(b'uploaded audio fixture')
        with patch.object(audio,'audio_duration',return_value=8):
            result=studio.scene_for_render(draft)
        self.assertEqual(result.objects[0].keyframes[0].time,10)
        self.assertEqual(result.voice_audio,'voice.wav')
        self.assertEqual(result.audio_mode,'full')
        self.assertFalse(result.speech_enabled)
        self.assertFalse(result.use_timed_voice)
        self.assertEqual(result.voice_volume,.8)
        self.assertEqual(result.music,'music.wav')
        self.assertEqual(result.music_volume,.15)

    def test_retry_endpoint_uses_saved_job_without_replanning(self):
        p=studio.create_project(studio.Draft(prompt='Keep this prompt'))
        studio.save_project(p['id'],current_job='a'*32,jobs=['a'*32])
        failed={'id':'a'*32,'state':'failed','mode':'video'}
        saved_job=self.root/'retry-job';saved_job.mkdir()
        (saved_job/'scene.json').write_text(SceneSpec(ground=False,objects=[{'name':'group','kind':'empty'}]).model_dump_json(),encoding='utf-8')
        with patch.object(studio,'status',return_value=failed),patch.object(studio,'retry') as retry,patch.object(studio,'job_path',return_value=saved_job):
            response=self.client.post('/api/projects/'+p['id']+'/retry',json={})
        self.assertEqual(response.status_code,200,response.text)
        retry.assert_called_once_with('a'*32)
        self.assertEqual(response.json()['draft']['prompt'],'Keep this prompt')

    def test_structured_output_preserves_title_property(self):
        schema=studio.strict_schema(SceneSpec.model_json_schema())
        self.assertIn('title',schema['properties'])
        self.assertIn('title',schema['required'])
        self.assertNotIn('prefixItems',schema['$defs']['Camera']['properties']['location'])

    def test_pause_resume_api_and_paused_project_remains_busy(self):
        p=studio.create_project()
        jid='d'*32
        path=self.root/'jobs'/jid
        path.mkdir(parents=True)
        jobs.write_json(path/'status.json',{'id':jid,'state':'rendering','mode':'video','frames_total':120})
        studio.save_project(p['id'],current_job=jid,jobs=[jid],state='ready')
        with patch.object(jobs,'OUTPUTS',path.parent):
            url='/api/projects/'+p['id']
            response=self.client.post(url+'/control/pause',json={})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['job']['state'],'pausing')
            (path/'.paused').touch()
            self.assertEqual(self.client.get(url).json()['job']['state'],'paused')
            self.assertEqual(self.client.put(url,json=p['draft']).status_code,400)
            self.assertEqual(self.client.post(url+'/render',json={'mode':'video'}).status_code,400)
            response=self.client.post(url+'/control/resume',json={})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['job']['state'],'rendering')
            self.assertEqual(self.client.post(url+'/control/unknown',json={}).status_code,400)

    def test_settings_do_not_retarget_existing_jobs(self):
        with patch.object(jobs,'OUTPUTS',self.root/'jobs'),patch.object(jobs,'blender_command',return_value=['blender']),patch.object(jobs.subprocess,'Popen'):
            result=jobs.submit(SceneSpec(objects=[{'name':'box','kind':'cube'}]))
            old=Path(result['output_directory'])/'status.json'
            self.assertEqual(json.loads(old.read_text())['assets_directory'],str(self.assets))
            other=self.root/'new-assets';other.mkdir();library.set_directory(str(other))
            self.assertEqual(json.loads(old.read_text())['assets_directory'],str(self.assets))


if __name__=='__main__':unittest.main()
