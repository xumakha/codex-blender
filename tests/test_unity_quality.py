import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from codex_blender.models import SceneSpec,Shot,Object,NodeTrack,Keyframe
from codex_blender.studio import Draft
from codex_blender import unity_quality as quality


class UnityQualityTests(unittest.TestCase):
    def test_visual_cache_tracks_nonidentity_node_aliases_only(self):
        original=quality.visual_key(self.scene,self.assets)
        sidecar=self.model.with_suffix('.unity.json')
        metadata=json.loads(sidecar.read_text())
        metadata['node_aliases']={'arm':'arm'}
        sidecar.write_text(json.dumps(metadata))
        self.assertEqual(quality.visual_key(self.scene,self.assets),original)
        metadata['node_aliases']={'arm':'arm.002'}
        sidecar.write_text(json.dumps(metadata))
        self.assertNotEqual(quality.visual_key(self.scene,self.assets),original)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.assets=self.root/'assets';self.assets.mkdir()
        payload=json.dumps({'asset':{'version':'2.0','generator':'test'},'meshes':[{'primitives':[]}],
                            'nodes':[{'name':'arm'},{'name':'arm.002'}]}).encode()
        payload+=b' '*(-len(payload)%4)
        self.model=self.assets/'hero.glb'
        self.model.write_bytes(struct.pack('<4sIII4s',b'glTF',2,20+len(payload),len(payload),b'JSON')+payload)
        self.model.with_suffix('.unity.json').write_text('{"nodes":["arm"],"rigs":{}}')
        self.catalog={'hero':{'asset':'hero.glb','name':'Hero','bounds':[[0,0,0],[1,1,2]],'nodes':['arm'],'rigs':{}}}
        self.scene=SceneSpec(renderer='unity',title='Test',duration=4,fps=30,shots=[
            Shot(title='One',start=0,end=2,setting='Room',actions=[],ground=False,
                 objects=[Object(name='hero',kind='model',asset='hero.glb')],
                 node_tracks=[NodeTrack(object='hero',node='arm',keyframes=[Keyframe(time=0,rotation=(0,0,0)),Keyframe(time=2,rotation=(80,0,0))])]),
            Shot(title='Two',start=2,end=4,setting='Room',actions=[],ground=False,
                 objects=[Object(name='hero',kind='model',asset='hero.glb')])])
        self.draft=Draft(renderer='unity',scene=self.scene,voice_mode='none',max_repair_attempts=1)
        self.output=self.root/'preview';(self.output/'review').mkdir(parents=True)
        self.real_preview=quality._preview
        for index in range(2):
            for fraction in [0,.25,.5,.75,.99]:
                file=self.output/'review'/f'shot_{index+1:02d}_{fraction:.2f}.png'
                Image.new('RGB',(18,32),'orange').save(file)
                Path(str(file)+'.pose.json').write_text(json.dumps({'time':2*fraction,'objects':[],'joints':[]}))
        for target,kwargs in [
            ('codex_blender.studio.project_path',{'return_value':self.root}),
            ('codex_blender.studio.save_project',{}),
            ('codex_blender.process_control.checkpoint',{}),
            ('codex_blender.progress.update',{}),
            ('codex_blender.unity_quality._preview',{'return_value':self.output})]:
            p=patch(target,**kwargs);self.addCleanup(p.stop);p.start()

    def test_failed_review_blocks_export_when_automatic_repairs_disabled(self):
        self.draft.auto_repair=False
        def planner(pid,draft,root,schema,task,*args,**kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],issues=['Required actor model is entirely absent'])])
        with patch('codex_blender.director.call_planner',side_effect=planner):
            with self.assertRaisesRegex(ValueError,'chưa đạt'):
                quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertFalse(list(self.root.rglob('approved.json')))
        self.assertTrue(list(self.root.rglob('review.json')))

    def test_minor_contact_and_motion_warnings_do_not_trigger_repairs(self):
        self.scene.warnings=[f'Existing note {i}' for i in range(30)]
        def planner(pid,draft,root,schema,task,instructions,*args,**kwargs):
            self.assertIs(schema,quality.UnityQualityReview)
            self.assertIn('correct required objects are sufficient',instructions)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=[],warnings=['Hand contact and stepping could be improved'])])
        with patch('codex_blender.director.call_planner',side_effect=planner) as calls:
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual(calls.call_count,2)
        self.assertEqual(result.shots,self.scene.shots)
        self.assertTrue(result.warnings)
        self.assertEqual(len(result.warnings),30)
        self.assertTrue(list(self.root.rglob('approved.json')))

    def test_existing_strict_reviews_are_reclassified_once_without_rerender_or_geometry_changes(self):
        key=quality.visual_key(self.scene,self.assets)
        folder=self.root/'unity-quality'/key;folder.mkdir(parents=True)
        previous=quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=i,
            issues=['Feet hover and hand contact is imperfect']) for i in range(2)])
        (folder/'review.json').write_text(previous.model_dump_json())
        original_bytes=self.model.read_bytes()
        def planner(pid,draft,root,schema,task,instructions,*args,**kwargs):
            self.assertIn('existing_reviews',task)
            self.assertEqual(kwargs['images'],[])
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=i,
                warnings=['Minor foot and hand contact']) for i in range(2)])
        with patch('codex_blender.director.call_planner',side_effect=planner) as calls:
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
            quality.review_scene('project',self.draft,result,self.catalog,self.assets)
        calls.assert_called_once()
        self.assertEqual(self.model.read_bytes(),original_bytes)
        self.assertEqual(result.shots,self.scene.shots)
        self.assertTrue((folder/'review-strict.json').exists())
        self.assertTrue((folder/'approved.json').exists())

    def test_repairs_failed_shot_only_rechecks_it_and_preserves_narration_and_motion(self):
        reviews=[]
        def planner(pid,draft,root,schema,task,*args,**kwargs):
            if schema is quality.UnityRepairs:
                fixed=quality.UnityLayout.model_validate(task['failed_shots'][0]['previous'])
                fixed.camera.location=(1,-6,3)
                # A new preview may differ in pixels; unchanged accepted shots
                # still keep their object-presence decision and need no AI call.
                for file in (self.output/'review').glob('*.png'):
                    Image.new('RGB',(18,32),'blue').save(file)
                return quality.UnityRepairs(shots=[fixed])
            index=task['shot_index'];reviews.append(index)
            issues=['Offscreen actor'] if index==1 and reviews.count(1)==1 else []
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index,issues=issues)])
        with patch('codex_blender.director.call_planner',side_effect=planner):
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual(reviews,[0,1,1])
        self.assertEqual(result.shots[0],self.scene.shots[0])
        self.assertEqual(result.shots[1].camera.location,(1,-6,3))
        self.assertEqual(result.music,self.scene.music)
        self.assertEqual(result.duration,self.scene.duration)
        with patch('codex_blender.director.call_planner') as planner:
            self.assertEqual(quality.review_scene('project',self.draft,result,self.catalog,self.assets),result)
            self.assertEqual(quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets),result)
            planner.assert_not_called()

    def test_repair_cannot_modify_an_approved_shot_or_drop_a_failed_one(self):
        layouts=quality.layouts_from_scene(self.scene,self.catalog)
        repair=quality.UnityRepairs(shots=[layouts.shots[0]])
        with self.assertRaisesRegex(ValueError,'exactly the failed shots'):
            quality.replace_failed(self.scene,layouts,repair,[1],self.catalog,self.draft,self.assets)

    def test_visual_cache_invalidates_motion_and_source_changes_but_not_audio_volume(self):
        original=quality.visual_key(self.scene,self.assets)
        changed=self.scene.model_copy(deep=True);changed.voice_volume=.5
        self.assertEqual(quality.visual_key(changed,self.assets),original)
        sidecar=self.model.with_suffix('.unity.json')
        metadata=json.loads(sidecar.read_text());metadata['spatial']={'new':'annotation'}
        sidecar.write_text(json.dumps(metadata))
        self.assertEqual(quality.visual_key(changed,self.assets),original)
        changed.shots[0].node_tracks[0].keyframes[-1].rotation=(40,0,0)
        self.assertNotEqual(quality.visual_key(changed,self.assets),original)
        self.model.write_bytes(self.model.read_bytes().replace(b'test',b'next'))
        self.assertNotEqual(quality.visual_key(self.scene,self.assets),original)

    def test_layout_roundtrip_retains_static_hidden_assets(self):
        self.scene.shots[0].objects[0].visible=False
        layouts=quality.layouts_from_scene(self.scene,self.catalog)
        self.assertFalse(layouts.shots[0].placements[0].visible)
        self.assertEqual(layouts.shots[0].node_tracks,self.scene.shots[0].node_tracks)

    def test_pause_keeps_preview_job_checkpoint_and_requests_worker_pause(self):
        from codex_blender.process_control import ProcessPaused
        folder=self.root/'pending';folder.mkdir()
        with patch('codex_blender.jobs.submit',return_value={'id':'preview-job','state':'queued'}), \
             patch('codex_blender.jobs.status',return_value={'id':'preview-job','state':'rendering'}), \
             patch('codex_blender.jobs.control') as control, \
             patch('codex_blender.studio.read_project',return_value={'jobs':[]}), \
             patch('codex_blender.process_control.checkpoint',side_effect=ProcessPaused):
            with self.assertRaises(ProcessPaused):
                self.real_preview('project',self.scene,self.assets,folder)
            control.assert_called_once_with('preview-job','pause')
        self.assertEqual(json.loads((folder/'preview-job.json').read_text())['id'],'preview-job')

    def test_resume_reuses_paused_preview_without_submitting_a_second_job(self):
        folder=self.root/'pending';folder.mkdir()
        (folder/'preview-job.json').write_text('{"id":"preview-job"}')
        with patch('codex_blender.jobs.submit') as submit, \
             patch('codex_blender.jobs.status',side_effect=[{'state':'paused','id':'preview-job'},{'state':'completed'}]), \
             patch('codex_blender.jobs.control') as control, \
             patch('codex_blender.jobs.job_path',return_value=self.output):
            self.assertEqual(self.real_preview('project',self.scene,self.assets,folder),self.output)
            submit.assert_not_called()
            control.assert_called_once_with('preview-job','resume')

    def test_video_preparation_cannot_submit_video_when_quality_fails(self):
        from codex_blender import studio
        preparation={'requirements':[{'id':'hero','label':'Hero','source':'Actor','role':'character',
                       'reason':'Reuse','objects':[]}], 'constraints':[]}
        with patch('codex_blender.studio.read_project',return_value={'asset_preparation':preparation}), \
             patch('codex_blender.sounddesign.prepare_sound'), \
             patch('codex_blender.unity_assets.prepare',return_value=self.catalog), \
             patch('codex_blender.unity_quality.review_scene',side_effect=ValueError('Feet hover')), \
             patch('codex_blender.studio.submit') as submit, \
             patch('codex_blender.studio.save_project') as save:
            studio.prepare_and_render('project',self.draft,self.scene,self.assets,'video')
            submit.assert_not_called()
            self.assertEqual(save.call_args.kwargs['state'],'error')
            self.assertIn('Feet hover',save.call_args.kwargs['error'])

    def test_retry_quality_failure_resumes_video_preparation_not_a_completed_old_job(self):
        from codex_blender import studio
        project={'state':'error','pending_unity_video':{'mode':'video'},'current_job':'old-preview'}
        with patch('codex_blender.studio.read_project',return_value=project), \
             patch('codex_blender.studio.render_project',return_value={'state':'preparing_audio'}) as render, \
             patch('codex_blender.studio.retry') as retry:
            self.assertEqual(studio.retry_render('project')['state'],'preparing_audio')
            render.assert_called_once_with('project','video')
            retry.assert_not_called()


if __name__=='__main__':
    unittest.main()
