import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from codex_blender import studio, unity_planner as planner, unity_quality
from codex_blender.models import VideoPlan
from codex_blender.unity_layout_cache import LayoutContracts, save_layout_checkpoint


class UnityLayoutContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog = {}
        for name in ('actor_group', 'cargo_17', 'stage'):
            payload = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}], 'nodes': []}).encode()
            payload += b' ' * (-len(payload) % 4)
            path = self.root/(name+'.glb')
            path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(payload), len(payload), b'JSON')+payload)
            path.with_suffix('.unity.json').write_text('{"nodes":[],"rigs":{}}')
            self.catalog[name] = {'asset': path.name, 'name': name, 'bounds': [[0, 0, 0], [1, 1, 1]],
                                  'nodes': [], 'rigs': {}, 'spatial': {}, 'rig_geometry': {}}
        self.plan = VideoPlan(title='Contract', style='Warm', duration=3, shots=[{
            'title': f'Intent {index}', 'start': index, 'end': index+1, 'setting': 'Room',
            'actions': ['Hold'], 'elements': [
                {'id': name, 'label': name, 'source': name, 'role': 'prop', 'appearance': name,
                 'construction': 'asset', 'requirement_id': name, 'asset_paths': [name+'.glb']}
                for name in (('actor_group', 'stage', 'cargo_17') if index == 1 else ('actor_group', 'stage'))],
        } for index in range(3)])
        self.layouts = planner.UnityLayouts(shots=[planner.UnityLayout(
            shot_index=index, background='#202020', ambient=.5, lights=[], camera={},
            placements=[{'name': name+'_instance', 'requirement': name,
                         'keyframes': [{'time': 0, 'visible': True}]} for name in self.required(index)],
            bindings=[{'action_index': 0, 'objects': ['actor_group_instance'], 'start': 0, 'end': 1}],
        ) for index in range(3)])
        self.draft = studio.Draft(renderer='unity', voice_mode='none', max_repair_attempts=1)
        self.inputs, self.reports = [], []
        self.enterContext(patch.object(studio, 'save_project'))
        self.enterContext(patch('codex_blender.process_control.checkpoint'))
        self.snapshot()

    def required(self, index):
        return sorted({e.requirement_id for e in self.plan.shots[index].elements
                       if e.requirement_id and e.construction != 'overlay'})

    def task(self):
        return {'dimensions': [self.plan.width, self.plan.height], 'style': self.plan.style,
                'assemblies': self.catalog, 'shots': [
                    {'shot_index': i, 'required': self.required(i)} for i in range(len(self.plan.shots))]}

    def snapshot(self, layouts=None):
        save_layout_checkpoint(self.root, layouts or self.layouts,
                               LayoutContracts(self.plan, self.catalog, self.draft, self.root))

    def generate(self, pid, draft, root, schema, task, instructions, stage, validate, **options):
        self.inputs.append(task)
        if task['previous_layout']:
            value = schema.model_validate(task['previous_layout'])
        else:
            value = self.layouts.shots[0].model_copy(deep=True)
            value.shot_index = task['shot']['shot_index']
        for name in task['shot']['required']:
            if name not in {p.requirement for p in value.placements}:
                value.placements.append(planner.Placement(name=name+'_instance', requirement=name))
        validate(value)
        return value

    def recover(self, call=None, layouts=None):
        if layouts is None:
            layouts = planner.UnityLayouts.model_validate_json((self.root/'unity-layout.json').read_text())
        context = json.loads((self.root/'unity-layout-context.json').read_text())
        contracts = LayoutContracts(self.plan, self.catalog, self.draft, self.root)
        return planner.repair_cached_layouts('project', self.draft, self.root, self.plan,
            self.catalog, layouts, self.task(), call or self.generate,
            lambda value, checked: save_layout_checkpoint(self.root, value, contracts, checked),
            previous_context=context, report=self.reports.append)

    def retime(self):
        self.plan.duration = len(self.plan.shots)
        for index, brief in enumerate(self.plan.shots):
            brief.start, brief.end = index, index+1

    def test_same_action_count_with_new_meaning_requires_only_that_shot_to_be_replanned(self):
        self.plan.shots[1].actions = ['Lift the package']
        self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])
        self.recover()
        self.assertEqual(len(self.inputs), 1)

    def test_unused_library_growth_does_not_invalidate_completed_layouts(self):
        self.catalog['new_library_entry'] = {'asset': 'not-used.glb', 'bounds': [[0, 0, 0], [100, 100, 100]]}
        call = Mock(side_effect=AssertionError('Do not replan compatible work'))
        self.assertEqual(self.recover(call), self.layouts)
        call.assert_not_called()

    def test_changes_to_a_used_model_only_invalidate_its_shots(self):
        path = self.root/'cargo_17.glb'
        path.write_bytes(path.read_bytes().replace(b': ', b':\n', 1))
        self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])

    def test_new_bounds_do_not_recompose_unrelated_shots(self):
        self.catalog['cargo_17']['bounds'] = [[0, 0, 0], [3, 3, 3]]
        self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])

    def test_reordering_reuses_shots_by_saved_intent_instead_of_numeric_position(self):
        order = [2, 0, 1]
        self.plan.shots = [self.plan.shots[index] for index in order]
        self.retime()
        call = Mock(side_effect=AssertionError('All local layouts are compatible'))
        result = self.recover(call)
        for index, old in enumerate(order):
            self.assertEqual(result.shots[index].model_dump(exclude={'shot_index'}),
                             self.layouts.shots[old].model_dump(exclude={'shot_index'}))
        call.assert_not_called()

    def test_adding_a_shot_only_plans_the_new_slot(self):
        added = self.plan.shots[0].model_copy(deep=True)
        added.title = 'An additional step'
        self.plan.shots.insert(1, added)
        self.retime()
        result = self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])
        self.assertIsNone(self.inputs[0]['previous_layout'])
        self.assertEqual(len(result.shots), 4)
        self.assertEqual(result.shots[2].placements, self.layouts.shots[1].placements)

    def test_removing_a_shot_preserves_the_remaining_motion(self):
        self.plan.shots = [self.plan.shots[0], self.plan.shots[2]]
        self.retime()
        result = self.recover(Mock(side_effect=AssertionError('No new layout needed')))
        self.assertEqual(len(result.shots), 2)
        self.assertEqual(result.shots[1].placements, self.layouts.shots[2].placements)

    def test_interrupted_semantic_repairs_do_not_mark_unrepaired_shots_current(self):
        self.plan.shots[0].actions = ['First changed action']
        self.plan.shots[2].actions = ['Second changed action']
        def interrupted(*args, **kwargs):
            if args[4]['shot']['shot_index'] == 2:
                raise RuntimeError('Interrupted')
            return self.generate(*args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'Interrupted'):
            self.recover(interrupted)
        context = json.loads((self.root/'unity-layout-context.json').read_text())
        self.assertEqual({row['shot_index'] for row in context['shots']}, {0, 1})
        self.assertEqual(context['state'], 'partial')
        self.inputs.clear()
        self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [2])

    def test_all_invalid_shots_are_reported_before_any_planner_failure(self):
        self.plan.shots[0].actions = ['New first action']
        self.plan.shots[2].actions = ['New final action']
        with self.assertRaisesRegex(RuntimeError, 'Stopped'):
            self.recover(Mock(side_effect=RuntimeError('Stopped')))
        self.assertEqual([item['shot_index'] for item in self.reports[0]['invalid']], [0, 2])

    def test_new_projects_checkpoint_each_shot_and_resume_without_repeating_finished_work(self):
        contracts = LayoutContracts(self.plan, self.catalog, self.draft, self.root)
        def interrupted(*args, **kwargs):
            if args[4]['shot']['shot_index'] == 1:
                raise RuntimeError('Interrupted')
            return self.generate(*args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'Interrupted'):
            planner.repair_cached_layouts('project', self.draft, self.root, self.plan, self.catalog,
                None, self.task(), interrupted,
                lambda value, checked: save_layout_checkpoint(self.root, value, contracts, checked),
                previous_context={})
        self.inputs.clear()
        result = self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1, 2])
        self.assertEqual(len(result.shots), 3)

    def test_changed_layout_bytes_cannot_borrow_a_previous_context_record(self):
        changed = self.layouts.model_copy(deep=True)
        changed.shots[2].camera.location = (3, -5, 4)
        self.recover(layouts=changed)
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [2])

    def test_shared_asset_paths_retain_explicit_requirement_identity_through_roundtrip(self):
        self.catalog['cargo_17']['asset'] = self.catalog['stage']['asset']
        scene = planner.build_scene(self.layouts, self.plan, self.catalog, self.draft)
        restored = type(scene).model_validate_json(scene.model_dump_json())
        result = unity_quality.layouts_from_scene(restored, self.catalog)
        self.assertEqual(result, self.layouts)
        self.assertEqual(restored.shots[1].prepared_placements['cargo_17_instance'], 'cargo_17')
        restored.shots[1].prepared_placements = {}
        with self.assertRaisesRegex(ValueError, 'Không xác định'):
            unity_quality.layouts_from_scene(restored, self.catalog)

    def test_unrelated_requirement_names_follow_the_same_recovery_path(self):
        self.catalog['replacement_part_Q9'] = self.catalog['cargo_17'].copy()
        element = self.plan.shots[1].elements[-1].model_copy(deep=True)
        element.id = element.requirement_id = 'replacement_part_Q9'
        self.plan.shots[1].elements.append(element)
        result = self.recover()
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])
        self.assertIn('replacement_part_Q9', {p.requirement for p in result.shots[1].placements})

    def test_malformed_cached_row_does_not_discard_other_completed_shots(self):
        raw = self.layouts.model_dump(mode='json')
        raw['shots'][1]['camera'] = 'broken row'
        (self.root/'unity-layout.json').write_text(json.dumps(raw))
        with patch.object(studio, 'project_path', return_value=self.root), \
             patch('codex_blender.unity_assets.prepare', return_value=self.catalog), \
             patch('codex_blender.director.call_planner', side_effect=self.generate), \
             patch('codex_blender.unity_quality.review_scene', side_effect=lambda pid, draft, scene, *a: scene):
            planner.plan_prepared('project', self.draft, self.root, self.plan,
                                  SimpleNamespace(requirements=[]), {})
        self.assertEqual([task['shot']['shot_index'] for task in self.inputs], [1])


if __name__ == '__main__':
    unittest.main()
