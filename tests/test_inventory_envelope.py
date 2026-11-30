"""Malformed inventory envelopes retain usable rows and remain repairable."""
import copy
import json
import unittest

from codex_blender.asset_preparation import POLICY_VERSION
from codex_blender.inventory_planning import AUDIT_VERSION
from codex_blender.planning import signature
from tests import test_inventory_planning as inventory_fixtures


FakePlanner = inventory_fixtures.FakePlanner


class InventoryEnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = inventory_fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def write_state(self, entries, **changes):
        fixture = self.fixture
        state = {'version': 1, 'source_signature': signature(fixture.draft), 'policy': POLICY_VERSION,
                 'root': str(fixture.root.resolve()), 'entries': entries, 'constraints': [],
                 'audit_version': AUDIT_VERSION}
        state.update(changes)
        (fixture.path / 'inventory-state.json').write_text(json.dumps(state), encoding='utf-8')

    def read_state(self):
        return json.loads((self.fixture.path / 'inventory-state.json').read_text(encoding='utf-8'))

    def test_unhashable_requirement_id_is_repaired_without_losing_valid_sibling(self):
        fixture = self.fixture
        bad = fixture.requirement('left', 'left block')
        bad['id'] = []

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [fixture.good, bad], 'constraints': []}
            if stage == 'assets-audit':
                return fixture.empty_audit()
            rejected = task['invalid_requirements']
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0]['requirement'], bad)
            self.assertEqual([row['id'] for row in task['retained_requirements']], ['drive'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': fixture.requirement('left', 'left block')}]}

        result = fixture.prepare(FakePlanner(respond))
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual([row.id for row in result.requirements], ['drive', 'left'])

    def test_bad_saved_entry_envelope_falls_back_to_matching_legacy_preparation(self):
        fixture = self.fixture
        self.write_state([None])
        legacy = {'policy': POLICY_VERSION, 'source_signature': signature(fixture.draft),
                  'library_fingerprint': 'older', 'ready': True, 'inventory_audit_version': AUDIT_VERSION,
                  'requirements': [fixture.good], 'constraints': ['Keep the camera fixed.']}
        (fixture.path / 'asset-preparation.json').write_text(json.dumps(legacy), encoding='utf-8')
        unused = FakePlanner(lambda *args: self.fail('Completed legacy inventory should be reused.'))

        result = fixture.prepare(unused)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.constraints, ['Keep the camera fixed.'])
        self.assertEqual(self.read_state()['invalid_saved_entries'], [None])
        self.assertEqual(unused.calls, [])

    def test_malformed_saved_wrapper_is_pending_and_valid_wrapper_is_retained(self):
        fixture = self.fixture
        self.write_state([{'token': 'r0001', 'value': fixture.good}, None])

        def respond(stage, model, task):
            self.assertNotEqual(stage, 'assets')
            if stage == 'assets-audit':
                return fixture.empty_audit()
            rejected = task['invalid_requirements']
            self.assertEqual(len(rejected), 1)
            self.assertIsNone(rejected[0]['requirement'])
            self.assertEqual([row['id'] for row in task['retained_requirements']], ['drive'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': fixture.requirement('left', 'left block')}]}

        result = fixture.prepare(FakePlanner(respond))

        self.assertEqual([row.id for row in result.requirements], ['drive', 'left'])
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)

    def test_null_initial_requirement_is_not_silently_dropped(self):
        fixture = self.fixture

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [fixture.good, None], 'constraints': []}
            if stage == 'assets-audit':
                return fixture.empty_audit()
            rejected = task['invalid_requirements']
            self.assertEqual(len(rejected), 1)
            self.assertIsNone(rejected[0]['requirement'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': fixture.requirement('left', 'left block')}]}

        result = fixture.prepare(FakePlanner(respond))

        self.assertEqual([row.id for row in result.requirements], ['drive', 'left'])
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)

    def test_bad_audit_constraints_keep_additions_without_marking_audit_complete(self):
        fixture = self.fixture
        addition = fixture.requirement('left', 'left block')

        def invalid(stage, model, task):
            if stage == 'assets':
                return {'requirements': [fixture.good], 'constraints': []}
            return {'additions': [addition], 'issues': [], 'constraints': 'Hold the camera'}

        with self.assertRaisesRegex(ValueError, 'constraints'):
            fixture.prepare(FakePlanner(invalid))
        saved = self.read_state()
        self.assertNotEqual(saved.get('audit_version'), AUDIT_VERSION)
        self.assertEqual([entry['value']['id'] for entry in saved['entries']], ['drive', 'left'])

        def resumed(stage, model, task):
            self.assertEqual(stage, 'assets-audit')
            self.assertEqual([row['id'] for row in task['retained_requirements']], ['drive', 'left'])
            return {'additions': [], 'issues': [], 'constraints': ['Hold the camera']}

        result = fixture.prepare(FakePlanner(resumed))
        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.constraints, ['Hold the camera'])
        self.assertEqual(self.read_state()['audit_version'], AUDIT_VERSION)

    def test_bad_saved_constraints_trigger_audit_and_retain_valid_rows(self):
        fixture = self.fixture
        self.write_state([{'token': 'r0001', 'value': copy.deepcopy(fixture.good)}], constraints=None)

        def respond(stage, model, task):
            self.assertEqual(stage, 'assets-audit')
            return {'additions': [], 'issues': [], 'constraints': ['Hold the camera']}

        result = fixture.prepare(FakePlanner(respond))

        self.assertEqual(result.requirements[0].model_dump(mode='json'), fixture.good)
        self.assertEqual(result.constraints, ['Hold the camera'])
        self.assertIn('invalid_saved_constraints', self.read_state())


if __name__ == '__main__':
    unittest.main()
