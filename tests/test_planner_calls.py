import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import director, studio
from codex_blender.models import ShotDesign
from codex_blender.planner_metrics import read_usage
from tests.test_planner_policy import AVAILABLE


class PlannerCallsTests(unittest.TestCase):
    def setUp(self):
        # Model routing tests isolate knowledge selection; its planner/cache
        # integration is exercised in test_runtime_skills.
        self.enterContext(patch('codex_blender.runtime_skills.context_for', return_value=''))
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)/'assets'
        self.root.mkdir()
        self.enterContext(patch.object(studio, 'DATA', Path(self.temp)/'data'))
        self.enterContext(patch('codex_blender.planner_policy.model_catalog', return_value=AVAILABLE))
        self.enterContext(patch('codex_blender.planner_policy._UNAVAILABLE', {}))
        self.enterContext(patch.object(director, 'codex_command', return_value=['codex']))
        self.draft = studio.Draft(prompt='A simple box', voice_mode='none')
        self.pid = studio.create_project(self.draft)['id']
        self.design = ShotDesign(objects=[{'name': 'box', 'kind': 'cube'}])

    def call(self, validate=None, **options):
        return director.call_planner(self.pid, self.draft, self.root, ShotDesign,
            {'requirement': {'label': 'Box', 'missing': 'Simple cube'}}, 'Return a box.',
            'generate-box', validate, **options)

    def successful(self, command, **kwargs):
        Path(command[command.index('-o')+1]).write_text(self.design.model_dump_json(), encoding='utf-8')
        kwargs['stdout'].write(json.dumps({'type': 'turn.completed', 'usage': {
            'input_tokens': 1200, 'cached_input_tokens': 1000, 'output_tokens': 200,
            'reasoning_output_tokens': 40}})+'\n')
        return subprocess.CompletedProcess(command, 0)

    def test_asset_schema_omits_clip_definitions_but_reads_old_checkpoints(self):
        from codex_blender.asset_generation import GeneratedAssembly
        from codex_blender.assetgen import AssetDesign
        for model in (GeneratedAssembly, AssetDesign, ShotDesign):
            schema = studio.strict_schema(model.model_json_schema())
            self.assertNotIn('animation_clips', schema['properties'])
            self.assertNotIn('AnimationClipUse', schema['$defs'])
            self.assertNotIn('maxProperties', json.dumps(schema))
        previous = GeneratedAssembly(description='Box', objects=self.design.objects, animation_clips=[])
        self.assertEqual(GeneratedAssembly.model_validate_json(previous.model_dump_json()), previous)

    def test_unity_clip_schema_remains_strict_and_local_mapping_stays_bounded(self):
        from codex_blender.models import AnimationClipUse, SceneSpec
        from codex_blender.unity_motion_channels import ChannelUnityLayout
        for model in (ChannelUnityLayout, SceneSpec):
            schema = studio.strict_schema(model.model_json_schema())
            bones = schema['$defs']['AnimationClipUse']['properties']['humanoid_bones']
            self.assertEqual(bones, {'type':'object', 'properties':{}, 'required':[], 'additionalProperties':False})
        with self.assertRaises(ValueError):
            AnimationClipUse(object='actor', clip='a'*24, end=1,
                             humanoid_bones={str(i):str(i) for i in range(61)})

    def test_schema_error_reports_field_without_switching_models(self):
        def reject(command, **kwargs):
            message = 'At schema path /properties/humanoid_bones, keyword "maxProperties" is not supported'
            error = {'message':message, 'code':'invalid_json_schema'}
            kwargs['stdout'].write(json.dumps({'type':'turn.failed','error':{'message':json.dumps(error)}}))
            return subprocess.CompletedProcess(command, 1)
        with patch.object(director.subprocess,'run',side_effect=reject) as worker:
            with self.assertRaisesRegex(director.PlannerInterrupted,'maxProperties tại /properties/humanoid_bones'):
                self.call(attempts=3)
            worker.assert_called_once()

    def test_cli_uses_chosen_model_and_records_measured_usage(self):
        with patch.object(director.subprocess, 'run', side_effect=self.successful) as run:
            self.call()
        command = run.call_args.args[0]
        self.assertIn('--json', command)
        self.assertIn('model="gpt-6-luna"', command)
        self.assertIn('model_reasoning_effort="medium"', command)
        self.assertIn('fewest reusable parts', run.call_args.kwargs['input'])
        project = studio.read_project(self.pid)
        self.assertEqual(project['planner_usage']['input_tokens'], 1200)
        self.assertEqual(project['planner_usage']['cached_input_tokens'], 1000)
        self.assertEqual(project['planner_usage']['output_tokens'], 200)
        self.assertFalse(project['planner_current']['active'])

    def test_default_timeout_limits_each_ai_call_to_three_minutes(self):
        environment = {key:value for key,value in director.os.environ.items()
                       if key != 'CODEX_PLANNER_TIMEOUT_SECONDS'}
        with patch.dict(director.os.environ,environment,clear=True), \
             patch.object(director.subprocess,'run',side_effect=self.successful) as run:
            self.call(timeout_seconds=600)
        self.assertEqual(run.call_args.kwargs['timeout'],180)

    def test_invalid_output_escalates_model_on_the_same_stage(self):
        checked = 0
        def valid(design):
            nonlocal checked
            checked += 1
            if checked == 1:
                raise ValueError('Correct the geometry')
        with patch.object(director.subprocess, 'run', side_effect=self.successful) as run:
            self.call(valid, attempts=2)
        self.assertEqual(run.call_count, 2)
        self.assertIn('model="gpt-6-luna"', run.call_args_list[0].args[0])
        self.assertIn('model="gpt-6.1-terra"', run.call_args_list[1].args[0])
        self.assertIn('PREVIOUS INVALID OUTPUT', run.call_args_list[1].kwargs['input'])
        self.assertEqual(studio.read_project(self.pid)['planner_usage']['calls'], 2)

    def test_model_rejection_automatically_tries_available_model(self):
        commands = []
        def run(command, **kwargs):
            commands.append(command)
            if len(commands) == 1:
                kwargs['stdout'].write('The gpt-6-luna model is not supported when using Codex with a ChatGPT account.\n')
                return subprocess.CompletedProcess(command, 1)
            return self.successful(command, **kwargs)
        with patch.object(director.subprocess, 'run', side_effect=run):
            self.call(attempts=1)
        self.assertEqual(len(commands), 2)
        self.assertIn('model="gpt-6.1-terra"', commands[1])
        self.assertEqual(studio.read_project(self.pid)['planner_usage']['unknown_usage_calls'], 1)

    def test_usage_limit_does_not_start_additional_model_requests(self):
        def run(command, **kwargs):
            kwargs['stdout'].write('You have reached your usage limit.\n')
            return subprocess.CompletedProcess(command, 1)
        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            with self.assertRaises(director.PlannerInterrupted):
                self.call()
        self.assertEqual(worker.call_count, 1)

    def test_oversized_unicode_request_is_blocked_before_cli_without_losing_project(self):
        from codex_blender.planner_input import MAX_INPUT_BYTES
        with patch.object(director.subprocess, 'run') as worker:
            with self.assertRaisesRegex(director.PlannerInterrupted, 'Đầu vào.*quá lớn'):
                director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                    {'brief': 'đ' * (MAX_INPUT_BYTES // 2)}, 'Return JSON.', 'generate-box')
        worker.assert_not_called()
        self.assertEqual(studio.read_project(self.pid)['draft'], self.draft.model_dump(mode='json'))
        self.assertIn('request not sent', (studio.project_path(self.pid)/'planning.log').read_text(encoding='utf-8'))

    def test_large_invalid_output_does_not_overflow_the_retry_request(self):
        from codex_blender.planner_input import MAX_INPUT_BYTES, input_bytes
        requests = []

        def run(command, **kwargs):
            requests.append(kwargs['input'])
            if len(requests) == 1:
                Path(command[command.index('-o')+1]).write_text(
                    json.dumps({'objects': [], 'unexpected': 'x' * MAX_INPUT_BYTES}), encoding='utf-8')
                return subprocess.CompletedProcess(command, 0)
            return self.successful(command, **kwargs)

        with patch.object(director.subprocess, 'run', side_effect=run):
            self.assertEqual(self.call(attempts=2), self.design)
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(input_bytes(request) <= MAX_INPUT_BYTES for request in requests))
        self.assertIn('Validation errors:', requests[1])
        self.assertNotIn('PREVIOUS INVALID OUTPUT:', requests[1])

    def test_provider_input_limit_reports_cause_without_retrying_identical_request(self):
        def run(command, **kwargs):
            kwargs['stdout'].write('Input exceeds the maximum length: input_too_large\n')
            return subprocess.CompletedProcess(command, 1)
        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            with self.assertRaisesRegex(director.PlannerInterrupted, 'đầu vào quá lớn'):
                self.call(attempts=3)
        worker.assert_called_once()

    def test_startup_access_denied_reports_the_cause_without_retrying_models(self):
        def run(command, **kwargs):
            kwargs['stdout'].write('Error: failed to initialize in-process app-server client: Access is denied. (os error 5)\n')
            return subprocess.CompletedProcess(command,1)
        with patch.object(director.subprocess,'run',side_effect=run) as worker:
            with self.assertRaisesRegex(director.PlannerInterrupted,'quyền khởi tạo tiến trình'):
                self.call(attempts=3)
        worker.assert_called_once()
        project=studio.read_project(self.pid)
        self.assertEqual(project['draft'],self.draft.model_dump(mode='json'))
        self.assertFalse(project['planner_current']['active'])

    def test_capacity_switches_model_without_consuming_json_repair_attempt(self):
        def overloaded(command,**kwargs):
            kwargs['stdout'].write('WARN responses_retry: Selected model is at capacity. Please try a different model.\n')
            return subprocess.CompletedProcess(command,1)
        with patch.object(director.subprocess,'run',side_effect=[None]) as worker:
            calls=0
            def run(command,**kwargs):
                nonlocal calls
                calls+=1
                return overloaded(command,**kwargs) if calls==1 else self.successful(command,**kwargs)
            worker.side_effect=run
            self.assertEqual(self.call(attempts=1),self.design)
        self.assertEqual(worker.call_count,2)
        first,second=worker.call_args_list
        self.assertIn('model="gpt-6-luna"',first.args[0])
        self.assertIn('model="gpt-6.1-terra"',second.args[0])
        self.assertEqual(first.kwargs['input'],second.kwargs['input'])

    def test_all_overloaded_models_stop_after_one_call_each(self):
        def overloaded(command,**kwargs):
            kwargs['stdout'].write('Selected model is at capacity.\n')
            return subprocess.CompletedProcess(command,1)
        with patch.object(director.subprocess,'run',side_effect=overloaded) as worker:
            with self.assertRaises(director.PlannerInterrupted):
                self.call(attempts=3)
        self.assertLessEqual(worker.call_count,len(AVAILABLE))
        self.assertGreater(worker.call_count,1)

    def test_http_429_retries_same_model_once_and_retains_request(self):
        calls=0
        def run(command,**kwargs):
            nonlocal calls
            calls+=1
            if calls==1:
                kwargs['stdout'].write('{"type":"error","message":"exceeded retry limit, last status: 429 Too Many Requests"}\n')
                return subprocess.CompletedProcess(command,1)
            return self.successful(command,**kwargs)
        with patch.object(director.subprocess,'run',side_effect=run) as worker, \
             patch.object(director.time,'sleep'):
            self.assertEqual(self.call(attempts=1),self.design)
        self.assertEqual(worker.call_count,2)
        self.assertEqual(worker.call_args_list[0].kwargs['input'],worker.call_args_list[1].kwargs['input'])
        for call in worker.call_args_list:
            self.assertIn('model="gpt-6-luna"',call.args[0])

    def test_persistent_http_429_stops_with_clear_error_after_single_retry(self):
        def run(command,**kwargs):
            kwargs['stdout'].write('exceeded retry limit, last status: 429 Too Many Requests\n')
            return subprocess.CompletedProcess(command,1)
        with patch.object(director.subprocess,'run',side_effect=run) as worker, \
             patch.object(director.time,'sleep'):
            with self.assertRaisesRegex(director.PlannerInterrupted,'HTTP 429'):
                self.call(attempts=3)
        self.assertEqual(worker.call_count,2)

    def test_explicit_429_quota_exhaustion_is_not_retried(self):
        def run(command,**kwargs):
            kwargs['stdout'].write('HTTP 429 insufficient_quota: exceeded your current quota\n')
            return subprocess.CompletedProcess(command,1)
        with patch.object(director.subprocess,'run',side_effect=run) as worker:
            with self.assertRaisesRegex(director.PlannerInterrupted,'quota'):
                self.call()
        worker.assert_called_once()

    def test_completed_checkpoint_is_reused_even_when_policy_catalog_changes(self):
        with patch.object(director.subprocess, 'run', side_effect=self.successful) as worker:
            first = self.call()
            with patch('codex_blender.planner_policy.model_catalog', return_value={}):
                second = self.call()
        self.assertEqual(worker.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(studio.read_project(self.pid)['planner_usage']['calls'], 1)

    def test_prepared_scene_uses_compact_response_and_saves_full_checkpoint(self):
        from tests.test_prepared_layout import task
        from codex_blender.prepared_layout import PreparedShotLayout
        layout = PreparedShotLayout(object_edits=[{'name': 'actor_root', 'location': [2, 0, 0]}])
        checked = []

        def run(command, **kwargs):
            schema = json.loads(Path(command[command.index('--output-schema')+1]).read_text(encoding='utf-8'))
            self.assertIn('additions', schema['properties'])
            self.assertIn('object_edits', schema['properties'])
            self.assertNotIn('Rig', schema['$defs'])
            self.assertIn('scene_base', kwargs['input'])
            Path(command[command.index('-o')+1]).write_text(layout.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)

        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            first = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                task(), 'Stage the existing actor.', 'shot-01', checked.append, attempts=1)
            second = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                task(), 'Stage the existing actor.', 'shot-01', checked.append, attempts=1)
        worker.assert_called_once()
        self.assertEqual(first, second)
        self.assertTrue(all(isinstance(item, ShotDesign) for item in checked))
        self.assertEqual(first.objects[0].location, (2, 0, 0))
        self.assertEqual(first.objects[1].asset_nodes, ['arm_mesh'])
        full = [path for path in studio.project_path(self.pid).glob('shot-01-*-checkpoint.json')
                if not path.name.startswith('shot-01-layout-')]
        self.assertEqual(len(full), 1)
        self.assertEqual(ShotDesign.model_validate_json(full[0].read_text(encoding='utf-8')), first)

    def test_existing_full_prepared_checkpoint_precedes_new_layout_planning(self):
        from tests.test_prepared_layout import task
        with patch('codex_blender.prepared_layout.prepared_base', return_value=None), \
             patch.object(director.subprocess, 'run', side_effect=self.successful) as worker:
            first = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                task(), 'Stage the existing actor.', 'shot-01', attempts=1)
        worker.assert_called_once()
        with patch('codex_blender.prepared_layout.prepared_base', side_effect=AssertionError('Already completed')), \
             patch.object(director.subprocess, 'run') as worker:
            second = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                task(), 'Stage the existing actor.', 'shot-01', attempts=1)
        worker.assert_not_called()
        self.assertEqual(first, second)

    def test_bad_layout_is_retried_as_small_edits_then_validated_as_full_scene(self):
        from tests.test_prepared_layout import task
        from codex_blender.prepared_layout import PreparedShotLayout
        from codex_blender.models import validate_objects, validate_rigs
        results = [PreparedShotLayout(object_edits=[{'name': 'absent'}]),
                   PreparedShotLayout(object_edits=[{'name': 'actor_root', 'location': [1, 0, 0]}])]

        def run(command, **kwargs):
            value = results.pop(0)
            Path(command[command.index('-o')+1]).write_text(value.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)

        def validate(value):
            self.assertIsInstance(value, ShotDesign)
            validate_objects(value.objects, value.camera, 1)
            validate_rigs(value.rigs, value.objects, 1)

        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            value = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                task(), 'Stage the existing actor.', 'shot-01', validate, attempts=2)
        self.assertEqual(worker.call_count, 2)
        self.assertEqual(value.objects[0].location, (1, 0, 0))
        feedback = worker.call_args.kwargs['input'].split('PREVIOUS INVALID OUTPUT:')[1].split('INPUT:')[0]
        self.assertNotIn('actor.glb', feedback)
        self.assertLess(len(feedback), 1000)

    def test_nonzero_cli_exit_still_validates_and_saves_complete_output(self):
        seen = []

        def write_then_exit(command, **kwargs):
            self.successful(command, **kwargs)
            return subprocess.CompletedProcess(command, 1)

        with patch.object(director.subprocess, 'run', side_effect=write_then_exit) as worker:
            self.assertEqual(self.call(seen.append), self.design)
            self.assertEqual(self.call(), self.design)
        worker.assert_called_once()
        self.assertEqual(seen, [self.design])

    def test_unity_channels_expand_before_validation_and_save_canonical_checkpoint(self):
        from tests.test_unity_motion_channels import example_layout
        from codex_blender.unity_motion_channels import compact_layout
        from codex_blender.unity_planner import UnityLayout
        original = example_layout()
        checked = []
        def run(command, **kwargs):
            schema = json.loads(Path(command[command.index('--output-schema')+1]).read_text())
            self.assertIn('motion', json.dumps(schema))
            Path(command[command.index('-o')+1]).write_text(compact_layout(original).model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)
        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            for _ in range(2):
                value = director.call_planner(self.pid, self.draft, self.root, UnityLayout,
                    {'shot': {'shot_index': 0}}, 'Animate the actor.', 'unity-layout-shot-01-repair',
                    checked.append, attempts=1)
                self.assertEqual(value, original)
        worker.assert_called_once()
        # One validation for the new response, one for the resumed canonical
        # checkpoint; the expanded response is not validated twice.
        self.assertEqual(len(checked), 2)
        self.assertTrue(all(isinstance(value, UnityLayout) for value in checked))
        self.assertIn('model="gpt-6.1-terra"', worker.call_args.args[0])
        files = [p for p in studio.project_path(self.pid).glob('unity-layout-shot-01-repair-*-checkpoint.json')
                 if '-channels-' not in p.name]
        self.assertEqual(len(files), 1)
        self.assertEqual(UnityLayout.model_validate_json(files[0].read_text()), original)

    def test_approved_full_unity_checkpoint_precedes_channel_schema(self):
        from tests.test_unity_motion_channels import example_layout
        from codex_blender.unity_planner import UnityLayout
        original = example_layout()
        def run(command, **kwargs):
            Path(command[command.index('-o')+1]).write_text(original.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)
        with patch.object(director.subprocess, 'run', side_effect=run):
            director.call_planner(self.pid, self.draft, self.root, UnityLayout,
                {}, 'Animate.', 'unity-layout-shot-01', attempts=1, on_response=lambda raw: None)
        with patch('codex_blender.unity_motion_channels.expand_layout', side_effect=AssertionError('Already approved')), \
             patch.object(director.subprocess, 'run') as worker:
            result = director.call_planner(self.pid, self.draft, self.root, UnityLayout,
                {}, 'Animate.', 'unity-layout-shot-01', attempts=1)
        worker.assert_not_called()
        self.assertEqual(result, original)

    def test_damaged_stage_checkpoint_is_replaced_by_validated_output(self):
        with patch.object(director.subprocess, 'run', side_effect=self.successful) as worker:
            self.call()
            saved = next(studio.project_path(self.pid).glob('generate-box-*-checkpoint.json'))
            saved.write_text('{"objects":', encoding='utf-8')
            self.assertEqual(self.call(), self.design)
            self.assertEqual(self.call(), self.design)
        self.assertEqual(worker.call_count, 2)

    def test_cached_response_rehydrates_incremental_state_before_validation(self):
        captured=[]
        def capture(raw):
            captured.append(json.loads(raw))
        def valid(value):
            self.assertTrue(captured,'A cached patch must restore local rows before validation')
        with patch.object(director.subprocess,'run',side_effect=self.successful) as worker:
            self.call(valid,on_response=capture)
            captured.clear()
            self.call(valid,on_response=capture)
        self.assertEqual(worker.call_count,1)
        self.assertEqual(len(captured),1)

    def test_timeout_retains_stats_and_does_not_burn_more_requests(self):
        with patch.object(director.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['codex'], 1800)) as worker:
            with self.assertRaises(director.PlannerInterrupted):
                self.call()
        self.assertEqual(worker.call_count, 1)
        data = json.loads((studio.project_path(self.pid)/'planner-usage.json').read_text(encoding='utf-8'))
        self.assertTrue(data['calls'][0]['timed_out'])
        self.assertEqual(data['summary']['unknown_usage_calls'], 1)

    def test_new_assembly_timeout_reduces_context_switches_model_and_caches(self):
        from codex_blender.asset_generation import GeneratedAssembly
        task = {'requirement':{'label':'Cutaway', 'objects':[], 'missing':'Two independent shells'},
                'models':[{'path':'candidate.glb','name':'Shell','tags':['shell']}],
                'reference_details':[{'path':'candidate.glb','nodes':[{'name':'lid','bounds_z_up':[0,1]}],
                                      'materials':['a'*70000]},
                                     {'path':'small.glb','nodes':[{'name':'base'}],'materials':['b'*3000]}]}
        value = GeneratedAssembly(description='Sample',objects=[{'name':'shell','kind':'sphere'}])
        def respond(command, **kwargs):
            if worker.call_count == 1:
                Path(command[command.index('-o')+1]).write_text('{"objects":',encoding='utf-8')
                raise subprocess.TimeoutExpired(command,kwargs['timeout'])
            Path(command[command.index('-o')+1]).write_text(value.model_dump_json(),encoding='utf-8')
            return subprocess.CompletedProcess(command,0)
        env = {k:v for k,v in director.os.environ.items() if k != 'CODEX_PLANNER_TIMEOUT_SECONDS'}
        with patch.dict(director.os.environ,env,clear=True), \
             patch('codex_blender.planner_policy.model_catalog',return_value={**AVAILABLE,'gpt-6.3-astra':{}}), \
             patch.object(director.subprocess,'run',side_effect=respond) as worker:
            for _ in range(2):
                self.assertEqual(director.call_planner(self.pid,self.draft,self.root,GeneratedAssembly,
                    task,'Create a cutaway.','generate-vessel',attempts=1), value)
        first, second = worker.call_args_list
        self.assertEqual([first.kwargs['timeout'],second.kwargs['timeout']],[420,420])
        self.assertIn('model="gpt-6.1-sol"',first.args[0])
        self.assertIn('model="gpt-6.3-astra"',second.args[0])
        self.assertLess(len(second.kwargs['input']),len(first.kwargs['input']))
        self.assertNotIn('a'*70000,first.kwargs['input'])
        self.assertIn('Two independent shells',second.kwargs['input'])
        self.assertIn('lid',second.kwargs['input'])

    def test_new_assembly_respects_explicit_limit_and_single_model_retry_budget(self):
        from codex_blender.asset_generation import GeneratedAssembly
        with patch.dict(director.os.environ,{'CODEX_PLANNER_TIMEOUT_SECONDS':'40'}), \
             patch('codex_blender.planner_policy.model_catalog',return_value={'gpt-6.2-sol':{}}), \
             patch.object(director.subprocess,'run',side_effect=subprocess.TimeoutExpired('codex',40)) as worker:
            with self.assertRaises(director.PlannerTimedOut):
                director.call_planner(self.pid,self.draft,self.root,GeneratedAssembly,
                    {'requirement':{'label':'Cutaway'}},'Build.','generate-new',attempts=3,timeout_seconds=60)
        self.assertEqual([c.kwargs['timeout'] for c in worker.call_args_list],[40,40])

    def test_retained_assembly_timeout_tries_one_other_model_and_caches_the_delta(self):
        from codex_blender.asset_generation import GeneratedAssembly
        delta = GeneratedAssembly(description='Only the missing component',objects=[{'name':'new_part','kind':'cube'}])
        task = {'requirement':{'objects':[{'name':'retained_part','kind':'cube'}]}}
        def respond(command, **kwargs):
            if worker.call_count == 1:
                raise subprocess.TimeoutExpired(command,kwargs['timeout'])
            Path(command[command.index('-o')+1]).write_text(delta.model_dump_json(),encoding='utf-8')
            return subprocess.CompletedProcess(command,0)
        with patch.object(director.subprocess,'run',side_effect=respond) as worker:
            for _ in range(2):
                result = director.call_planner(self.pid,self.draft,self.root,GeneratedAssembly,
                    task,'Return only changed and new parts.','generate-partial',attempts=1)
                self.assertEqual(result,delta)
        self.assertEqual(worker.call_count,2)
        data = json.loads((studio.project_path(self.pid)/'planner-usage.json').read_text(encoding='utf-8'))
        self.assertTrue(data['calls'][0]['timed_out'])
        self.assertNotEqual(data['calls'][0]['model'],data['calls'][1]['model'])

    def test_retained_assembly_persistent_timeout_is_bounded_to_two_calls(self):
        from codex_blender.asset_generation import GeneratedAssembly
        with patch.object(director.subprocess,'run',side_effect=subprocess.TimeoutExpired('codex',180)) as worker:
            with self.assertRaises(director.PlannerTimedOut):
                director.call_planner(self.pid,self.draft,self.root,GeneratedAssembly,
                    {'requirement':{'objects':[{'name':'part','kind':'cube'}]}},
                    'Return only edits.','generate-partial',attempts=1)
        self.assertEqual(worker.call_count,2)

    def test_visual_repair_retries_empty_timed_out_output_and_keeps_checkpoint(self):
        from codex_blender.shot_repairs import ShotVisualRepair
        value = ShotVisualRepair(object_edits=[{'name': 'box', 'location': [0, 0, 1]}])
        def timeout(command, **kwargs):
            Path(command[command.index('-o')+1]).touch()
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        def success(command, **kwargs):
            Path(command[command.index('-o')+1]).write_text(value.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)
        with patch.object(director.subprocess, 'run', side_effect=[None]) as worker:
            worker.side_effect = lambda command, **kw: (timeout if worker.call_count == 1 else success)(command, **kw)
            for _ in range(2):
                result = director.call_planner(self.pid, self.draft, self.root, ShotVisualRepair,
                    {'repair_feedback': {'error': 'Box floats'}}, 'Place the box.',
                    'shot-01-visual-repair-1', attempts=1, timeout_seconds=120)
                self.assertEqual(result, value)
            self.assertEqual(worker.call_count, 2)
            self.assertIn('model="gpt-6.1-terra"', worker.call_args_list[0].args[0])
            self.assertIn('model="gpt-6.1-sol"', worker.call_args_list[1].args[0])

    def test_asset_inventory_timeout_switches_model_once_and_reuses_completed_response(self):
        def run(command, **kwargs):
            if worker.call_count == 1:
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            return self.successful(command, **kwargs)
        with patch.object(director.subprocess, 'run', side_effect=run) as worker:
            for _ in range(2):
                result = director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                    {'prompt': 'A box'}, 'Return a box.', 'assets', attempts=1)
                self.assertEqual(result, self.design)
        self.assertEqual(worker.call_count, 2)
        self.assertNotEqual(worker.call_args_list[0].args[0], worker.call_args_list[1].args[0])
        usage = studio.read_project(self.pid)['planner_usage']
        self.assertEqual(usage['calls'], 2)
        self.assertEqual(usage['unknown_usage_calls'], 1)

    def test_persistent_inventory_timeout_stops_after_one_fallback_and_retains_project(self):
        with patch.object(director.subprocess, 'run',
                          side_effect=subprocess.TimeoutExpired(['codex'], 180)) as worker:
            with self.assertRaisesRegex(director.PlannerTimedOut, 'JSON hoàn chỉnh'):
                director.call_planner(self.pid, self.draft, self.root, ShotDesign,
                    {'prompt': 'A box'}, 'Return a box.', 'assets', attempts=3)
        self.assertEqual(worker.call_count, 2)
        self.assertEqual(studio.read_project(self.pid)['draft'], self.draft.model_dump(mode='json'))
        self.assertEqual(studio.read_project(self.pid)['planner_usage']['calls'], 2)

    def test_expanded_timeout_defers_to_smaller_inventory_work_before_model_fallback(self):
        from codex_blender.inventory_planning import InventoryPatch
        tasks = [({'unresolved_requirements': [{'token': 'r0001'}, {'token': 'r0002'}],
                   'models': [{'path': 'one.glb'}]}, 1),
                 ({'unresolved_requirements': [{'token': 'r0001'}],
                   'models': [{'path': 'one.glb'}, {'path': 'two.glb'}]}, 1),
                 ({'unresolved_requirements': [{'token': 'r0001'}],
                   'models': [{'path': 'one.glb'}]}, 2)]
        for task, expected_calls in tasks:
            with self.subTest(task=task), \
                 patch.object(director.subprocess, 'run', side_effect=subprocess.TimeoutExpired('codex', 180)) as worker:
                with self.assertRaises(director.PlannerTimedOut):
                    director.call_planner(self.pid, self.draft, self.root, InventoryPatch,
                        task, 'Search this catalog.', 'assets-expanded', attempts=1)
                self.assertEqual(worker.call_count, expected_calls)

    def test_stage_timeout_caps_the_global_wait_and_keeps_explicit_shorter_limit(self):
        for global_timeout,expected in [('1800',180),('30',30)]:
            with self.subTest(global_timeout=global_timeout), \
                 patch.dict(director.os.environ,{'CODEX_PLANNER_TIMEOUT_SECONDS':global_timeout}), \
                 patch.object(director.subprocess,'run',side_effect=self.successful) as worker:
                self.call(timeout_seconds=180)
                self.assertEqual(worker.call_args.kwargs['timeout'],expected)
            for file in studio.project_path(self.pid).glob('*-checkpoint.json'):
                file.unlink()

    def test_damaged_usage_history_does_not_discard_a_valid_plan(self):
        (studio.project_path(self.pid)/'planner-usage.json').write_text(
            '{"version":1,"calls":[{"interrupted":true}]}',encoding='utf-8')
        with patch.object(director.subprocess,'run',side_effect=self.successful) as worker:
            value=self.call()
        self.assertEqual(value,self.design)
        self.assertEqual(worker.call_count,1)
        self.assertTrue(list(studio.project_path(self.pid).glob('*-checkpoint.json')))

    def test_unknown_usage_is_not_reported_as_a_measured_zero(self):
        self.assertEqual(read_usage('plain log, no metrics'), {})
        self.assertEqual(read_usage('{"type":"turn.completed","usage":null}'), {})
        self.assertEqual(read_usage('tokens used\n1,234\n'), {'reported_tokens': 1234})

    def test_user_acceptance_standard_follows_detailed_runtime_review_guidance(self):
        review = director.PreviewReview(verdict='advisory', issues=['Small hand gap'], warnings=[])
        def run(command, **kwargs):
            prompt = kwargs['input']
            self.assertGreater(prompt.index('CURRENT USER ACCEPTANCE STANDARD'), prompt.index('Detailed contact checks'))
            Path(command[command.index('-o')+1]).write_text(review.model_dump_json(), encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)
        with patch('codex_blender.runtime_skills.context_for', return_value='Detailed contact checks'), \
             patch.object(director.subprocess, 'run', side_effect=run):
            result = director.call_planner(self.pid, self.draft, self.root, director.PreviewReview,
                {}, director.REVIEW, 'shot-01-review', images=[], attempts=1)
        self.assertFalse(result.issues)
        self.assertEqual(result.warnings, ['Small hand gap'])


if __name__ == '__main__':
    unittest.main()
