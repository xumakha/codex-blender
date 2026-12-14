import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender.planner_policy import choose_model, compact_scene_context, scene_context, model_unavailable
from codex_blender.studio import planner_mcp_overrides


AVAILABLE = {name: {'input_modalities': ['text', 'image'], 'supported_reasoning_levels':
                    [{'effort': effort} for effort in ('low', 'medium', 'high')]}
             for name in ('gpt-6-luna', 'gpt-6.1-terra', 'gpt-6.1-sol')}


class PlannerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('codex_blender.planner_policy._UNAVAILABLE', {}))

    def choice(self, stage, task, **kwargs):
        return choose_model(stage, task, available=AVAILABLE, **kwargs)

    def test_simple_asset_does_not_inherit_complexity_of_whole_video(self):
        task = {'prompt': 'A complex skeletal rig mechanism video',
                'requirement': {'label': 'Paper', 'missing': 'Build a flat sheet', 'source': 'A sheet of paper'}}
        for images in (False, True):
            choice = self.choice('generate-paper', task, has_images=images)
            self.assertEqual((choice.model, choice.effort), ('gpt-6-luna', 'medium'))

    def test_negated_rig_requirement_does_not_force_expensive_model(self):
        choice = self.choice('generate-prop', {'requirement': {'label': 'Prop', 'missing': 'Không cần rig riêng'}})
        self.assertEqual(choice.model, 'gpt-6-luna')

    def test_rig_and_mechanism_requirements_use_sol_without_ultra(self):
        for requirement in ({'rigs': [{'name': 'ExistingRig'}]}, {'missing': 'Cơ cấu có khớp nối'},
                            {'missing': 'Add skeletal rig and preserve moving pivots'}):
            choice = self.choice('generate-body', {'requirement': requirement})
            self.assertEqual((choice.model, choice.effort), ('gpt-6.1-sol', 'medium'))

    def test_simple_repairs_escalate_only_after_failures(self):
        choices = [self.choice('generate-prop', {'repair_feedback': {'error': 'bad mesh', 'repair_attempt': n}})
                   for n in (1, 2, 3)]
        self.assertEqual([(c.model, c.effort) for c in choices],
                         [('gpt-6.1-terra', 'medium'), ('gpt-6.1-sol', 'medium'), ('gpt-6.1-sol', 'high')])

    def test_complex_repair_raises_effort_but_never_uses_ultra(self):
        choice = self.choice('generate-rig', {'rigs': [{'name': 'Rig'}]}, retry=1)
        self.assertEqual((choice.model, choice.effort), ('gpt-6.1-sol', 'high'))

    def test_simple_motion_reuses_existing_rig_with_terra(self):
        choice = self.choice('shot-01', {'rigs': [{'name': 'Rig', 'bones': [{}]}],
                                        'shot': {'actions': ['Raise the arm']}})
        self.assertEqual((choice.model, choice.effort), ('gpt-6.1-terra', 'medium'))

    def test_scene_requiring_a_new_rig_uses_sol(self):
        choice=self.choice('shot-01',{'shot':{'actions':['Wave'],
            'elements':[{'id':'hero','rigged':True}]}})
        self.assertEqual((choice.model,choice.effort),('gpt-6.1-sol','medium'))

    def test_current_shot_omits_unrelated_assemblies_and_keeps_full_prompt(self):
        task = {'prompt': 'Entire original screenplay and every spoken line', 'voices': ['saved voice'],
            'prepared_requirements': [
                {'id': 'box', 'objects': [{'name': 'root', 'kind': 'empty'},
                                          {'name': 'body', 'asset': 'box.glb', 'parent': 'root'}], 'rigs': []},
                {'id': 'person', 'objects': [{'name': 'person', 'asset': 'person.glb'}], 'rigs': [{'name': 'Rig'}]}],
            'assets': [{'path': 'box.glb'}, {'path': 'person.glb'}],
            'shot': {'elements': [{'requirement_id': 'box', 'asset_paths': ['box.glb']}], 'actions': ['Rotate box']}}
        original = copy.deepcopy(task)
        scoped = scene_context(task)
        self.assertEqual(scoped['prompt'], task['prompt'])
        self.assertEqual(scoped['voices'], task['voices'])
        self.assertEqual([r['id'] for r in scoped['prepared_requirements']], ['box'])
        self.assertEqual(scoped['assets'], [{'path': 'box.glb'}])
        self.assertEqual(scoped['prepared_requirements'][0]['objects'][1]['parent'], 'root')
        self.assertEqual(self.choice('shot-01', scoped).model, 'gpt-6-luna')
        self.assertEqual(task, original)

    def test_incomplete_shot_bindings_keep_legacy_context(self):
        task = {'prepared_requirements': [{'id': 'known', 'objects': []}],
                'shot': {'elements': [{'requirement_id': 'known'}, {'requirement_id': 'unknown'}]}}
        self.assertIs(scene_context(task), task)

    def test_prepared_shot_excludes_unrelated_assemblies_and_narration_files(self):
        shared = {'name': 'part', 'kind': 'model', 'asset': 'shared.glb'}
        task = {'prompt': 'Original requested story',
                'prepared_requirements': [{'id': 'current', 'objects': [shared]},
                                          {'id': 'later', 'objects': [shared]}],
                'assets': [{'path': 'shared.glb', 'name': 'box'}],
                'support_assets': [{'path':'narration.wav','kind':'audio'}],
                'shot': {'elements': [{'requirement_id': 'current', 'asset_paths': ['shared.glb']}],
                         'narration': [{'text': 'Keep the measured words'}]}}
        reduced = compact_scene_context(scene_context(task))
        self.assertEqual([row['id'] for row in reduced['prepared_requirements']], ['current'])
        self.assertNotIn('support_assets', reduced)
        self.assertEqual(reduced['assets'], task['assets'])
        self.assertEqual(reduced['shot'], task['shot'])
        self.assertEqual(reduced['prompt'], task['prompt'])

    def test_visual_review_and_image_assets_have_different_effort(self):
        review = self.choice('shot-01-review', {}, has_images=True)
        asset = self.choice('asset', {}, schema='AssetDesign', has_images=True)
        self.assertEqual((review.model, review.effort), ('gpt-6.1-terra', 'low'))
        self.assertEqual((asset.model, asset.effort), ('gpt-6.1-terra', 'medium'))

    def test_long_screenplay_uses_terra_rather_than_luna_or_ultra(self):
        choice = self.choice('screenplay', {'prompt': 'Story. '*1000})
        self.assertEqual((choice.model, choice.effort), ('gpt-6.1-terra', 'medium'))

    def test_script_repair_uses_current_scene_instead_of_whole_story_difficulty(self):
        task={'prompt':'Long global instructions. '*2000,'scenes':[{'id':'one','source':'A gear turns.'}]}
        choice=self.choice('screenplay-scenes-one',task)
        self.assertEqual((choice.model,choice.effort),('gpt-6-luna','medium'))
        task['scenes'].append({'id':'two','source':'Another small scene'})
        self.assertEqual(self.choice('screenplay-scenes-one-two',task).model,'gpt-6.1-terra')

    def test_small_inventory_patch_does_not_inherit_long_prompt_cost(self):
        task={'prompt':'Long story. '*2000,'invalid_requirements':[
            {'requirement':{'id':'paper','objects':[{'asset':'paper.glb'}]}}]}
        choice=self.choice('assets-repair',task)
        self.assertEqual((choice.model,choice.effort),('gpt-6-luna','medium'))

    def test_supported_models_and_efforts_are_respected(self):
        catalog = {'gpt-6.1-terra': {'supported_reasoning_levels': [{'effort': 'low'}]}}
        choice = choose_model('generate-box', {}, available=catalog)
        self.assertEqual((choice.model, choice.effort), ('gpt-6.1-terra', 'low'))
        with self.assertRaises(ValueError):
            choose_model('generate-box', {}, available=AVAILABLE, excluded=set(AVAILABLE))

    def test_recent_sol_is_used_only_when_present_in_cli_catalog(self):
        choice = choose_model('generate-rig', {'rigs': [{}]}, available={**AVAILABLE, 'gpt-6.2-sol': {}})
        self.assertEqual(choice.model, 'gpt-6.2-sol')
        self.assertEqual(self.choice('generate-rig', {'rigs': [{}]}).model, 'gpt-6.1-sol')

    def test_astra_escalation_preserves_normal_routes_and_bounded_effort(self):
        catalog = {**AVAILABLE, 'gpt-6.2-sol': {}, 'gpt-6.3-astra': {}}
        rig = {'rigs': [{}]}
        self.assertEqual(choose_model('generate-prop', {}, available=catalog).model, 'gpt-6-luna')
        routes = [choose_model('generate-rig', rig, available=catalog, retry=i) for i in range(3)]
        self.assertEqual([(c.model, c.effort) for c in routes], [
            ('gpt-6.2-sol', 'medium'), ('gpt-6.3-astra', 'medium'), ('gpt-6.3-astra', 'high')])
        patch_choice = choose_model('unity-quality-repair', {}, schema='UnityShotRepair',
                                    available=catalog, retry=3, has_images=True)
        self.assertEqual((patch_choice.model, patch_choice.effort), ('gpt-6.3-astra', 'medium'))

    def test_astra_respects_access_modalities_and_effort(self):
        astra = 'gpt-6.3-astra'
        catalog = {**AVAILABLE, astra: {'input_modalities':['text'],
                                        'supported_reasoning_levels':[{'effort':'low'}]}}
        def route(**options):
            c = choose_model('generate-rig', {'rigs':[{}]}, retry=1, **options)
            return c.model, c.effort
        self.assertEqual(route(available=catalog), (astra, 'low'))
        for options in ({'available':{}}, {'available':catalog, 'excluded':{astra}},
                        {'available':catalog, 'has_images':True}):
            self.assertEqual(route(**options), ('gpt-6.1-sol','high'))
        self.assertEqual(choose_model('generate-rig', {}, available={astra:{}}).model, astra)

    def test_unavailable_model_can_fall_back_without_treating_quota_as_unavailability(self):
        self.assertTrue(model_unavailable("The gpt-6.1-sol model is not supported when using Codex with a ChatGPT account."))
        self.assertTrue(model_unavailable('model_not_found'))
        self.assertFalse(model_unavailable('Model reached usage limit, retry tomorrow'))
        self.assertEqual(choose_model('generate-prop', {}, available=AVAILABLE, excluded={'gpt-6-luna'}).model,
                         'gpt-6.1-terra')

    def test_per_call_choice_ignores_global_ultra_without_modifying_config(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'config.toml'
            original = 'model = "gpt-6.1-sol"\nmodel_reasoning_effort = "ultra"\n'
            path.write_text(original, encoding='utf-8')
            with patch.dict(os.environ, {'CODEX_HOME': temp}):
                args = planner_mcp_overrides('gpt-6-luna', 'medium')
            self.assertIn('model="gpt-6-luna"', args)
            self.assertIn('model_reasoning_effort="medium"', args)
            self.assertIn('service_tier="default"', args)
            self.assertNotIn('model_reasoning_effort="ultra"', args)
            self.assertEqual(path.read_text(encoding='utf-8'), original)


if __name__ == '__main__':
    unittest.main()
