import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from codex_blender import studio, unity_planner as planner
from codex_blender.models import VideoPlan
from codex_blender.planning import signature


class UnityLayoutRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog = {}
        for name in ('hero', 'potatoes'):
            data = json.dumps({'asset': {'version': '2.0'},
                               'meshes': [{'primitives': []}], 'nodes': []}).encode()
            data += b' ' * (-len(data) % 4)
            path = self.root/(name+'.glb')
            path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(data), len(data), b'JSON')+data)
            path.with_suffix('.unity.json').write_text('{"nodes":[],"rigs":{}}')
            self.catalog[name] = {'asset': path.name, 'name': name, 'bounds': [[0, 0, 0], [1, 1, 1]],
                                  'nodes': [], 'rigs': {}, 'spatial': {}, 'rig_geometry': {}}
        self.plan = VideoPlan(title='Test', style='Soft', duration=4, shots=[{
            'title': f'Shot {index+1}', 'start': index, 'end': index+1, 'setting': 'Room',
            'actions': ['Hold'], 'narration': [{'start': index, 'end': index+1, 'text': 'Hold'}],
            'elements': [{'id': name, 'label': name, 'source': name, 'role': 'prop',
                          'appearance': name, 'requirement_id': name, 'construction': 'asset',
                          'asset_paths': [name+'.glb']}
                         for name in (('hero', 'potatoes') if index in (1, 3) else ('hero',))],
        } for index in range(4)])
        self.layouts = planner.UnityLayouts(shots=[planner.UnityLayout(
            shot_index=index, background='#202020', ambient=.5, lights=[], camera={},
            placements=[{'name': 'hero', 'requirement': 'hero',
                         'keyframes': [{'time': 0, 'visible': True}]}],
            labels=[{'name': 'title', 'text': 'Keep this wording', 'location': [0, 0, 2]}],
            bindings=[{'action_index': 0, 'objects': ['hero'], 'start': 0, 'end': 1}],
        ) for index in range(4)])
        self.draft = studio.Draft(renderer='unity', voice_mode='none', max_repair_attempts=1)
        self.task = {'dimensions': [self.plan.width, self.plan.height], 'style': self.plan.style,
                     'assemblies': self.catalog, 'shots': [{
                         'shot_index': index, 'required': sorted({e.requirement_id for e in brief.elements}),
                     } for index, brief in enumerate(self.plan.shots)]}
        self.enterContext(patch.object(studio, 'save_project'))
        self.enterContext(patch('codex_blender.process_control.checkpoint'))
        self.saved = []

    def repair(self, pid, draft, root, schema, task, instructions, stage, validate, **options):
        self.assertIs(schema, planner.UnityLayout)
        self.assertEqual(options['timeout_seconds'],180)
        self.assertEqual(set(task['assemblies']), {'hero', 'potatoes'})
        self.assertIn('potatoes', task['validation_error'])
        result = schema.model_validate(task['previous_layout'])
        result.placements.append(planner.Placement(name='potatoes', requirement='potatoes', location=(2, 0, 0)))
        validate(result)
        return result

    def recover(self, call):
        return planner.repair_cached_layouts('project', self.draft, self.root, self.plan,
            self.catalog, self.layouts, self.task, call,
            lambda value, checked: self.saved.append(value.model_dump(mode='json')))

    def test_verified_catalog_reaches_shot_and_named_profile_expands_before_render(self):
        from codex_blender import mixamo
        from codex_blender.models import AnimationClipUse
        from codex_blender.unity_motion_channels import compact_layout, expand_layout
        self.enterContext(patch.object(mixamo.config, 'DATA', self.root))
        bones = list(mixamo.PROCEDURAL.values())
        self.catalog['hero'].update(rigs={'body': bones}, rig_geometry={'body':dict.fromkeys(bones,{})})
        self.draft.use_mixamo = True
        clips = [{'id':'a'*24,'name':'Walk','length':1,'human_motion':True},
                 {'id':'b'*24,'name':'Invalid','length':1,'human_motion':False}]
        call = Mock(side_effect=self.repair)
        with patch.object(mixamo,'catalog',return_value={'clips':clips}):
            result = self.recover(call)
        task = call.call_args.args[4]
        self.assertEqual([c['name'] for c in task['available_animation_clips']], ['Walk'])
        self.assertEqual(task['humanoid_rigs'], {'hero':{'body':mixamo.PROCEDURAL}})
        result.shots[1].animation_clips = [AnimationClipUse(object='hero',clip='a'*24,rig='body',end=1)]
        result = expand_layout(compact_layout(result))
        scene = planner.build_scene(result,self.plan,self.catalog,self.draft)
        self.assertEqual(scene.shots[1].animation_clips[0].humanoid_bones, mixamo.PROCEDURAL)
        self.assertFalse(result.shots[1].animation_clips[0].humanoid_bones)
        self.draft.use_mixamo = False
        with self.assertRaisesRegex(ValueError,'Mixamo'):
            planner.build_scene(result,self.plan,self.catalog,self.draft)
        del self.catalog['hero']['rig_geometry']['body']['hand_L']
        self.assertFalse(mixamo.planning_context(self.catalog))

    def test_only_missing_shots_are_repaired_and_validated_with_local_speech_times(self):
        original = self.layouts.model_dump(mode='json')
        call = Mock(side_effect=self.repair)
        result = self.recover(call)
        self.assertEqual([args.args[4]['shot']['shot_index'] for args in call.call_args_list], [1, 3])
        self.assertEqual(self.layouts.model_dump(mode='json'), original)
        for index in (0, 2):
            self.assertEqual(result.shots[index].model_dump(mode='json'), original['shots'][index])
        self.assertEqual(len(self.saved), 2)
        scene = planner.build_scene(result, self.plan, self.catalog, self.draft)
        self.assertEqual(scene.shots[3].narration[0].start, 3)
        for index in (1, 3):
            self.assertIn('potatoes', {obj.name for obj in scene.shots[index].objects})

    def test_a_later_interruption_keeps_the_first_repair_checkpoint(self):
        def interrupted(*args, **kwargs):
            if args[4]['shot']['shot_index'] == 3:
                raise RuntimeError('Planner interrupted')
            return self.repair(*args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'Planner interrupted'):
            self.recover(interrupted)
        self.assertEqual(len(self.saved), 1)
        self.assertIn('potatoes', {p['requirement'] for p in self.saved[0]['shots'][1]['placements']})
        resumed = planner.UnityLayouts.model_validate(self.saved[0])
        call = Mock(side_effect=self.repair)
        planner.repair_cached_layouts('project', self.draft, self.root, self.plan,
            self.catalog, resumed, self.task, call)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[4]['shot']['shot_index'], 3)

    def test_repair_cannot_skip_a_required_assembly_or_change_shot_index(self):
        for wrong_index in (False, True):
            def invalid(*args, **kwargs):
                value = planner.UnityLayout.model_validate(args[4]['previous_layout'])
                if wrong_index:
                    value.shot_index = 0
                return value
            with self.subTest(wrong_index=wrong_index), self.assertRaises(ValueError):
                self.recover(invalid)
        self.assertFalse(self.saved)

    def test_automatic_repair_preference_is_respected(self):
        self.draft.auto_repair = False
        call = Mock()
        with self.assertRaisesRegex(ValueError, 'Cảnh 2'):
            self.recover(call)
        call.assert_not_called()
        self.assertFalse(self.saved)

    def test_compatible_saved_layout_needs_no_planner_calls(self):
        for index in (1, 3):
            self.layouts.shots[index].placements.append(
                planner.Placement(name='potatoes', requirement='potatoes'))
        call = Mock(side_effect=AssertionError('Retain valid shots'))
        self.assertEqual(self.recover(call), self.layouts)
        call.assert_not_called()

    def test_changed_action_bindings_are_repaired_without_touching_valid_shots(self):
        for index in (1, 3):
            self.layouts.shots[index].placements.append(
                planner.Placement(name='potatoes', requirement='potatoes'))
        self.layouts.shots[2].bindings = []
        original = self.layouts.model_dump(mode='json')
        def fix(*args, **kwargs):
            task = args[4]
            self.assertIn('bindings', task['validation_error'])
            result = planner.UnityLayout.model_validate(task['previous_layout'])
            result.bindings = self.layouts.shots[0].bindings
            return result
        call = Mock(side_effect=fix)
        result = self.recover(call)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[4]['shot']['shot_index'], 2)
        for index in (0, 1, 3):
            self.assertEqual(result.shots[index].model_dump(mode='json'), original['shots'][index])
        self.assertEqual(self.layouts.model_dump(mode='json'), original)

    def test_saved_draft_with_matching_signature_is_checked_against_current_storyboard(self):
        old = self.plan.model_copy(deep=True)
        for brief in old.shots:
            brief.elements = [e for e in brief.elements if e.requirement_id != 'potatoes']
        self.draft.scene = planner.build_scene(self.layouts, old, self.catalog, self.draft)
        self.draft.source_signature = signature(self.draft)
        original = self.draft.model_dump(mode='json')
        with patch.object(studio, 'project_path', return_value=self.root), \
             patch('codex_blender.unity_assets.prepare', return_value=self.catalog), \
             patch('codex_blender.director.call_planner', side_effect=self.repair) as call, \
             patch('codex_blender.unity_quality.review_scene', side_effect=lambda pid, draft, scene, *a: scene) as review:
            result = planner.plan_prepared('project', self.draft, self.root, self.plan,
                SimpleNamespace(requirements=[]), {})
        self.assertEqual(call.call_count, 2)
        review.assert_called_once()
        self.assertEqual(self.draft.model_dump(mode='json'), original)
        self.assertIn('potatoes', {obj.name for obj in result.shots[1].objects})
        saved = planner.UnityLayouts.model_validate_json((self.root/'unity-layout.json').read_text())
        self.assertIn('potatoes', {p.requirement for p in saved.shots[3].placements})


if __name__ == '__main__':
    unittest.main()
