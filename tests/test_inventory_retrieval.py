"""Large inventories search light indexes and hydrate exact, durable recipes."""
import copy
import json
import unittest
from unittest.mock import patch

from codex_blender.asset_context import model_index, compact_model
from codex_blender.inventory_planning import InventorySession, InventorySelection
from codex_blender.planning import signature
from codex_blender.asset_preparation import fingerprint
from tests import test_inventory_planning as fixtures, test_inventory_batches as batches

FakePlanner = fixtures.FakePlanner


class InventoryRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        helper = batches.InventoryBatchTests()
        helper.fixture = self.fixture
        self.helper = helper
        self.models = helper.library(24)

    def session(self, planner, models=None):
        f = self.fixture
        return InventorySession(f.pid, f.draft, f.root,
            self.models if models is None else models, signature(f.draft), planner)

    def test_index_is_bounded_preserves_identity_and_does_not_mutate_recipes(self):
        model = self.models[-1]
        before = copy.deepcopy(model)
        index = model_index(model)
        self.assertNotIn('prepared_assembly', index)
        self.assertNotIn('assembly_recipe', index)
        self.assertEqual(index['path'], model['path'])
        self.assertEqual(index['recipe_summary']['object_count'], len(model['prepared_assembly']['objects']))
        self.assertLessEqual(len(index['recipe_summary']['parts']), 32)
        self.assertEqual(compact_model(index)['recipe_summary'], index['recipe_summary'])
        self.assertEqual(model, before)

    def test_selected_recipe_and_dependencies_are_exact_and_selection_survives_resume(self):
        selected = self.models[-1]
        calls = []
        def respond(stage, schema, task):
            calls.append(task)
            self.assertEqual(stage, 'assets-select')
            self.assertIs(schema, InventorySelection)
            self.assertTrue(all('prepared_assembly' not in row for row in task['models']))
            return {'paths': [selected['path']]}
        session = self.session(FakePlanner(respond))
        page = self.models[3:]  # Referenced primitive models live on another index page.
        result = session.retrieve(page, {'prompt': self.fixture.draft.prompt})
        found = {m['path']:m for m in result}
        self.assertEqual(found[selected['path']], compact_model(selected))
        self.assertIn('core-cube.glb', found)
        self.assertIn('gear.glb', found)
        self.assertEqual(len(calls), 1)
        unused = FakePlanner(lambda *args: self.fail('Reuse validated selection after restart'))
        self.assertEqual(self.session(unused).retrieve(page, {'prompt': self.fixture.draft.prompt}), result)

    def test_changed_recipe_or_new_asset_refreshes_selection_without_touching_saved_inventory(self):
        self.helper.saved([self.fixture.good])
        inventory = (self.fixture.path/'inventory-state.json').read_bytes()
        planner = FakePlanner(lambda *args: {'paths': [self.models[-1]['path']]})
        task = {'prompt': self.fixture.draft.prompt}
        self.session(planner).retrieve(self.models, task)
        changed = copy.deepcopy(self.models)
        changed[-1]['prepared_assembly']['objects'][-1]['location'] = [0, 1, 2]
        self.session(planner, changed).retrieve(changed, task)
        changed.append({'path': 'late.glb', 'name': 'New complete assembly'})
        self.session(planner, changed).retrieve(changed, task)
        self.assertEqual(len(planner.calls), 3)
        self.assertIn('late.glb', {m['path'] for m in planner.calls[-1]['task']['models']})
        self.assertEqual((self.fixture.path/'inventory-state.json').read_bytes(), inventory)

    def test_invalid_or_duplicate_paths_are_rejected_before_loading_recipes(self):
        for paths in (['../../outside.glb'], ['gear.glb', 'gear.glb']):
            with self.subTest(paths=paths), self.assertRaisesRegex(ValueError, 'unique paths'):
                self.session(FakePlanner(lambda *args: {'paths': paths})).retrieve(self.models, {'prompt': str(paths)})

    def test_large_flat_catalog_does_not_pay_for_an_unhelpful_selection_call(self):
        models = [{'path': f'flat-{i}.glb', 'name': 'Cube', 'description': 'x'*200} for i in range(500)]
        planner = FakePlanner(lambda *args: self.fail('No recipe detail to eliminate'))
        session = self.session(planner, models)
        self.assertFalse(session.large_catalog(models))
        self.assertEqual(session.retrieve(models, {}), [compact_model(m) for m in models])

    def test_large_audit_keeps_full_prompt_and_components_but_omits_unrelated_recipes(self):
        self.helper.saved([self.fixture.good], audit_version=0)
        def respond(stage, schema, task):
            self.assertEqual(stage, 'assets-audit')
            self.assertEqual(task['prompt'], self.fixture.draft.prompt)
            self.assertEqual({m['path'] for m in task['models']}, {m['path'] for m in self.models})
            self.assertTrue(all('prepared_assembly' not in m for m in task['models']))
            component = task['retained_requirements'][0]['components'][1]
            self.assertEqual(component['location'], [.25, 0, .5])
            return self.fixture.empty_audit()
        planner = FakePlanner(respond)
        result = self.fixture.prepare(planner, self.models)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.fixture.good)
        self.fixture.prepare(FakePlanner(lambda *args: self.fail('Keep approved audit')), self.models)
        self.assertEqual(len(planner.calls), 1)

    def test_audit_interruption_keeps_model_fingerprints_across_index_pages(self):
        self.helper.saved([self.fixture.good], audit_version=0)
        seen = []
        def interrupted(stage, schema, task):
            if seen:
                raise RuntimeError('Interrupted audit')
            seen.extend(m['path'] for m in task['models'])
            return self.fixture.empty_audit()
        with patch('codex_blender.asset_context.TASK_BUDGET_BYTES', 8000):
            with self.assertRaisesRegex(RuntimeError, 'Interrupted audit'):
                self.fixture.prepare(FakePlanner(interrupted), self.models)
            def resumed(stage, schema, task):
                self.assertFalse(set(seen) & {m['path'] for m in task['models']})
                return self.fixture.empty_audit()
            self.fixture.prepare(FakePlanner(resumed), self.models)
        state = self.helper.read_state()
        self.assertEqual(set(state['audit_checked_models']), {fingerprint(compact_model(m)) for m in self.models})

    def test_one_index_page_audit_addition_fetches_details_before_generation(self):
        self.helper.saved([self.fixture.good], audit_version=0)
        calls = []
        def respond(stage, schema, task):
            calls.append(stage)
            if stage == 'assets-audit':
                return {'additions': [self.fixture.requirement('left', 'left block', missing='Need left block')],
                        'issues': [], 'constraints': []}
            if stage == 'assets-select':
                return {'paths': ['core-cube.glb']}
            return {'fixes': [{'token': task['unresolved_requirements'][0]['token'],
                              'requirement': self.fixture.requirement('left', 'left block')}]}
        result = self.fixture.prepare(FakePlanner(respond), self.models)
        self.assertEqual(calls, ['assets-audit', 'assets-select', 'assets-expanded'])
        self.assertFalse(result.requirements[-1].missing)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.fixture.good)

    def test_initial_inventory_selects_from_whole_library_and_loads_only_selected_recipes(self):
        chosen = self.models[-1]
        calls = []
        def respond(stage, schema, task):
            calls.append(stage)
            if stage == 'assets-select':
                self.assertEqual({m['path'] for m in task['models']}, {m['path'] for m in self.models})
                return {'paths': [chosen['path']]}
            if stage == 'assets':
                # Selected assemblies are referenced, not transcribed: the planner
                # sees every part/bone name, the app hydrates the full recipe.
                from codex_blender.inventory_recipes import RecipeAssetPreparation
                self.assertIs(schema, RecipeAssetPreparation)
                self.assertFalse([m for m in task['models'] if 'prepared_assembly' in m])
                recipes = [m for m in task['models'] if 'recipe_summary' in m]
                self.assertEqual([m['path'] for m in recipes], [chosen['path']])
                self.assertEqual(recipes[0]['recipe_summary']['parts'],
                                 [o['name'] for o in chosen['prepared_assembly']['objects']])
                return {'requirements': [self.fixture.good], 'constraints': []}
            self.assertEqual(stage, 'assets-audit')
            return self.fixture.empty_audit()
        self.fixture.prepare(FakePlanner(respond), self.models)
        self.assertEqual(calls, ['assets-select', 'assets', 'assets-audit'])


if __name__ == '__main__':
    unittest.main()
