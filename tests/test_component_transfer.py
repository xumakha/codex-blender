"""Cross-inventory articulation repairs preserve geometry and survive staging."""
import copy
import json
import unittest
from types import SimpleNamespace

from codex_blender.asset_preparation import check_design_assets
from codex_blender.inventory_planning import InventorySession
from codex_blender.inventory_planning import InventoryPatch
from codex_blender.models import Object
from tests import test_inventory_planning as fixtures


class ComponentTransferTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.InventoryPlanningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.session = InventorySession(f.pid, f.draft, f.root, f.models, 'transfer-test', None)
        source = f.requirement('load', 'left block')
        source['objects'] = [
            {'name': 'base', 'kind': 'model', 'asset': 'core-cube.glb'},
            {'name': 'load_pivot', 'kind': 'empty'},
            {'name': 'load', 'kind': 'model', 'asset': 'core-cube.glb', 'parent': 'load_pivot'},
        ]
        destination = f.requirement('carrier', 'right block')
        self.session._add([source, destination])
        self.session.state['entries'][0]['issue'] = 'Load must follow carrier.'
        self.transfer = dict(source_token='r0001', destination_token='r0002', object='load_pivot',
                             parent='carrier_part', location=[0, 0, -2])

    def test_moves_descendants_and_keeps_existing_destination(self):
        original = copy.deepcopy(self.session.state['entries'][1]['value']['objects'])
        self.session.capture_patch(json.dumps({'transfers': [self.transfer]}), {'r0001'})
        self.assertFalse(self.session.batch_errors)
        result = self.session.preparation()
        self.assertEqual(result.requirements[1].objects[0].model_dump(exclude_defaults=True),
                         Object.model_validate(original[0]).model_dump(exclude_defaults=True))
        moved = {obj.name: obj for obj in result.requirements[1].objects}
        self.assertEqual(moved['load_pivot'].parent, 'carrier_part')
        self.assertEqual(moved['load_pivot'].location, (0, 0, -2))
        self.assertEqual(moved['load'].parent, 'load_pivot')
        self.assertEqual(len(result.requirements[1].required_links), 2)
        self.assertFalse(result.requirements[0].required_links)

    def test_invalid_second_transfer_rolls_back_entire_batch(self):
        before = copy.deepcopy(self.session.state)
        with self.assertRaises(ValueError):
            self.session.transfer_components([self.transfer, {**self.transfer, 'parent': 'absent'}], {'r0001'})
        self.assertEqual(self.session.state, before)

    def test_cannot_move_valid_sibling_or_detach_rig(self):
        with self.assertRaises(ValueError):
            self.session.transfer_components([self.transfer], {'r0002'})
        self.session.state['entries'][0]['value']['rigs'] = [
            {'name': 'Rig', 'root': 'load_pivot', 'bones': [{'name': 'bone', 'objects': ['load']}]}
        ]
        with self.assertRaisesRegex(ValueError, 'rig'):
            self.session.transfer_components([self.transfer], {'r0001'})

    def test_staging_rejects_detached_transferred_component(self):
        self.session.transfer_components([self.transfer], {'r0001'})
        preparation = self.session.preparation()
        row = preparation.requirements[1]
        objects = [obj.model_copy(deep=True) for obj in row.objects]
        next(obj for obj in objects if obj.name == 'load_pivot').parent = None
        brief = SimpleNamespace(elements=[SimpleNamespace(construction='asset', requirement_id=row.id,
                                                          asset_paths=['core-cube.glb'], label='Carrier')])
        design = SimpleNamespace(objects=objects, rigs=[], ground=False, element_bindings=[])
        brief.end, brief.start = 1, 0
        with self.assertRaisesRegex(ValueError, 'load_pivot'):
            check_design_assets(brief, design, preparation, self.fixture.root)

    def test_repair_accepts_transfer_without_rewriting_retained_rows(self):
        def planner(pid, draft, root, model, task, instructions, stage, validate, **kwargs):
            value = InventoryPatch(transfers=[self.transfer])
            kwargs['on_response'](value.model_dump_json())
            validate(value)
            return value
        self.session.planner = planner
        self.session.repair()
        self.assertFalse(self.session.parts()[1])

    def test_retry_receives_actual_validation_failure(self):
        seen = []
        def planner(pid, draft, root, model, task, instructions, stage, validate, **kwargs):
            seen.append(copy.deepcopy(task))
            if len(seen) == 1:
                raise ValueError('Specific parent does not exist: outside_parent')
            value = InventoryPatch(transfers=[self.transfer])
            kwargs['on_response'](value.model_dump_json())
            validate(value)
            return value
        self.session.planner = planner
        self.session.repair()
        self.assertIn('outside_parent', seen[1]['repair_feedback']['error'])


if __name__ == '__main__':
    unittest.main()
