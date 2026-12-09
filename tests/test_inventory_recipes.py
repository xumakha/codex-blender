"""Recipe references keep planner requests small and retain authoritative moving parts."""
import copy
import json
import unittest
from unittest.mock import patch

from codex_blender.asset_preparation import AssetPreparation, validate_preparation
from codex_blender.inventory_recipes import (
    RecipeAssetPreparation, hydrate_inventory, prepared_inventory, recipe_catalog)
from codex_blender.models import Object, Rig
from codex_blender.planner_input import input_bytes, task_json
from tests import test_inventory_planning as fixtures, test_inventory_batches as batches


class InventoryRecipeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        helper = batches.InventoryBatchTests()
        helper.fixture = self.fixture
        self.models = helper.library(24)
        self.chosen = self.models[-1]

    def row(self):
        row = self.fixture.requirement('drive', 'gear drive')
        row.update(recipe_asset=self.chosen['path'], objects=[])
        return row

    def test_hydration_preserves_exact_parts_rig_materials_and_parent_links(self):
        recipe = self.chosen['prepared_assembly']
        recipe['objects'][1].update(recolor='#FF9900', roughness=.6, asset_pivot=[0, 0, .5])
        before = copy.deepcopy(self.models)
        value = RecipeAssetPreparation(requirements=[self.row()])
        prepared = prepared_inventory(value, self.models)
        row = prepared.requirements[0]
        self.assertEqual(row.objects, [Object.model_validate(obj) for obj in recipe['objects']])
        self.assertEqual(row.rigs, [Rig.model_validate(rig) for rig in recipe['rigs']])
        self.assertEqual([link.model_dump() for link in row.required_links], [
            {'child': obj['name'], 'parent': obj['parent']}
            for obj in recipe['objects'] if obj.get('parent')])
        validate_preparation(prepared, self.models, self.fixture.draft.prompt, self.fixture.root)
        row.objects[1].location = (10, 0, 0)
        self.assertEqual(self.models, before)

    def test_compact_catalog_keeps_all_part_and_bone_names_without_recipe_payload(self):
        catalog = recipe_catalog([self.chosen])
        item = catalog[0]
        self.assertNotIn('prepared_assembly', item)
        self.assertEqual(item['recipe_summary']['parts'], [
            obj['name'] for obj in self.chosen['prepared_assembly']['objects']])
        self.assertEqual(item['recipe_summary']['rigs'][0]['bones'], ['shaft'])
        self.assertLess(input_bytes(task_json(catalog)), input_bytes(task_json([self.chosen])) // 2)

    def test_missing_component_keeps_the_original_partial_assembly(self):
        row = self.row()
        row['missing'] = 'Add the missing connector without replacing the drive.'
        prepared = prepared_inventory(RecipeAssetPreparation(requirements=[row]), self.models)
        self.assertEqual(prepared.requirements[0].missing, row['missing'])
        self.assertEqual(len(prepared.requirements[0].objects), len(self.chosen['prepared_assembly']['objects']))
        self.assertTrue(prepared.requirements[0].rigs)

    def test_simple_models_keep_actionable_pivots_and_attachment_metadata(self):
        model = {'path': 'gear.glb', 'name': 'Gear', 'pivot': [0, 0, .5],
                 'movable_parts': ['shaft'], 'attachment_points': {'shaft': [0, 0, .5]}}
        self.assertEqual(recipe_catalog([model]), [model])

    def test_nonobject_response_is_a_recoverable_validation_error(self):
        with self.assertRaises(ValueError):
            hydrate_inventory([], self.models, retain_invalid=True)

    def test_large_completed_recipe_keeps_all_parent_links(self):
        recipe = self.chosen['prepared_assembly']
        recipe['objects'].extend({'name':f'extra_{i}','kind':'model','asset':'core-cube.glb',
            'parent':'drive_root','location':[i*.1,1,0]} for i in range(160))
        prepared = prepared_inventory(RecipeAssetPreparation(requirements=[self.row()]), self.models)
        self.assertGreater(len(prepared.requirements[0].required_links), 150)
        self.assertEqual(len(prepared.requirements[0].required_links), len(recipe['objects'])-1)
        validate_preparation(prepared,self.models,self.fixture.draft.prompt,self.fixture.root)

    def test_unknown_reference_and_attempted_recipe_overrides_are_rejected(self):
        for changes in ({'recipe_asset': '../../outside.glb'},
                        {'recipe_asset': 'gear.glb'},
                        {'objects': [{'name': 'replacement', 'kind': 'empty'}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                prepared_inventory(RecipeAssetPreparation(requirements=[{**self.row(), **changes}]), self.models)

    def test_reference_tolerates_windows_separators_and_case(self):
        path = self.chosen['path']
        for variant in (path.replace('/', '\\'), path.upper(), f' {path} '):
            with self.subTest(variant=variant):
                row = {**self.row(), 'recipe_asset': variant}
                prepared = prepared_inventory(RecipeAssetPreparation(requirements=[row]), self.models)
                self.assertEqual(len(prepared.requirements[0].objects),
                                 len(self.chosen['prepared_assembly']['objects']))

    def test_large_catalog_encodes_each_model_once(self):
        from codex_blender import inventory_planning
        session = type('Session', (), {})()
        encode = inventory_planning.task_json
        with patch.object(inventory_planning, 'task_json', side_effect=encode) as counted:
            first = inventory_planning.InventorySession.large_catalog(session, self.models)
            again = inventory_planning.InventorySession.large_catalog(session, self.models)
        self.assertEqual(first, again)
        self.assertEqual(counted.call_count, 2*len(self.models))

    def test_bad_reference_does_not_discard_valid_siblings(self):
        valid = self.row()
        invalid = {**self.row(), 'id': 'left', 'recipe_asset': 'missing.glb'}
        data = hydrate_inventory({'requirements': [valid, invalid]}, self.models, retain_invalid=True)
        self.assertNotIn('recipe_asset', data['requirements'][0])
        self.assertTrue(data['requirements'][0]['rigs'])
        self.assertEqual(data['requirements'][1], invalid)

    def test_small_catalog_with_assembly_still_uses_references(self):
        # Regression: input savings below RECIPE_RETRIEVAL_BYTES made the planner
        # transcribe ~110 existing parts and time out. Output cost decides here.
        seen = []
        def respond(stage, schema, task):
            if stage == 'assets-select':
                return {'paths': [self.chosen['path']]}
            if stage == 'assets':
                seen.append(schema)
                self.assertTrue(all('prepared_assembly' not in model for model in task['models']))
                return {'requirements': [self.row()], 'constraints': []}
            return self.fixture.empty_audit()
        with patch('codex_blender.inventory_planning.RECIPE_RETRIEVAL_BYTES', 10**9):
            prepared = self.fixture.prepare(fixtures.FakePlanner(respond), self.models)
        self.assertEqual(seen, [RecipeAssetPreparation])
        self.assertEqual(len(prepared.requirements[0].objects),
                         len(self.chosen['prepared_assembly']['objects']))

    def test_initial_inventory_hydrates_before_validation_and_reuses_durable_rows(self):
        calls = []
        def respond(stage, schema, task):
            calls.append(stage)
            if stage == 'assets-select':
                return {'paths': [self.chosen['path']]}
            if stage == 'assets':
                self.assertIs(schema, RecipeAssetPreparation)
                self.assertTrue(all('prepared_assembly' not in model for model in task['models']))
                return {'requirements': [self.row()], 'constraints': []}
            self.assertEqual(stage, 'assets-audit')
            return self.fixture.empty_audit()
        with patch('codex_blender.inventory_planning.RECIPE_RETRIEVAL_BYTES', 1000):
            first = self.fixture.prepare(fixtures.FakePlanner(respond), self.models)
            resumed = self.fixture.prepare(fixtures.FakePlanner(
                lambda *args: self.fail('Retain the completed inventory')), self.models)
        self.assertEqual(calls, ['assets-select', 'assets', 'assets-audit'])
        self.assertEqual(first, resumed)
        saved = json.loads((self.fixture.path/'inventory-state.json').read_text(encoding='utf-8'))
        self.assertNotIn('recipe_asset', saved['entries'][0]['value'])
        self.assertEqual(AssetPreparation(requirements=[saved['entries'][0]['value']]), first)


if __name__ == '__main__':
    unittest.main()
