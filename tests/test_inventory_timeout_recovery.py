"""Expanded lookup reduces work without skipping library candidates or saved rigs."""
import copy
import json
import unittest
from unittest.mock import patch

from codex_blender import director
from codex_blender.asset_preparation import PreparedRequirement
from codex_blender.inventory_planning import InventorySession, EXPANDED_TIMEOUT_RECOVERIES
from codex_blender.planning import signature
from tests import test_inventory_batches as fixtures
from tests.test_inventory_planning import FakePlanner


class ExpandedTimeoutRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.batches = fixtures.InventoryBatchTests()
        self.batches.setUp()
        self.addCleanup(self.batches.doCleanups)
        self.fixture = self.batches.fixture

    def missing(self):
        return [self.fixture.requirement('left', 'left block', missing='Need a left block.'),
                self.fixture.requirement('telescope', 'telescope', missing='Need a telescope.')]

    def unchanged(self, task):
        return {'unchanged_tokens': [item['token'] for item in task['unresolved_requirements']]}

    def planner(self, responder):
        return FakePlanner(responder)

    def test_unchanged_tokens_preserve_partial_rig_exactly_and_survive_resume(self):
        old = copy.deepcopy(self.fixture.good)
        old['missing'] = 'Add a wrist while preserving the drive.'
        self.batches.saved([old])

        def respond(stage, model, task):
            self.assertEqual(stage, 'assets-expanded')
            pending = task['unresolved_requirements'][0]['requirement']
            self.assertEqual(PreparedRequirement.model_validate(pending).model_dump(mode='json'), old)
            return self.unchanged(task)

        result = self.fixture.prepare(self.planner(respond))

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)
        self.fixture.prepare(self.planner(lambda *args: self.fail('Reviewed tokens must survive resume')))

    def test_compact_recipe_fix_loads_complete_rig_locally(self):
        old = self.missing()[0]
        self.batches.saved([old])
        models = copy.deepcopy(self.fixture.models)
        models[0]['prepared_assembly'] = {key: copy.deepcopy(self.fixture.good[key])
                                         for key in ('objects', 'rigs')}

        def respond(stage, model, task):
            self.assertEqual(stage, 'assets-expanded')
            catalog = next(item for item in task['models'] if item['path'] == models[0]['path'])
            self.assertNotIn('prepared_assembly', catalog)
            self.assertIn('recipe_summary', catalog)
            row = {**old, 'recipe_asset': models[0]['path'], 'missing': ''}
            return {'fixes': [{'token': 'r0001', 'requirement': row}]}

        result = self.fixture.prepare(self.planner(respond), models)

        self.assertEqual(result.requirements[0].model_dump(mode='json')['objects'], self.fixture.good['objects'])
        self.assertEqual(result.requirements[0].model_dump(mode='json')['rigs'], self.fixture.good['rigs'])
        self.assertFalse(result.requirements[0].missing)

    def test_timeout_splits_targets_automatically_without_replaying_completed_asset(self):
        self.batches.saved([self.fixture.good, *self.missing()])
        seen = []

        def respond(stage, model, task):
            self.assertEqual(stage, 'assets-expanded')
            tokens = [item['token'] for item in task['unresolved_requirements']]
            seen.append(tokens)
            if len(tokens) > 1:
                raise director.PlannerTimedOut('Simulated 180 second timeout')
            return self.unchanged(task)

        result = self.fixture.prepare(self.planner(respond))

        self.assertEqual(seen, [['r0002', 'r0003'], ['r0002'], ['r0003']])
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.fixture.good)
        self.assertEqual(self.batches.read_state()['expanded_search']['timeout_recoveries'], 1)
        self.assertIn('Expanded lookup recovery: single_targets',
                      (self.fixture.path/'planning.log').read_text(encoding='utf-8'))

    def test_split_decision_and_unchanged_result_survive_interruption(self):
        self.batches.saved([self.fixture.good, *self.missing()])

        def interrupted(stage, model, task):
            tokens = [item['token'] for item in task['unresolved_requirements']]
            if len(tokens) > 1:
                raise director.PlannerTimedOut('Split this request')
            if tokens == ['r0003']:
                raise director.PlannerInterrupted('Explicit pause')
            return self.unchanged(task)

        with self.assertRaisesRegex(director.PlannerInterrupted, 'Explicit pause'):
            self.fixture.prepare(self.planner(interrupted))
        self.assertNotIn('searched_library', self.batches.read_state())
        resumed = []

        def resume(stage, model, task):
            tokens = [item['token'] for item in task['unresolved_requirements']]
            resumed.append(tokens)
            return self.unchanged(task)

        self.fixture.prepare(self.planner(resume))

        self.assertEqual(resumed, [['r0003']])

    def test_single_target_timeout_splits_catalog_and_finds_last_model(self):
        self.batches.saved([self.fixture.good, self.missing()[1]])
        models = self.fixture.models
        seen = []

        def respond(stage, model, task):
            paths = [item['path'] for item in task['models']]
            if len(paths) > 1:
                raise director.PlannerTimedOut('Reduce catalog')
            seen.extend(paths)
            if paths == [models[-1]['path']]:
                row = self.fixture.requirement('telescope', 'telescope', paths[0])
                return {'fixes': [{'token': 'r0002', 'requirement': row}]}
            return self.unchanged(task)

        result = self.fixture.prepare(self.planner(respond))

        self.assertEqual(seen, [item['path'] for item in models])
        self.assertEqual(result.requirements[1].objects[0].asset, models[-1]['path'])
        self.assertFalse(result.requirements[1].missing)

    def test_catalog_split_resume_skips_completed_child_page(self):
        self.batches.saved([self.fixture.good, self.missing()[1]])
        models = self.fixture.models[:2]

        def interrupted(stage, model, task):
            paths = [item['path'] for item in task['models']]
            if len(paths) > 1:
                raise director.PlannerTimedOut('Reduce catalog')
            if paths == [models[-1]['path']]:
                raise director.PlannerInterrupted('Pause after first child page')
            return self.unchanged(task)

        with self.assertRaisesRegex(director.PlannerInterrupted, 'Pause after first child'):
            self.fixture.prepare(self.planner(interrupted), models)
        resumed = []

        def resume(stage, model, task):
            resumed.append([item['path'] for item in task['models']])
            return self.unchanged(task)

        self.fixture.prepare(self.planner(resume), models)

        self.assertEqual(resumed, [[models[-1]['path']]])

    def test_partial_valid_response_is_not_replayed_after_later_timeout_and_pause(self):
        self.batches.saved([self.fixture.good, *self.missing()])
        calls = 0

        def interrupted(stage, model, task):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {'unchanged_tokens': ['r0002']}
            if calls == 2:
                raise director.PlannerTimedOut('Timeout after partial response')
            raise director.PlannerInterrupted('Pause during smaller retry')

        with self.assertRaisesRegex(director.PlannerInterrupted, 'Pause during smaller retry'):
            self.fixture.prepare(self.planner(interrupted))
        resumed = []

        def resume(stage, model, task):
            resumed.extend(item['token'] for item in task['unresolved_requirements'])
            return self.unchanged(task)

        self.fixture.prepare(self.planner(resume))

        self.assertEqual(resumed, ['r0003'])

    def test_large_partial_requirements_split_before_first_request(self):
        old = copy.deepcopy(self.fixture.good)
        old['missing'] = 'Add articulation.'
        self.batches.saved([old, *self.missing()])
        seen = []

        def respond(stage, model, task):
            seen.append([item['token'] for item in task['unresolved_requirements']])
            return self.unchanged(task)

        with patch('codex_blender.inventory_planning.EXPANDED_REQUIREMENT_BYTES', 500):
            self.fixture.prepare(self.planner(respond))

        self.assertEqual(seen, [['r0001'], ['r0002'], ['r0003']])

    def test_quota_or_explicit_pause_does_not_start_timeout_recovery(self):
        for message in ('quota exceeded', 'Explicit pause'):
            with self.subTest(message=message):
                self.batches.saved([self.fixture.good, *self.missing()])
                def respond(*args):
                    raise director.PlannerInterrupted(message)
                planner = self.planner(respond)
                with self.assertRaisesRegex(director.PlannerInterrupted, message):
                    self.fixture.prepare(planner)
                self.assertEqual(len(planner.calls), 1)
                self.assertNotIn('timeout_recoveries', self.batches.read_state().get('expanded_search', {}))

    def test_persistent_timeout_has_durable_budget_and_never_marks_library_searched(self):
        self.batches.saved([self.fixture.good, *self.missing()], expanded_search={
            'library': fixtures.fingerprint(self.fixture.models), 'pages': {}, 'paths': {},
            'timeout_recoveries': EXPANDED_TIMEOUT_RECOVERIES})

        def respond(*args):
            raise director.PlannerTimedOut('Service still unavailable')

        for _ in range(2):
            planner = self.planner(respond)
            with self.assertRaisesRegex(director.PlannerTimedOut, 'Service still unavailable'):
                self.fixture.prepare(planner)
            saved = self.batches.read_state()
            self.assertEqual(len(planner.calls), 1)
            self.assertNotIn('searched_library', saved)
            self.assertEqual(saved['expanded_search']['timeout_recoveries'], EXPANDED_TIMEOUT_RECOVERIES)
            self.assertEqual(saved['entries'][0]['value'], self.fixture.good)

    def test_unchanged_tokens_cannot_bypass_validation_or_touch_retained_rows(self):
        cases = [(['r0001'], False, False), (['r0001', 'r0001'], True, False),
                 (['r0002'], True, False), (['r0001'], True, True)]
        for tokens, allow, invalid in cases:
            with self.subTest(tokens=tokens, allow=allow, invalid=invalid):
                row = self.missing()[0]
                if invalid:
                    row['count'] = 0
                self.batches.saved([row, self.fixture.good])
                session = InventorySession(self.fixture.pid, self.fixture.draft, self.fixture.root,
                                           self.fixture.models, signature(self.fixture.draft), None)
                before = copy.deepcopy(session.state['entries'])
                session.capture_patch(json.dumps({'unchanged_tokens': tokens}), {'r0001'},
                                      allow_unchanged=allow)
                self.assertTrue(session.batch_errors)
                self.assertFalse(session.applied)
                self.assertEqual(session.state['entries'], before)

    def test_conflicting_unchanged_token_cannot_apply_a_fix(self):
        old = self.missing()[0]
        self.batches.saved([old])
        session = InventorySession(self.fixture.pid, self.fixture.draft, self.fixture.root,
                                   self.fixture.models, signature(self.fixture.draft), None)
        before = copy.deepcopy(session.state['entries'])
        session.capture_patch(json.dumps({'unchanged_tokens': ['r0001'], 'fixes': [
            {'token': 'r0001', 'requirement': self.fixture.requirement('left', 'left block')}]}),
            {'r0001'}, allow_unchanged=True)
        self.assertTrue(session.batch_errors)
        self.assertFalse(session.applied)
        self.assertEqual(session.state['entries'], before)

    def test_compact_recipe_cannot_move_a_valid_existing_rig_root(self):
        old = copy.deepcopy(self.fixture.good)
        old['missing'] = 'Add articulation without moving the drive.'
        self.batches.saved([old])
        models = copy.deepcopy(self.fixture.models)
        recipe = {key: copy.deepcopy(old[key]) for key in ('objects', 'rigs')}
        recipe['objects'][0]['location'] = [5, 0, 0]
        models[0]['prepared_assembly'] = recipe
        self.fixture.draft.max_repair_attempts = 0

        def respond(stage, model, task):
            row = {**old, 'objects': [], 'rigs': [], 'required_links': [],
                   'recipe_asset': models[0]['path'], 'missing': ''}
            return {'fixes': [{'token': 'r0001', 'requirement': row}]}

        result = self.fixture.prepare(self.planner(respond), models)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)

    def test_conflicting_transfer_cannot_mark_unchanged_token_reviewed(self):
        self.batches.saved([self.missing()[0], self.fixture.good])
        session = InventorySession(self.fixture.pid, self.fixture.draft, self.fixture.root,
                                   self.fixture.models, signature(self.fixture.draft), None)
        before = copy.deepcopy(session.state['entries'])
        session.capture_patch(json.dumps({'unchanged_tokens': ['r0001'], 'transfers': [
            {'source_token': 'r0001', 'destination_token': 'r0002', 'object': 'part',
             'parent': 'drive_root', 'location': [0, 0, 0]}]}), {'r0001'}, allow_unchanged=True)
        self.assertTrue(session.batch_errors)
        self.assertFalse(session.applied)
        self.assertEqual(session.state['entries'], before)


if __name__ == '__main__':
    unittest.main()
