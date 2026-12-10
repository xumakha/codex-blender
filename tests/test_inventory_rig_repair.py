"""Complete missing articulation without discarding an already validated rig."""
import copy
import json
import struct
import unittest

from codex_blender.asset_preparation import AssetPreparation
from codex_blender.inventory_planning import InventorySession
from codex_blender.planning import signature
from tests import test_inventory_planning as inventory_fixtures


FakePlanner = inventory_fixtures.FakePlanner


class InventoryRigRepairTests(unittest.TestCase):
    def setUp(self):
        self.fixture = inventory_fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def partial(self):
        row = copy.deepcopy(self.fixture.good)
        row['missing'] = 'Add the missing forearm articulation, preserving the existing rig and model.'
        row['required_links'] = [{'child': 'gear', 'parent': 'drive_root'}]
        return row

    def prepare_completion(self, old, fixed):
        fixture = self.fixture

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [old], 'constraints': []}
            if stage == 'assets-audit':
                return fixture.empty_audit()
            self.assertEqual(stage, 'assets-expanded')
            self.assertEqual([item['token'] for item in task['unresolved_requirements']], ['r0001'])
            return {'fixes': [{'token': 'r0001', 'requirement': fixed}]}

        planner = FakePlanner(respond)
        # The initial catalog retrieval deduplicates these rows, exercising the
        # expanded lookup path that completes an existing partial assembly.
        result = fixture.prepare(planner, models=fixture.models * 2)
        self.assertEqual(sum(call['stage'] == 'assets-expanded' for call in planner.calls), 1)
        return result

    def assert_resume_reuses(self, expected):
        planner = FakePlanner(lambda *args: self.fail('A completed rig must survive resume without replanning.'))
        result = self.fixture.prepare(planner, models=self.fixture.models * 2)
        self.assertEqual(result.model_dump(), expected.model_dump())
        self.assertEqual(planner.calls, [])

    def test_missing_completion_can_bind_new_geometry_to_an_existing_bone(self):
        old = self.partial()
        fixed = copy.deepcopy(old)
        fixed['missing'] = ''
        fixed['objects'].append({'name': 'forearm', 'kind': 'model', 'asset': 'core-cube.glb',
                                 'parent': 'drive_root', 'location': [0.25, 0, 0.5]})
        fixed['rigs'][0]['bones'][0]['objects'].append('forearm')

        result = self.prepare_completion(old, fixed)

        rig = result.requirements[0].rigs[0]
        self.assertEqual(rig.bones[0].objects, ['gear', 'forearm'])
        previous = copy.deepcopy(old['rigs'][0])
        current = rig.model_dump(mode='json')
        current['bones'][0]['objects'] = ['gear']
        self.assertEqual(current, previous)
        self.assert_resume_reuses(result)

    def test_semantic_gap_without_replacement_geometry_keeps_the_existing_assembly(self):
        fixture = self.fixture
        old = copy.deepcopy(fixture.good)
        old['required_links'] = [{'child':'gear','parent':'drive_root'}]
        session = InventorySession(fixture.pid, fixture.draft, fixture.root, fixture.models,
                                   signature(fixture.draft), None)
        session.capture_full(json.dumps({'requirements':[old],'constraints':[]}))
        session.state['entries'][0]['issue'] = 'An additional moving component is needed.'
        fixed = copy.deepcopy(old)
        fixed.update(objects=[], rigs=[], required_links=[], missing='Add one movable component; keep the rig.')
        session.capture_patch(json.dumps({'fixes':[{'token':'r0001','requirement':fixed}]}), {'r0001'})
        self.assertFalse(session.batch_errors)
        actual = session.state['entries'][0]['value']
        for key in ('objects','rigs','required_links'):
            self.assertEqual(actual[key], old[key])
        self.assertEqual(actual['missing'], fixed['missing'])

    def test_completion_restores_omitted_valid_rig_components_and_links_even_when_missing_is_cleared(self):
        old = self.partial()
        fixed = copy.deepcopy(old)
        fixed.update(missing='', objects=[{'name': 'forearm', 'kind': 'model',
                                          'asset': 'core-cube.glb'}], rigs=[], required_links=[])

        result = self.prepare_completion(old, fixed)

        row = result.requirements[0].model_dump(mode='json')
        self.assertEqual(row['rigs'], old['rigs'])
        by_name = {obj['name']: obj for obj in row['objects']}
        self.assertEqual({obj['name']: by_name[obj['name']] for obj in old['objects']},
                         {obj['name']: obj for obj in old['objects']})
        self.assertEqual(row['required_links'], old['required_links'])
        self.assertEqual(row['missing'], '')
        self.assert_resume_reuses(result)

    def split_completion(self):
        # Actual mesh-node names make preservation depend on geometry selected
        # from the source GLB, including wildcard expansion, rather than strings.
        document = {'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}],
                    'nodes': [{'name': name, 'mesh': 0}
                              for name in ('drive_upper', 'drive_lower', 'drive_grip')],
                    'scenes': [{'nodes': [0, 1, 2]}], 'scene': 0}
        payload = json.dumps(document).encode()
        payload += b' ' * (-len(payload) % 4)
        (self.fixture.root / 'gear.glb').write_bytes(
            struct.pack('<4sIII4s', b'glTF', 2, 20 + len(payload), len(payload), b'JSON') + payload)
        old = self.partial()
        old['objects'][1]['asset_nodes'] = ['drive_*']
        fixed = copy.deepcopy(old)
        fixed['missing'] = ''
        fixed['objects'][1]['asset_nodes'] = ['drive_upper']
        forearm = copy.deepcopy(fixed['objects'][1])
        forearm.update(name='forearm', asset_nodes=['drive_lower', 'drive_grip'])
        fixed['objects'].append(forearm)
        fixed['rigs'][0]['bones'].append({'name': 'wrist', 'parent': 'shaft',
                                          'head': [0, 0, .6], 'tail': [0, 0, .9],
                                          'objects': ['forearm']})
        return old, fixed

    def test_missing_articulation_can_partition_source_nodes_without_changing_existing_pivots(self):
        old, fixed = self.split_completion()

        result = self.prepare_completion(old, fixed)

        row = result.requirements[0].model_dump(mode='json')
        self.assertEqual(row['rigs'][0]['bones'][0], old['rigs'][0]['bones'][0])
        self.assertEqual([bone['name'] for bone in row['rigs'][0]['bones']], ['shaft', 'wrist'])
        for obj in row['objects'][1:]:
            self.assertEqual(obj['asset'], old['objects'][1]['asset'])
            for field in ('parent', 'location', 'rotation', 'scale', 'asset_pivot'):
                self.assertEqual(obj[field], old['objects'][1][field])
        self.assert_resume_reuses(result)

    def test_new_extracted_part_keeps_its_joint_origin_and_rebases_source_pivot_without_moving_mesh(self):
        old, fixed = self.split_completion()
        # The new object's origin is intentionally at an elbow; keeping the
        # source's old pivot would move its selected mesh upward by 30 cm.
        fixed['objects'][-1]['location'] = [.25, 0, .8]
        fixed['objects'][-1]['asset_pivot'] = [0, 0, 0]

        result = self.prepare_completion(old, fixed)

        row = result.requirements[0].model_dump(mode='json')
        forearm = next(obj for obj in row['objects'] if obj['name'] == 'forearm')
        self.assertEqual(forearm['location'], [.25, 0, .8])
        for value, expected in zip(forearm['asset_pivot'], [0, 0, .3]):
            self.assertAlmostEqual(value, expected)
        self.assertEqual(row['objects'][0], old['objects'][0])
        self.assertEqual(row['objects'][1]['asset_pivot'], old['objects'][1]['asset_pivot'])
        self.assertEqual(row['rigs'][0]['bones'][0], old['rigs'][0]['bones'][0])
        self.assertEqual(row['missing'], '')
        self.assert_resume_reuses(result)

    def test_added_same_source_instance_keeps_its_placement_when_no_source_nodes_are_partitioned(self):
        old, fixed = self.split_completion()
        old['missing'] = 'Add another independently placed drive component from the same source.'
        fixed['objects'][1]['asset_nodes'] = old['objects'][1]['asset_nodes'][:]
        fixed['objects'][-1]['location'] = [.25, .4, .5]

        result = self.prepare_completion(old, fixed)

        forearm = next(obj for obj in result.requirements[0].objects if obj.name == 'forearm')
        self.assertEqual(list(forearm.location), [.25, .4, .5])
        self.assertEqual(list(forearm.asset_pivot), [0, 0, 0])
        self.assertEqual(result.requirements[0].missing, '')

    def test_extracted_part_rebases_correctly_through_rotated_scaled_parent_hierarchies(self):
        old, fixed = self.split_completion()
        root_changes = {'location': [3, -2, 1], 'rotation': [30, 20, 40], 'scale': [2, 3, 4]}
        source_changes = {'scale': [2, 1, 3], 'asset_pivot': [.1, .2, .3]}
        for row in (old, fixed):
            row['objects'][0].update(copy.deepcopy(root_changes))
            row['objects'][1].update(copy.deepcopy(source_changes))
        fixed['objects'][-1].update(parent='forearm_pivot', location=[.6, -.8, 1.2],
                                     rotation=[0, 0, 0], scale=[4, 2, 6], asset_pivot=[.1, .2, .3])
        fixed['objects'].append({'name': 'forearm_pivot', 'kind': 'empty', 'parent': 'drive_root',
                                  'location': [.25, 0, .5], 'rotation': [0, 0, 90],
                                  'scale': [.5, .5, .5]})

        result = self.prepare_completion(old, fixed)

        row = result.requirements[0].model_dump(mode='json')
        forearm = next(obj for obj in row['objects'] if obj['name'] == 'forearm')
        self.assertEqual(forearm['location'], [.6, -.8, 1.2])
        self.assertEqual(forearm['parent'], 'forearm_pivot')
        # In drive_root coordinates, the old mesh base is [.45,-.2,-.4]
        # and the new joint origin [.65,.3,1.1]. Undoing Rz(90)*S(2,1,3)
        # gives this source pivot, independent of the outer parent's transform.
        for value, expected in zip(forearm['asset_pivot'], [.25, -.2, .5]):
            self.assertAlmostEqual(value, expected)
        self.assertEqual(row['objects'][0], old['objects'][0])
        self.assertEqual(row['objects'][1]['asset_pivot'], old['objects'][1]['asset_pivot'])
        self.assertEqual(row['rigs'][0]['bones'][0], old['rigs'][0]['bones'][0])
        self.assertEqual(row['missing'], '')

    def test_node_partition_cannot_silently_lose_a_previously_selected_mesh(self):
        old, fixed = self.split_completion()
        fixed['objects'][-1]['asset_nodes'] = ['drive_lower']
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        state = json.loads((self.fixture.path / 'inventory-state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['entries'][0]['value'], old)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)
        self.assertTrue(result.requirements[0].missing)
        self.assert_resume_reuses(result)

    def test_missing_completion_cannot_move_an_existing_bone_pivot(self):
        old = self.partial()
        fixed = copy.deepcopy(old)
        fixed['missing'] = ''
        fixed['rigs'][0]['bones'][0]['head'] = [.4, 0, 0]
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        state = json.loads((self.fixture.path / 'inventory-state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['entries'][0]['value'], old)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)
        self.assertTrue(result.requirements[0].missing)
        self.assert_resume_reuses(result)

    def test_missing_completion_cannot_remove_an_existing_geometry_binding(self):
        old = self.partial()
        fixed = copy.deepcopy(old)
        fixed['missing'] = ''
        fixed['rigs'][0]['bones'][0]['objects'] = []
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)
        self.assert_resume_reuses(result)

    def test_count_only_repair_does_not_authorize_partitioning_a_completed_rig(self):
        fixture = self.fixture
        old, fixed = self.split_completion()
        old.update(missing='', count=0)
        session = InventorySession(fixture.pid, fixture.draft, fixture.root, fixture.models,
                                   signature(fixture.draft), None)
        session.capture_full(json.dumps({'requirements': [old], 'constraints': []}))

        session.capture_patch(json.dumps({'fixes': [{'token': 'r0001', 'requirement': fixed}]}),
                              {'r0001'})

        self.assertTrue(session.batch_errors)
        self.assertEqual(session.state['entries'][0]['value'], old)
        with self.assertRaises(ValueError):
            session.preparation()

    def catalog_recipe_completion(self):
        old, fixed = self.split_completion()
        # The full registered articulation has a different authored shaft end;
        # it is a known complete recipe, rather than a free-form pivot edit.
        fixed['rigs'][0]['bones'][0]['tail'] = [0, 0, .75]
        fixed['rigs'][0]['bones'][1]['head'] = [0, 0, .75]
        canonical = AssetPreparation(requirements=[fixed]).model_dump(mode='json')['requirements'][0]
        self.fixture.models[0]['prepared_assembly'] = {
            'objects': copy.deepcopy(canonical['objects']),
            'rigs': copy.deepcopy(canonical['rigs']),
        }
        return old, fixed, canonical

    def test_missing_articulation_can_reuse_an_exact_registered_complete_recipe(self):
        old, fixed, canonical = self.catalog_recipe_completion()

        result = self.prepare_completion(old, fixed)

        row = result.requirements[0].model_dump(mode='json')
        self.assertEqual(row['objects'], canonical['objects'])
        self.assertEqual(row['rigs'], canonical['rigs'])
        self.assertEqual(row['missing'], '')
        self.assert_resume_reuses(result)

    def test_near_match_to_registered_recipe_does_not_authorize_arbitrary_pivot_edits(self):
        old, fixed, _ = self.catalog_recipe_completion()
        fixed['rigs'][0]['bones'][0]['tail'] = [0, 0, .7]
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)
        self.assert_resume_reuses(result)

    def test_registered_recipe_upgrade_cannot_move_the_existing_rig_root(self):
        old, fixed, _ = self.catalog_recipe_completion()
        fixed['objects'][0]['location'] = [2, 0, 0]
        self.fixture.models[0]['prepared_assembly']['objects'][0]['location'] = [2, 0, 0]
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)

    def test_registered_recipe_upgrade_retains_omitted_valid_motion_contracts(self):
        old, fixed, _ = self.catalog_recipe_completion()
        fixed['required_links'] = []

        result = self.prepare_completion(old, fixed)

        self.assertEqual(result.requirements[0].model_dump(mode='json')['required_links'],
                         old['required_links'])
        self.assertEqual(result.requirements[0].missing, '')

    def test_registered_recipe_upgrade_cannot_break_an_existing_motion_contract(self):
        old, fixed, _ = self.catalog_recipe_completion()
        fixed['required_links'] = []
        fixed['objects'][1]['parent'] = 'new_group'
        fixed['objects'].append({'name': 'new_group', 'kind': 'empty', 'parent': 'drive_root'})
        canonical = AssetPreparation(requirements=[fixed]).model_dump(mode='json')['requirements'][0]
        self.fixture.models[0]['prepared_assembly']['objects'] = canonical['objects']
        self.fixture.draft.max_repair_attempts = 0

        result = self.prepare_completion(old, fixed)

        self.assertEqual(result.requirements[0].model_dump(mode='json'), old)

    def test_registered_recipe_cannot_replace_a_completed_rig_during_count_only_repair(self):
        fixture = self.fixture
        old, fixed, _ = self.catalog_recipe_completion()
        old.update(missing='', count=0)
        session = InventorySession(fixture.pid, fixture.draft, fixture.root, fixture.models,
                                   signature(fixture.draft), None)
        session.capture_full(json.dumps({'requirements': [old], 'constraints': []}))

        session.capture_patch(json.dumps({'fixes': [{'token': 'r0001', 'requirement': fixed}]}),
                              {'r0001'})

        self.assertTrue(session.batch_errors)
        self.assertEqual(session.state['entries'][0]['value'], old)

    def test_malformed_saved_partial_component_still_allows_a_valid_targeted_repair(self):
        fixture = self.fixture
        old = self.partial()
        old['objects'] = [None]
        session = InventorySession(fixture.pid, fixture.draft, fixture.root, fixture.models,
                                   signature(fixture.draft), None)
        session.capture_full(json.dumps({'requirements': [old], 'constraints': []}))

        session.capture_patch(json.dumps({'fixes': [{'token': 'r0001',
                                                     'requirement': fixture.good}]}), {'r0001'})

        self.assertFalse(session.batch_errors)
        self.assertEqual(session.preparation().requirements[0].model_dump(mode='json'), fixture.good)


if __name__ == '__main__':
    unittest.main()
