import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import studio
from codex_blender.asset_preparation import AssetPreparation, check_plan_assets
from codex_blender.models import VideoPlan
from codex_blender.planning import prompt_contract
from codex_blender.process_control import ProcessPaused
from codex_blender.screenplay_planning import ScreenplaySession, plan_screenplay, SceneScripts


class ScreenplayPlanningTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root/'assets'
        self.root.mkdir()
        self.enterContext(patch.object(studio, 'DATA', root/'data'))
        self.draft = studio.Draft(prompt='00:00–00:05\nGear turns. Lời đọc: "Xin chào!"\n\n'
                                       '00:05–00:10\nGear stops. Lời đọc: "Tạm biệt!"',
                                  width=720, height=1280, fps=30, voice_volume=.8, music_volume=.1)
        self.pid = studio.create_project(self.draft)['id']
        studio.save_project(self.pid, state='planning')
        self.prepared = AssetPreparation(requirements=[{'id':'gear', 'label':'Gear', 'source':'Gear',
            'role':'prop', 'reason':'Existing assembly', 'objects':[
                {'name':'root', 'kind':'empty'}, {'name':'body', 'kind':'model', 'asset':'gear.glb', 'parent':'root'}],
            'rigs':[{'name':'GearRig', 'root':'root', 'bones':[
                {'name':'shaft','head':[0,0,0],'tail':[0,0,1],'objects':['body']}]}]}])
        self.common = {'prompt':self.draft.prompt, 'output_defaults':{'fps':30,'width':720,'height':1280},
            'voices':[{'id':self.draft.voice_id}], 'prepared_constraints':['Keep motion readable'],
            'default_font':None}
        self.outline = {'title':'Gear story', 'style':'Warm blocks', 'shots':[
            {'id':'intro','title':'Turn','source':'Gear turns.', 'section_ids':[0],
             'goal':'Show rotation','requirement_ids':['gear'],'speech_ids':[0],'estimated_seconds':100},
            {'id':'ending','title':'Stop','source':'Gear stops.', 'section_ids':[1],
             'goal':'Show final pose','requirement_ids':['gear'],'speech_ids':[1],'estimated_seconds':1}]}
        self.calls = []

    def row(self, identifier):
        return {'scene_id':identifier, 'setting':'Readable workshop', 'actions':['Rotate gear'] if identifier=='intro' else [],
                'narration':[], 'elements':[{'requirement_id':'gear','appearance':'Warm gear','parts':[]}]}

    def planner(self, respond):
        def call(pid,draft,root,model,task,instructions,stage,validate=None,**options):
            self.calls.append({'stage':stage, 'task':copy.deepcopy(task), 'schema':model.__name__})
            data=respond(stage,task)
            raw=json.dumps(data,ensure_ascii=False)
            if options.get('on_response'):
                options['on_response'](raw)
            value=model.model_validate(data)
            if validate:
                validate(value)
            return value
        return call

    def run_plan(self, responder, *, preparation=True):
        return plan_screenplay(self.pid,self.draft,self.root,self.common,prompt_contract(self.draft.prompt),
            self.planner(responder), lambda value: check_plan_assets(value,self.prepared) if preparation else None,
            self.prepared if preparation else None)

    def test_only_invalid_scene_is_repaired_and_machine_fills_paths_rigs_times_and_dialogue(self):
        batches=0
        def respond(stage,task):
            nonlocal batches
            if stage=='screenplay-outline':return self.outline
            batches+=1
            ids=[slot['id'] for slot in task['scenes']]
            if batches==1:
                self.assertEqual(ids,['intro','ending'])
                bad=self.row('ending');bad['elements'][0]['requirement_id']='unknown'
                return {'scenes':[self.row('intro'),bad]}
            self.assertEqual(ids,['ending'])
            return {'scenes':[self.row('ending')]}
        plan=self.run_plan(respond)
        self.assertEqual(len(self.calls),3)
        self.assertEqual([(s.start,s.end) for s in plan.shots],[(0,5),(5,10)])
        self.assertEqual([c.text for s in plan.shots for c in s.narration],['Xin chào!','Tạm biệt!'])
        self.assertEqual(plan.shots[0].elements[0].asset_paths,['gear.glb'])
        self.assertTrue(plan.shots[0].elements[0].rigged)
        self.assertEqual(plan.shots[0].narration[0].voice_id,self.draft.voice_id)
        self.assertEqual((plan.width,plan.height,plan.voice_volume,plan.music_volume),(720,1280,.8,.1))
        self.assertFalse(plan.shots[1].animate)
        self.assertNotIn('objects',self.calls[1]['task']['prepared_requirements'][0])
        fields=SceneScripts.model_json_schema()['$defs']['SceneScript']['properties']
        self.assertNotIn('start',fields)
        self.assertNotIn('end',fields)
        self.assertNotIn('asset_paths',SceneScripts.model_json_schema()['$defs']['PreparedElement']['properties'])

    def test_pause_after_partial_response_reuses_outline_and_good_scenes(self):
        def paused(stage,task):
            if stage=='screenplay-outline':return self.outline
            good=self.row('intro');bad=self.row('ending');bad['setting']=''
            return {'scenes':[good,bad]}
        original=self.planner(paused)
        def stop(*args,**kwargs):
            if kwargs.get('on_response'):
                hook=kwargs['on_response']
                def capture(raw):
                    hook(raw)
                    raise ProcessPaused()
                kwargs['on_response']=capture
            return original(*args,**kwargs)
        with self.assertRaises(ProcessPaused):
            plan_screenplay(self.pid,self.draft,self.root,self.common,prompt_contract(self.draft.prompt),
                stop,lambda value:None,self.prepared)
        self.calls.clear()
        def resumed(stage,task):
            self.assertNotEqual(stage,'screenplay-outline')
            self.assertEqual([s['id'] for s in task['scenes']],['ending'])
            return {'scenes':[self.row('ending')]}
        plan=self.run_plan(resumed)
        self.assertEqual(len(plan.shots),2)
        self.assertEqual(len(self.calls),1)

    def test_completed_scene_work_is_reused_without_any_planner_calls(self):
        def respond(stage,task):
            return self.outline if stage=='screenplay-outline' else {'scenes':[self.row(s['id']) for s in task['scenes']]}
        first=self.run_plan(respond)
        self.calls.clear()
        self.assertEqual(self.run_plan(lambda *args:self.fail('Completed script was regenerated')),first)
        self.assertEqual(self.calls,[])

    def test_geometry_only_edits_keep_story_and_rebind_current_model_paths(self):
        def respond(stage, task):
            return self.outline if stage == 'screenplay-outline' else {
                'scenes': [self.row(slot['id']) for slot in task['scenes']]}
        before = self.run_plan(respond)
        self.prepared.requirements[0].objects.append(
            self.prepared.requirements[0].objects[0].model_copy(update={'name': 'connector'}))
        self.prepared.requirements[0].objects[1].asset = 'improved-gear.glb'
        self.calls.clear()
        after = self.run_plan(lambda *args: self.fail('Geometry repair rewrote the approved story'))
        self.assertEqual(self.calls, [])
        self.assertEqual([s.actions for s in before.shots], [s.actions for s in after.shots])
        self.assertEqual([s.narration for s in before.shots], [s.narration for s in after.shots])
        self.assertEqual(after.shots[0].elements[0].asset_paths, ['improved-gear.glb'])

    def test_story_contract_changes_invalidate_only_matching_story_identity(self):
        def session():
            return ScreenplaySession(self.pid, self.draft, self.root, self.common,
                prompt_contract(self.draft.prompt), None, None, self.prepared)
        original = session().file
        for name, value in [('count', 2), ('source', 'Gear stops.'), ('label', 'Other gear'), ('role', 'setting')]:
            old = getattr(self.prepared.requirements[0], name)
            setattr(self.prepared.requirements[0], name, value)
            self.assertNotEqual(session().file, original, name)
            setattr(self.prepared.requirements[0], name, old)
        self.common['prepared_constraints'].append('Keep the marked arrow visible')
        self.assertNotEqual(session().file, original)
        self.common['prepared_constraints'].pop()
        self.draft.prompt = self.draft.prompt.replace('Xin chào!', 'Chào bạn!')
        self.assertNotEqual(session().file, original)

    def test_exact_legacy_story_is_adopted_without_overwriting_old_checkpoint(self):
        import hashlib
        from codex_blender.planning import signature
        initial = ScreenplaySession(self.pid, self.draft, self.root, self.common,
            prompt_contract(self.draft.prompt), None, None, self.prepared)
        identity = {'version': 1, 'request': signature(self.draft), 'mode': 'prepared',
                    'catalog': initial.catalog, 'refs': []}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        legacy = initial.file.with_name(key+'.json')
        saved = {'version': 1, 'key': key, 'outline': self.outline,
                 'scenes': {name: self.row(name) for name in ('intro', 'ending')}, 'errors': {}, 'attempts': {}}
        legacy.write_text(json.dumps(saved), encoding='utf-8')
        original_bytes = legacy.read_bytes()
        self.run_plan(lambda *args: self.fail('Exact legacy checkpoint was ignored'))
        self.assertEqual(legacy.read_bytes(), original_bytes)
        state = json.loads(initial.file.read_text(encoding='utf-8'))
        self.assertEqual(state['adopted_from'], key)

    def test_outline_omits_generated_audio_cache_but_preserves_selected_and_uploaded_audio(self):
        cue = 'voices/cue-'+'a'*24+'.mp3'
        self.common['support_assets'] = [
            {'path': cue, 'kind': 'audio', 'name': 'cached-cue'},
            {'path': 'audio-generated/bed-v1-playful.wav', 'kind': 'audio', 'name': 'generated-bed'},
            {'path': 'voices/my-recording.wav', 'kind': 'audio', 'name': 'My recording'},
            {'path': 'music/warm.wav', 'kind': 'audio', 'name': 'Warm music'},
            {'path': 'fonts/round.ttf', 'kind': 'font', 'name': 'Round'},
        ]
        def respond(stage, task):
            return self.outline if stage == 'screenplay-outline' else {
                'scenes': [self.row(slot['id']) for slot in task['scenes']]}
        self.run_plan(respond)
        outline_task = self.calls[0]['task']
        self.assertEqual([row['path'] for row in outline_task['support_assets']],
                         ['voices/my-recording.wav', 'music/warm.wav'])
        from codex_blender.story_context import support_assets
        self.draft.music = cue
        self.assertIn(cue, [row['path'] for row in support_assets(self.common, self.draft)])
        self.draft.music = None
        self.draft.prompt += '\nReuse '+cue
        self.assertIn(cue, [row['path'] for row in support_assets(self.common, self.draft)])

    def test_topic_name_survives_outline_compilation_and_cached_resume(self):
        self.outline.update(title='How water travels through the world',
                            project_name='VÒNG TUẦN HOÀN NƯỚC')
        def respond(stage, task):
            return self.outline if stage=='screenplay-outline' else {
                'scenes': [self.row(slot['id']) for slot in task['scenes']]}
        plan = self.run_plan(respond)
        self.assertEqual(plan.title, 'How water travels through the world')
        self.assertEqual(plan.project_name, 'VÒNG TUẦN HOÀN NƯỚC')
        self.calls.clear()
        resumed = self.run_plan(lambda *args: self.fail('Naming regenerated completed scenes'))
        self.assertEqual(resumed, plan)
        self.assertEqual(self.calls, [])

    def test_bad_scene_exhaustion_keeps_good_scene_for_explicit_resume(self):
        self.draft.auto_repair=False
        def respond(stage,task):
            if stage=='screenplay-outline':return self.outline
            return {'scenes':[self.row('intro')]}
        with self.assertRaisesRegex(ValueError,'Đã giữ các cảnh hợp lệ'):
            self.run_plan(respond)
        self.calls.clear()
        self.run_plan(lambda stage,task:{'scenes':[self.row('ending')]})
        self.assertEqual([s['id'] for s in self.calls[0]['task']['scenes']],['ending'])

    def test_exhausted_scene_does_not_prevent_later_independent_scenes_being_saved(self):
        self.draft.auto_repair=False
        self.draft.prompt='Gear turns. Gear stops.'
        for i,slot in enumerate(self.outline['shots']):
            slot['section_ids']=[0];slot['speech_ids']=[];slot['estimated_seconds']=5
        self.outline['shots'].extend([{**copy.deepcopy(self.outline['shots'][0]),'id':f'extra{i}'} for i in range(4)])
        def respond(stage,task):
            if stage=='screenplay-outline':return self.outline
            rows=[self.row(slot['id']) for slot in task['scenes']]
            for row in rows:
                if row['scene_id']=='intro':row['setting']=''
            return {'scenes':rows}
        with self.assertRaisesRegex(ValueError,'Đã giữ các cảnh hợp lệ'):
            self.run_plan(respond)
        self.assertEqual(len(self.calls),3)
        self.calls.clear()
        result=self.run_plan(lambda stage,task:{'scenes':[self.row('intro')]})
        self.assertEqual(len(result.shots),6)
        self.assertEqual([slot['id'] for slot in self.calls[0]['task']['scenes']],['intro'])

    def test_duplicate_scene_ids_are_not_accepted_as_valid_siblings(self):
        batches=0
        def respond(stage,task):
            nonlocal batches
            if stage=='screenplay-outline':return self.outline
            batches+=1
            if batches==1:return {'scenes':[self.row('intro'),self.row('intro'),self.row('ending')]}
            self.assertEqual([s['id'] for s in task['scenes']],['intro'])
            return {'scenes':[self.row('intro')]}
        self.run_plan(respond)
        self.assertEqual(batches,2)

    def test_repeated_identical_timed_quotes_keep_distinct_windows(self):
        self.draft.prompt=self.draft.prompt.replace('Tạm biệt!','Xin chào!')
        contract=prompt_contract(self.draft.prompt)
        contract['speech_windows']=[('Xin chào!',.1,1),('Xin chào!',6,7)]
        session=ScreenplaySession(self.pid,self.draft,self.root,self.common,contract,None,None,self.prepared)
        from codex_blender.screenplay_planning import StoryOutline,SceneScript
        outline=StoryOutline.model_validate(self.outline)
        session.validate_outline(outline)
        a=session.compile_scene(outline,0,SceneScript.model_validate(self.row('intro')))
        b=session.compile_scene(outline,1,SceneScript.model_validate(self.row('ending')))
        self.assertEqual([(c.start,c.end) for s in (a,b) for c in s.narration],[(.1,1),(6,7)])

    def test_direct_mode_and_fractional_effects_keep_global_timeline(self):
        self.outline['shots'][0]['requirement_ids']=[]
        self.outline['shots'][1]['requirement_ids']=[]
        def respond(stage,task):
            if stage=='screenplay-outline':return self.outline
            rows=[]
            for s in task['scenes']:
                row=self.row(s['id'])
                row['elements']=[{'id':'gear','label':'Gear','source':'Gear','role':'prop','appearance':'Warm gear'}]
                row['effects']=[{'kind':'chime','start_fraction':.2,'end_fraction':.4}]
                rows.append(row)
            return {'scenes':rows}
        plan=self.run_plan(respond,preparation=False)
        self.assertEqual([(c.start,c.end) for c in plan.effects],[(1,2),(6,7)])
        self.assertEqual(plan.shots[0].elements[0].construction,'geometry')

    def test_outline_may_not_omit_dialogue_or_prepared_asset(self):
        from codex_blender.screenplay_planning import StoryOutline
        session=ScreenplaySession(self.pid,self.draft,self.root,self.common,prompt_contract(self.draft.prompt),
                                  None,None,self.prepared)
        bad=copy.deepcopy(self.outline);bad['shots'][1]['speech_ids']=[]
        with self.assertRaisesRegex(ValueError,'speech_catalog'):
            session.validate_outline(StoryOutline.model_validate(bad))
        bad=copy.deepcopy(self.outline)
        for slot in bad['shots']:slot['requirement_ids']=[]
        with self.assertRaisesRegex(ValueError,'omitted prepared'):
            session.validate_outline(StoryOutline.model_validate(bad))

    def test_malformed_scene_does_not_discard_other_valid_rows(self):
        batches=0
        def respond(stage,task):
            nonlocal batches
            if stage=='screenplay-outline':return self.outline
            batches+=1
            if batches==1:return {'scenes':[{'scene_id':[]},self.row('intro')]}
            self.assertEqual([s['id'] for s in task['scenes']],['ending'])
            return {'scenes':[self.row('ending')]}
        self.run_plan(respond)
        self.assertEqual(batches,2)


if __name__=='__main__':
    unittest.main()
