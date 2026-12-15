import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from codex_blender.models import SceneSpec,Shot,Object,NodeTrack,Keyframe,Camera
from codex_blender.studio import Draft
from codex_blender import unity_quality as quality


class UnityQualityTests(unittest.TestCase):
    def test_explicit_resume_rechecks_failed_evidence_once_and_retains_accepted_shots(self):
        self.draft.auto_repair = False
        def blocked(pid,draft,root,schema,task,*args,**kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=['Main action unreadable'] if task['shot_index']==0 else [])])
        with patch('codex_blender.director.call_planner',side_effect=blocked):
            with self.assertRaises(ValueError):
                quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        key=quality.visual_key(self.scene,self.assets)
        (self.root/'project.json').write_text(json.dumps({'draft':self.draft.model_dump(mode='json'),'unity_quality_recheck':
            {'id':'explicit-retry','visual_key':key,'shots':[0]}}))
        def reviewed(pid,draft,root,schema,task,*args,**kwargs):
            self.assertEqual(task['shot_index'],0)
            self.assertEqual(task['explicit_recheck'],'explicit-retry')
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=0)])
        with patch('codex_blender.director.call_planner',side_effect=reviewed) as calls:
            quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
            quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        calls.assert_called_once()
    def test_render_checks_required_instances_even_when_the_storyboard_signature_matches(self):
        from codex_blender import studio
        from codex_blender.models import GeometryElement
        from codex_blender.planning import signature
        self.scene.shots[1].elements = [GeometryElement(
            id='cargo', label='Cargo', source='Cargo', role='prop', appearance='Required cargo',
            construction='asset', requirement_id='cargo', asset_paths=['cargo.glb'])]
        cargo = self.assets/'cargo.glb'
        cargo.write_bytes(self.model.read_bytes())
        cargo.with_suffix('.unity.json').write_text(self.model.with_suffix('.unity.json').read_text())
        self.catalog['cargo'] = {**self.catalog['hero'], 'asset': 'cargo.glb'}
        self.draft.prompt = 'A required cargo instance'
        self.draft.source_signature = signature(self.draft)
        folder = self.root/'unity-preparation'
        folder.mkdir()
        (folder/'unity-asset-catalog.json').write_text(json.dumps(self.catalog))
        project = {'state': 'error', 'draft': self.draft.model_dump(mode='json'),
                   'asset_preparation': {'ready': True, 'requirements': [{'id': 'cargo'}]}}
        with patch.object(studio, 'read_project', return_value=project), \
             patch.object(studio, 'assets_dir', return_value=self.assets), \
             patch.object(studio, 'start_plan', return_value={'state': 'planning'}) as start, \
             patch.object(studio, 'submit') as submit:
            studio.render_project('project', 'video')
        start.assert_called_once_with('project', auto_render=True, render_mode='video')
        submit.assert_not_called()

    def test_render_resume_routes_a_stale_scene_through_the_current_storyboard(self):
        from codex_blender import studio
        from codex_blender.planning import signature
        self.draft.prompt = 'Requested storyboard'
        self.draft.source_signature = signature(self.draft)
        storyboard = quality._plan(self.scene, self.draft)
        storyboard.shots[1].setting = 'A revised second scene'
        project = {'state': 'error', 'draft': self.draft.model_dump(mode='json'),
                   'screenplay': storyboard.model_dump(mode='json')}
        with patch.object(studio, 'read_project', return_value=project), \
             patch.object(studio, 'start_plan', return_value={'state': 'planning'}) as start, \
             patch.object(studio, 'submit') as submit:
            result = studio.render_project('project', 'video')
        start.assert_called_once_with('project', auto_render=True, render_mode='video')
        submit.assert_not_called()
        self.assertEqual(result['state'], 'planning')

    def test_speech_duration_changes_do_not_restart_the_storyboard(self):
        from codex_blender import studio
        from codex_blender.planning import signature
        self.draft.prompt = 'Requested storyboard'
        self.draft.source_signature = signature(self.draft)
        storyboard = quality._plan(self.scene, self.draft)
        storyboard.duration *= 1.5
        for shot in storyboard.shots:
            shot.start *= 1.5
            shot.end *= 1.5
        project = {'state': 'ready', 'draft': self.draft.model_dump(mode='json'), 'jobs': [],
                   'asset_preparation': {'ready': True}, 'screenplay': storyboard.model_dump(mode='json')}
        with patch.object(studio, 'read_project', return_value=project), \
             patch.object(studio, 'assets_dir', return_value=self.assets), \
             patch.object(studio, 'start_plan') as start, \
             patch.object(studio, 'submit', return_value={'id': 'preview'}) as submit:
            studio.render_project('project', 'preview')
        start.assert_not_called()
        submit.assert_called_once()

    def test_new_storyboard_intent_cannot_reuse_a_whole_video_visual_approval(self):
        def planner(pid, draft, root, schema, task, *args, **kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'])])
        with patch('codex_blender.director.call_planner', side_effect=planner):
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        before = quality.visual_key(self.scene, self.assets)
        self.scene.shots[1].setting = 'A different intended setting'
        self.assertEqual(quality.visual_key(self.scene, self.assets), before)
        with patch('codex_blender.director.call_planner', side_effect=planner) as calls:
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(calls.call_args.args[4]['shot_index'], 1)

    def test_changed_narrated_message_rechecks_images_without_invalidating_geometry(self):
        from codex_blender.models import SpeechCue
        def planner(pid, draft, root, schema, task, *args, **kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'])])
        with patch('codex_blender.director.call_planner', side_effect=planner):
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        before = quality.visual_key(self.scene, self.assets)
        self.scene.shots[1].narration = [SpeechCue(start=2, end=4, text='A different explanation')]
        self.assertEqual(quality.visual_key(self.scene, self.assets), before)
        with patch('codex_blender.director.call_planner', side_effect=planner) as calls:
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(calls.call_args.args[4]['shot_index'], 1)

    def test_legacy_approval_is_migrated_from_its_actual_preview_storyboard(self):
        def planner(pid, draft, root, schema, task, *args, **kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'])])
        with patch('codex_blender.director.call_planner', side_effect=planner):
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        folder = self.root/'unity-quality'/quality.visual_key(self.scene, self.assets)
        job = self.root/'legacy-preview'
        job.mkdir()
        (job/'scene.json').write_text(self.scene.model_dump_json())
        (folder/'preview-job.json').write_text('{"id":"legacy-preview"}')
        for name in ('approved.json', 'review-policy.json'):
            path = folder/name
            data = json.loads(path.read_text())
            data.pop('contract')
            path.write_text(json.dumps(data))
        with patch('codex_blender.jobs.job_path', return_value=job), \
             patch('codex_blender.director.call_planner', side_effect=AssertionError('Retain proven approval')):
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.scene.shots[0].setting = 'Changed after the legacy preview'
        with patch('codex_blender.jobs.job_path', return_value=job), \
             patch('codex_blender.director.call_planner', side_effect=planner) as calls:
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(calls.call_args.args[4]['shot_index'], 0)

    def test_reordered_approved_shots_reuse_their_individual_decisions(self):
        def planner(pid, draft, root, schema, task, *args, **kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'])])
        with patch('codex_blender.director.call_planner', side_effect=planner):
            quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        reordered = self.scene.model_copy(deep=True)
        reordered.shots.reverse()
        for index, shot in enumerate(reordered.shots):
            shot.start, shot.end = index*2, (index+1)*2
        with patch('codex_blender.director.call_planner', side_effect=AssertionError('Reuse each unchanged shot')):
            quality.review_scene('project', self.draft, reordered, self.catalog, self.assets)

    def test_human_approval_cannot_override_a_new_storyboard_using_the_same_images(self):
        import hashlib
        plan = quality._plan(self.scene, self.draft)
        folder = self.root/'manual'
        review = folder/'shot-01/visual-review'
        review.mkdir(parents=True)
        image = self.output/'review/shot_01_0.00.png'
        record = {'reviewer': 'human', 'status': 'approved',
                  'task': {'shot_index': 0, 'brief': plan.shots[0].model_dump(mode='json')},
                  'images': [{'path': str(image), 'sha256': hashlib.sha256(image.read_bytes()).hexdigest()}],
                  'review': {'issues': [], 'warnings': []}}
        (review/'decision.json').write_text(json.dumps(record))
        failed = [quality.ShotReview(shot_index=0, issues=['Current main action is wrong'])]
        self.assertFalse(quality._human_reviews(folder, failed, plan)[0].issues)
        changed = plan.model_copy(deep=True)
        changed.shots[0].setting = 'A different requested scene'
        self.assertTrue(quality._human_reviews(folder, failed, changed)[0].issues)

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

    def test_measured_failure_overrides_pass_and_only_repairs_unapproved_shot(self):
        reviews = []
        def measure(index, width):
            for file in (self.output/'review').glob(f'shot_{index:02d}_*.png'):
                image = Image.open(file).convert('RGB')
                image.paste('green', (0, 0, 6, 15))
                image.save(file)
                pose = Path(str(file)+'.pose.json')
                data = json.loads(pose.read_text())
                data['objects'] = [dict(name='hero', screen_rect=[.2,.3,.2+width,.4])]
                pose.write_text(json.dumps(data))
        measure(1, .4)
        measure(2, .1)

        def planner(pid, draft, root, schema, task, *args, **kwargs):
            index = task['shot_index']
            if schema is quality.UnityShotRepair:
                self.assertEqual(index, 1)
                self.assertIn('screen share', task['issues'][0])
                measure(1, .1)  # New evidence must not retroactively fail approved work.
                measure(2, .4)
                return quality.UnityShotRepair(shot_index=index, camera=Camera(location=(1,-6,3)))
            reviews.append(index)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index, verdict='pass')])

        with patch('codex_blender.director.call_planner', side_effect=planner):
            result = quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(reviews, [0,1,1])
        self.assertEqual(result.shots[0], self.scene.shots[0])
        self.assertEqual(result.shots[1].camera.location, (1,-6,3))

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
            self.assertIn('correct function and readable action are required',instructions)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=[],warnings=['Hand contact and stepping could be improved'])])
        with patch('codex_blender.director.call_planner',side_effect=planner) as calls:
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual(calls.call_count,2)
        self.assertEqual(result.shots,self.scene.shots)
        self.assertTrue(result.warnings)
        self.assertEqual(len(result.warnings),30)
        self.assertTrue(list(self.root.rglob('approved.json')))

    def test_advisory_verdict_cannot_trigger_repairs_even_when_notes_are_in_issues(self):
        def planner(pid, draft, root, schema, task, *args, **kwargs):
            self.assertIs(schema, quality.UnityQualityReview)
            return quality.UnityQualityReview(shots=[quality.ShotReview(
                shot_index=task['shot_index'], verdict='advisory',
                issues=['Rough hand contact and a small gap in the secondary flow indicator'])])
        with patch('codex_blender.director.call_planner', side_effect=planner) as calls:
            result = quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(result.shots, self.scene.shots)
        self.assertIn('Rough hand contact', ' '.join(result.warnings))
        reports = list(self.root.glob('unity-quality/*/review.json'))
        self.assertTrue(reports)
        for row in json.loads(reports[0].read_text())['shots']:
            self.assertEqual(row['verdict'], 'advisory')
            self.assertFalse(row['issues'])
        self.assertTrue(list(self.root.rglob('approved.json')))

    def test_relaxed_policy_rechecks_failed_shots_and_keeps_old_approved_shots(self):
        from codex_blender import visual_validation
        self.draft.auto_repair = False
        def initial(pid, draft, root, schema, task, *args, **kwargs):
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=['Secondary detail cropped'] if task['shot_index'] == 1 else [])])
        with patch.object(quality, 'REVISION', 5), patch.object(visual_validation, 'REVIEW_POLICY', 3), \
             patch('codex_blender.director.call_planner', side_effect=initial):
            with self.assertRaises(ValueError):
                quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        def relaxed(pid, draft, root, schema, task, *args, **kwargs):
            self.assertEqual(task['shot_index'], 1)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=1,
                verdict='advisory', issues=['Secondary detail cropped'])])
        with patch('codex_blender.director.call_planner', side_effect=relaxed) as calls:
            result = quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        calls.assert_called_once()
        self.assertEqual(result.shots, self.scene.shots)
        self.assertTrue(list(self.root.rglob('approved.json')))

    def test_policy_upgrade_rechecks_actual_images_without_changing_geometry(self):
        key=quality.visual_key(self.scene,self.assets)
        folder=self.root/'unity-quality'/key;folder.mkdir(parents=True)
        previous=quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=i,
            issues=['Feet hover and hand contact is imperfect']) for i in range(2)])
        (folder/'review.json').write_text(previous.model_dump_json())
        original_bytes=self.model.read_bytes()
        def planner(pid,draft,root,schema,task,instructions,*args,**kwargs):
            self.assertIn('samples',task)
            self.assertEqual(len(kwargs['images']),1)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                warnings=['Minor foot and hand contact'])])
        with patch('codex_blender.director.call_planner',side_effect=planner) as calls:
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
            quality.review_scene('project',self.draft,result,self.catalog,self.assets)
        self.assertEqual(calls.call_count,2)
        self.assertEqual(self.model.read_bytes(),original_bytes)
        self.assertEqual(result.shots,self.scene.shots)
        self.assertTrue((folder/'review-policy.json').exists())
        self.assertTrue((folder/'approved.json').exists())

    def test_repairs_failed_shot_only_rechecks_it_and_preserves_narration_and_motion(self):
        reviews=[]
        def planner(pid,draft,root,schema,task,*args,**kwargs):
            if schema is quality.UnityShotRepair:
                self.assertEqual(task['shot_index'],1)
                self.assertIn('motion_geometry',task)
                self.assertEqual(kwargs['timeout_seconds'],180)
                self.assertEqual(len(kwargs['images']),1)
                fixed=Camera.model_validate(task['previous']['camera'])
                fixed.location=(1,-6,3)
                # A new preview may differ in pixels; unchanged accepted shots
                # still keep their object-presence decision and need no AI call.
                for file in (self.output/'review').glob('*.png'):
                    Image.new('RGB',(18,32),'blue').save(file)
                return quality.UnityShotRepair(shot_index=1,camera=fixed)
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

    def test_camera_patch_preserves_every_placement_track_label_and_binding(self):
        layout=quality.layouts_from_scene(self.scene,self.catalog).shots[0]
        before=layout.model_dump(mode='json')
        patch=quality.UnityShotRepair(shot_index=0,camera=Camera(location=(1,-6,3)))
        fixed=quality.apply_shot_repair(layout,patch,self.catalog)
        expected={**before,'camera':patch.camera.model_dump(mode='json')}
        self.assertEqual(fixed.model_dump(mode='json'),expected)
        self.assertEqual(layout.model_dump(mode='json'),before)

    def test_lighting_patch_changes_only_requested_lighting_and_accepts_zero_or_empty(self):
        layout = quality.layouts_from_scene(self.scene, self.catalog).shots[0]
        layout.lights = [quality.AreaLight(location=(1, -2, 3), energy=600)]
        before = layout.model_copy(deep=True)
        lights = [quality.AreaLight(location=(0, -4, 2), energy=2400, color='#FFE0AA')]
        patch = quality.UnityShotRepair(shot_index=0, ambient=.12, lights=lights)
        fixed = quality.apply_shot_repair(layout, patch, self.catalog)
        expected = before.model_copy(update={'ambient': .12, 'lights': lights})
        self.assertEqual(fixed, expected)
        self.assertEqual(layout, before)
        patch.lights[0].energy = 1
        self.assertEqual(fixed.lights[0].energy, 2400)
        cleared = quality.apply_shot_repair(layout,
            quality.UnityShotRepair(shot_index=0, ambient=0, lights=[]), self.catalog)
        self.assertEqual(cleared.ambient, 0)
        self.assertEqual(cleared.lights, [])

    def test_framing_suggestion_does_not_bypass_a_required_lighting_repair(self):
        reviews = []
        self.scene.shots[1].camera.projection = 'orthographic'
        for file in (self.output/'review').glob('shot_02_*.pose.json'):
            data = json.loads(file.read_text())
            data['objects'] = [{'screen_rect': [-.2, .2, 1.2, .8], 'nearest_depth': 2}]
            file.write_text(json.dumps(data))

        def planner(pid, draft, root, schema, task, *args, **kwargs):
            if schema is quality.UnityShotRepair:
                self.assertIn('framing_suggestion', task)
                self.assertEqual(len(task['samples']), 5)
                return quality.UnityShotRepair(shot_index=1, ambient=.12,
                    lights=[quality.AreaLight(location=(1, -3, 2), energy=3000)])
            index = task['shot_index']
            reviews.append(index)
            issues = ['Core lighting contrast unreadable'] if index == 1 and reviews.count(1) == 1 else []
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index, issues=issues)])

        with patch('codex_blender.director.call_planner', side_effect=planner):
            result = quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(reviews, [0, 1, 1])
        self.assertEqual(result.shots[0], self.scene.shots[0])
        self.assertEqual(result.shots[1].camera, self.scene.shots[1].camera)
        self.assertEqual(result.shots[1].ambient, .12)
        self.assertEqual(result.shots[1].lights[0].energy, 3000)

    def test_resume_supplies_prior_failed_correction_and_reports_actual_remaining_issue(self):
        from codex_blender.director import PlannerInterrupted
        from codex_blender.visual_validation import VisualReviewPending
        self.draft.max_repair_attempts = 2

        def first(pid, draft, root, schema, task, *args, **kwargs):
            if schema is quality.UnityShotRepair:
                return quality.UnityShotRepair(shot_index=1, ambient=.2)
            if task['shot_index'] == 1 and task['layout']['ambient'] == .2:
                raise PlannerInterrupted('Retained for resume')
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=['Main contrast missing'] if task['shot_index'] == 1 else [])])

        with patch('codex_blender.director.call_planner', side_effect=first):
            with self.assertRaises(VisualReviewPending):
                quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.draft.max_repair_attempts = 1

        def resumed(pid, draft, root, schema, task, *args, **kwargs):
            if schema is quality.UnityShotRepair:
                self.assertEqual(task['repair_history'][-1]['issues'], ['Main contrast missing'])
                self.assertEqual(task['repair_history'][-1]['repair']['ambient'], .2)
                return quality.UnityShotRepair(shot_index=1, ambient=.1)
            if schema is quality.UnityLayout:
                layout = quality.UnityLayout.model_validate(task['previous'])
                layout.ambient = .05
                return layout
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'],
                issues=['Window remains invisible'] if task['shot_index'] == 1 else [])])

        with patch('codex_blender.director.call_planner', side_effect=resumed):
            with self.assertRaisesRegex(ValueError, 'Cảnh 2: Window remains invisible.*review.json'):
                quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)

    def test_root_patch_adjusts_motion_without_dropping_visibility_or_node_keys(self):
        layout=quality.layouts_from_scene(self.scene,self.catalog).shots[0]
        layout.placements[0].location=(0,0,0)
        layout.placements[0].visible=False
        layout.placements[0].keyframes=[Keyframe(time=0,location=(0,0,0),scale=(1,1,1)),
                                        Keyframe(time=2,location=(1,0,0),scale=(2,2,2))]
        patch=quality.UnityShotRepair(shot_index=0,placements=[{
            'name':'hero','location':(2,3,0),'rotation':(0,0,0),'scale':(2,2,2)}])
        fixed=quality.apply_shot_repair(layout,patch,self.catalog)
        self.assertFalse(fixed.placements[0].visible)
        self.assertEqual(fixed.placements[0].keyframes[1].location,(3,3,0))
        self.assertEqual(fixed.placements[0].keyframes[1].scale,(4,4,4))
        self.assertEqual(fixed.node_tracks,layout.node_tracks)
        self.assertEqual(fixed.bindings,layout.bindings)
        self.assertEqual(fixed.camera,layout.camera)

    def test_patch_rejects_renames_substitutions_duplicates_and_nonpositive_scale(self):
        layout=quality.layouts_from_scene(self.scene,self.catalog).shots[0]
        edit={'name':'hero','location':(0,0,0),'rotation':(0,0,0),'scale':(1,1,1)}
        cases=[{'shot_index':1},
               {'placements':[{**edit,'requirement':'unrelated'}]},
               {'placements':[edit,edit]},
               {'placements':[{**edit,'scale':(-1,1,1)}]},
               {'placements':[{**edit,'name':'invented'}]}]
        for changes in cases:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                patch=quality.UnityShotRepair.model_validate({'shot_index':0,**changes})
                quality.apply_shot_repair(layout,patch,self.catalog)

    def test_repair_context_omits_unchanged_rig_geometry_and_unrelated_assemblies(self):
        self.catalog['hero'].update(rigs={'large':'retained locally'},nodes=['arm']*500,
                                    spatial={'large':'retained locally'},rig_geometry={'large':'retained locally'})
        self.catalog['unrelated']={'name':'Unrelated','asset':'unrelated.glb',
                                   'bounds':[[0,0,0],[100,100,100]],'nodes':[]}
        plan=quality._plan(self.scene,self.draft)
        layout=quality.layouts_from_scene(self.scene,self.catalog).shots[0]
        task=quality.repair_task(plan.shots[0],layout,['Missing actor'],self.catalog)
        self.assertEqual(set(task['assemblies']),{'hero'})
        self.assertEqual(set(task['assemblies']['hero']),{'name','bounds'})
        self.assertNotIn('narration',task['brief'])
        self.assertEqual(task['previous']['node_tracks'][0]['node'],'arm')

    def test_repair_geometry_keeps_authored_offset_when_rotating_a_placement(self):
        self.catalog['hero']['bounds'] = [[-1, -6, 0], [1, -4, 2]]
        layout = quality.layouts_from_scene(self.scene, self.catalog).shots[0]
        layout.placements[0].location = (3, -8, .2)
        layout.placements[0].rotation = (0, 0, 180)
        task = quality.repair_task(quality._plan(self.scene, self.draft).shots[0], layout, [], self.catalog)
        geometry = task['placement_geometry']['hero']
        self.assertEqual(geometry['local_bounds_center'], [0, -5, 1])
        for actual, expected in zip(geometry['rest_world_bounds'], [[2, -4, .2], [4, -2, 2.2]]):
            for value, target in zip(actual, expected):
                self.assertAlmostEqual(value, target)

    def test_quality_timeout_configuration_is_validated(self):
        with patch.dict(quality.os.environ,{'CODEX_UNITY_QUALITY_TIMEOUT_SECONDS':'60'}):
            self.assertEqual(quality.planner_timeout(),60)
        for value in ('0','-1','bad'):
            with self.subTest(value=value), \
                 patch.dict(quality.os.environ,{'CODEX_UNITY_QUALITY_TIMEOUT_SECONDS':value}), \
                 self.assertRaises(ValueError):
                quality.planner_timeout()

    def test_each_failed_shot_uses_a_separate_small_repair_request(self):
        reviews=[];repairs=[]
        def planner(pid,draft,root,schema,task,instructions,stage,validate,**kwargs):
            index=task['shot_index']
            if schema is quality.UnityShotRepair:
                repairs.append((index,stage))
                return quality.UnityShotRepair(shot_index=index,camera=Camera(location=(index+1,-6,3)))
            reviews.append(index)
            issues=['Missing actor'] if reviews.count(index)==1 else []
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index,issues=issues)])
        with patch('codex_blender.director.call_planner',side_effect=planner):
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual([index for index,_ in repairs],[0,1])
        self.assertNotEqual(repairs[0][1],repairs[1][1])
        self.assertEqual(result.shots[0].node_tracks,self.scene.shots[0].node_tracks)
        self.assertEqual(reviews,[0,1,0,1])

    def test_repair_timeout_reuses_saved_reviews_on_resume(self):
        from codex_blender.director import PlannerInterrupted
        reviews=[];repairs=0
        def planner(pid,draft,root,schema,task,*args,**kwargs):
            nonlocal repairs
            index=task['shot_index']
            if schema is quality.UnityShotRepair:
                repairs+=1
                if repairs==1:raise PlannerInterrupted('Timed out')
                return quality.UnityShotRepair(shot_index=index,camera=Camera(location=(1,-6,3)))
            reviews.append(index)
            issues=['Missing actor'] if index==1 and reviews.count(1)==1 else []
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index,issues=issues)])
        with patch('codex_blender.director.call_planner',side_effect=planner):
            with self.assertRaises(PlannerInterrupted):
                quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual(reviews,[0,1,1])
        self.assertEqual(result.shots[0],self.scene.shots[0])
        self.assertTrue(list(self.root.rglob('continuation.json')))

    def test_timed_out_local_repair_restages_only_failed_shot_and_rechecks_it(self):
        from codex_blender.director import PlannerTimedOut
        seen = []
        fixed = quality.layouts_from_scene(self.scene, self.catalog).shots[1].model_copy(deep=True)
        fixed.camera.location = (1, -6, 3)

        def planner(pid, draft, root, schema, task, instructions, stage, validate, **kwargs):
            index = task['shot_index']
            seen.append((schema, index))
            if schema is quality.UnityShotRepair:
                raise PlannerTimedOut('Local adjustment timed out')
            if schema is quality.UnityLayout:
                self.assertIn('timed out', task['previous_repair_error'])
                validate(fixed)
                return fixed
            issues = ['Main subject hidden'] if index == 1 and seen.count((schema, 1)) == 1 else []
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=index, issues=issues)])

        with patch('codex_blender.director.call_planner', side_effect=planner):
            result = quality.review_scene('project', self.draft, self.scene, self.catalog, self.assets)
        self.assertEqual(seen, [(quality.UnityQualityReview, 0), (quality.UnityQualityReview, 1),
                                (quality.UnityShotRepair, 1), (quality.UnityLayout, 1),
                                (quality.UnityQualityReview, 1)])
        self.assertEqual(result.shots[0], self.scene.shots[0])
        self.assertEqual(result.shots[1].camera.location, (1, -6, 3))

    def test_completed_legacy_full_repair_is_reused_before_continuation_exists(self):
        key=quality.visual_key(self.scene,self.assets)
        layouts=quality.layouts_from_scene(self.scene,self.catalog)
        fixed=layouts.shots[1].model_copy(deep=True)
        fixed.camera.location=(1,-6,3)
        legacy=quality.UnityRepairs(shots=[fixed])
        (self.root/f'unity-quality-{key[:12]}-repair-old-checkpoint.json').write_text(legacy.model_dump_json())
        folder=self.root/'unity-quality'/key;folder.mkdir(parents=True)
        previous=quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=0),
            quality.ShotReview(shot_index=1,issues=['Missing actor'])])
        (folder/'review.json').write_text(previous.model_dump_json())
        (folder/'review-policy.json').write_text(json.dumps({
            'revision':quality.REVISION, 'contract':quality.review_contract(self.scene)}))
        def planner(pid,draft,root,schema,task,*args,**kwargs):
            self.assertIs(schema,quality.UnityQualityReview)
            return quality.UnityQualityReview(shots=[quality.ShotReview(shot_index=task['shot_index'])])
        with patch('codex_blender.director.call_planner',side_effect=planner) as calls:
            result=quality.review_scene('project',self.draft,self.scene,self.catalog,self.assets)
        self.assertEqual(result.shots[1].camera.location,(1,-6,3))
        self.assertEqual(calls.call_count,1)
        self.assertTrue((folder/'continuation.json').exists())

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
