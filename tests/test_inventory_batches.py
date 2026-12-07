"""Large catalogs stay searchable and durable without oversized planner calls."""
import copy
import json
import unittest
from unittest.mock import patch

from codex_blender import director
from codex_blender.asset_context import catalog_batches, compact_model
from codex_blender.asset_preparation import POLICY_VERSION, fingerprint
from codex_blender.inventory_planning import AUDIT_VERSION
from codex_blender.planner_input import TASK_BUDGET_BYTES, input_bytes, task_json
from codex_blender.planning import signature
from tests import test_inventory_planning as fixtures


class InventoryBatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def library(self, count=8):
        recipe = {'objects': copy.deepcopy(self.fixture.good['objects']),
                  'rigs': copy.deepcopy(self.fixture.good['rigs'])}
        recipe['objects'] += [{'name': f'part_{i}', 'kind': 'model', 'asset': 'core-cube.glb',
                               'parent': 'drive_root', 'location': [i, 0, 0]}
                              for i in range(40)]
        return [*self.fixture.models, *[
            {'path': f'assembly-{i}.glb', 'name': f'Mô hình "{i}" \\ cây 🛷',
             'prepared_assembly': copy.deepcopy(recipe)} for i in range(count)]]

    def saved(self, rows, **extra):
        fixture = self.fixture
        state = {'version': 1, 'source_signature': signature(fixture.draft), 'policy': POLICY_VERSION,
                 'root': str(fixture.root.resolve()), 'constraints': [], 'audit_version': AUDIT_VERSION,
                 'entries': [{'token': f'r{i:04d}', 'value': row} for i, row in enumerate(rows, 1)]}
        state.update(extra)
        (fixture.path/'inventory-state.json').write_text(json.dumps(state), encoding='utf-8')

    def read_state(self):
        return json.loads((self.fixture.path/'inventory-state.json').read_text(encoding='utf-8'))

    def unchanged(self, task):
        return {'fixes': [{'token': item['token'], 'requirement': item['requirement']}
                          for item in task['unresolved_requirements']]}

    def test_default_budget_pages_over_limit_library_without_losing_recipes(self):
        models = self.library(220)
        before = copy.deepcopy(models)
        context = {'prompt': 'Tìm mô hình 🛷 và giữ nguyên các khớp.'}
        self.assertGreater(input_bytes(task_json({**context, 'models': models})), 1_048_576)

        batches = catalog_batches(models, context)

        self.assertGreater(len(batches), 1)
        self.assertEqual([item for batch in batches for item in batch], [compact_model(m) for m in models])
        for batch in batches:
            self.assertLessEqual(input_bytes(task_json({**context, 'models': batch})), TASK_BUDGET_BYTES)
        self.assertEqual(models, before)

    def test_oversized_single_recipe_fails_locally_without_truncating_rig(self):
        models = self.library()
        before = copy.deepcopy(models)
        with self.assertRaisesRegex(ValueError, 'recipe vượt giới hạn'):
            catalog_batches(models, {'prompt': 'Retain every part'}, budget=500)
        self.assertEqual(models, before)

    def test_expanded_pages_find_late_asset_and_stop_touching_completed_rows(self):
        fixture = self.fixture
        missing = [fixture.requirement('left', 'left block', missing='Need a left block.'),
                   fixture.requirement('telescope', 'telescope', missing='Need a telescope.')]
        self.saved([fixture.good, *missing])
        fixtures.write_glb(fixture.root/'new-telescope.glb')
        models = [*self.library(), {'path': 'new-telescope.glb', 'name': 'New telescope'}]
        seen = set()
        calls = 0

        def respond(stage, model, task):
            nonlocal calls
            self.assertEqual(stage, 'assets-expanded')
            self.assertLessEqual(input_bytes(task_json(task)), 8000)
            paths = {row['path'] for row in task['models']}
            seen.update(paths)
            calls += 1
            pending = task['unresolved_requirements']
            if calls > 1:
                self.assertEqual([row['requirement']['id'] for row in pending], ['telescope'])
            fixes = []
            for item in pending:
                row = item['requirement']
                if row['id'] == 'left':
                    row = fixture.requirement('left', 'left block')
                elif 'new-telescope.glb' in paths:
                    row = fixture.requirement('telescope', 'telescope', 'new-telescope.glb')
                fixes.append({'token': item['token'], 'requirement': row})
            return {'fixes': fixes}

        with patch('codex_blender.asset_context.TASK_BUDGET_BYTES', 8000):
            result = fixture.prepare(fixtures.FakePlanner(respond), models)

        self.assertGreater(calls, 1)
        self.assertEqual(seen, {m['path'] for m in models})
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.requirements[-1].objects[0].asset, 'new-telescope.glb')
        self.assertEqual(self.read_state()['searched_library'], fingerprint(models))

    def test_expanded_resume_skips_searched_pages_with_unresolved_geometry(self):
        fixture = self.fixture
        missing = fixture.requirement('telescope', 'telescope', missing='Need a telescope.')
        self.saved([fixture.good, missing])
        models = self.library()
        searched = []

        def interrupted(stage, model, task):
            self.assertEqual(stage, 'assets-expanded')
            if searched:
                raise director.PlannerInterrupted('Simulated pause')
            searched.append({row['path'] for row in task['models']})
            return self.unchanged(task)

        with patch('codex_blender.asset_context.TASK_BUDGET_BYTES', 8000):
            with self.assertRaisesRegex(director.PlannerInterrupted, 'Simulated pause'):
                fixture.prepare(fixtures.FakePlanner(interrupted), models)
            saved = self.read_state()
            self.assertNotIn('searched_library', saved)
            self.assertEqual(len(saved['expanded_search']['pages']), 1)

            def resume(stage, model, task):
                self.assertEqual(stage, 'assets-expanded')
                paths = {row['path'] for row in task['models']}
                self.assertFalse(paths & searched[0])
                searched.append(paths)
                return self.unchanged(task)

            result = fixture.prepare(fixtures.FakePlanner(resume), models)
            unused = fixtures.FakePlanner(lambda *args: self.fail('Completed lookup must survive resume'))
            self.assertEqual(fixture.prepare(unused, models), result)

        self.assertEqual(set().union(*searched), {row['path'] for row in models})
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.requirements[1].missing, missing['missing'])

    def test_audit_resume_keeps_additions_and_skips_completed_catalog_pages(self):
        fixture = self.fixture
        self.saved([fixture.good], audit_version=0)
        models = self.library()
        checked = []

        def interrupted(stage, model, task):
            self.assertEqual(stage, 'assets-audit')
            if checked:
                raise director.PlannerInterrupted('Simulated audit pause')
            checked.append({row['path'] for row in task['models']})
            return {'additions': [fixture.requirement('left', 'left block')], 'issues': [], 'constraints': []}

        with patch('codex_blender.asset_context.TASK_BUDGET_BYTES', 8000):
            with self.assertRaisesRegex(director.PlannerInterrupted, 'Simulated audit pause'):
                fixture.prepare(fixtures.FakePlanner(interrupted), models)
            self.assertNotEqual(self.read_state()['audit_version'], AUDIT_VERSION)
            self.assertEqual([row['value']['id'] for row in self.read_state()['entries']], ['drive', 'left'])

            def resume(stage, model, task):
                self.assertEqual(stage, 'assets-audit')
                self.assertLessEqual(input_bytes(task_json(task)), 8000)
                paths = {row['path'] for row in task['models']}
                self.assertFalse(paths & checked[0])
                checked.append(paths)
                return fixture.empty_audit()

            result = fixture.prepare(fixtures.FakePlanner(resume), models)

        self.assertEqual(set().union(*checked), {row['path'] for row in models})
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(self.read_state()['audit_version'], AUDIT_VERSION)

    def test_audit_addition_reuses_asset_from_another_page_before_generation(self):
        fixture = self.fixture
        self.saved([fixture.good], audit_version=0)
        fixtures.write_glb(fixture.root/'new-telescope.glb')
        models = [*self.library(), {'path': 'new-telescope.glb', 'name': 'Telescope'}]
        audit_calls = 0
        lookup_calls = 0

        def respond(stage, model, task):
            nonlocal audit_calls, lookup_calls
            self.assertLessEqual(input_bytes(task_json(task)), 8000)
            if stage == 'assets-audit':
                audit_calls += 1
                if audit_calls == 1:
                    return {'additions': [fixture.requirement('telescope', 'telescope', missing='Need a telescope.')],
                            'issues': [], 'constraints': []}
                return fixture.empty_audit()
            self.assertEqual(stage, 'assets-expanded')
            lookup_calls += 1
            if 'new-telescope.glb' in {row['path'] for row in task['models']}:
                return {'fixes': [{'token': task['unresolved_requirements'][0]['token'],
                                  'requirement': fixture.requirement('telescope', 'telescope', 'new-telescope.glb')}]}
            return self.unchanged(task)

        with patch('codex_blender.asset_context.TASK_BUDGET_BYTES', 8000):
            result = fixture.prepare(fixtures.FakePlanner(respond), models)

        self.assertGreater(audit_calls, 1)
        self.assertGreater(lookup_calls, 1)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.requirements[-1].objects[0].asset, 'new-telescope.glb')
        self.assertFalse(result.requirements[-1].missing)


if __name__ == '__main__':
    unittest.main()
