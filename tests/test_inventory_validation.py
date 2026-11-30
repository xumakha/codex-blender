import json
from pathlib import Path
import struct
import tempfile
import unittest

from codex_blender.asset_preparation import (
    AssetPreparation, PreparedRequirement, model_inventory,
    validate_preparation, validate_requirement,
)
from codex_blender.library import catalog


def write_glb(path):
    document = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}]}).encode()
    document += b' ' * ((-len(document)) % 4)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20 + len(document), len(document), b'JSON') + document)


class InventoryValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        write_glb(self.root / 'gear.glb')
        write_glb(self.root / 'housing.glb')
        self.models = model_inventory(catalog(self.root), self.root)
        self.prompt = 'Gear and housing'
        self.gear = PreparedRequirement(
            id='gear', label='Gear', source='Gear', role='prop', reason='Existing rotating gear',
            objects=[{'name': 'gear', 'kind': 'model', 'asset': 'gear.glb'}],
        )
        self.housing = PreparedRequirement(
            id='housing', label='Housing', source='housing', role='prop', reason='Existing housing',
            objects=[{'name': 'housing', 'kind': 'model', 'asset': 'housing.glb'}],
        )

    def test_invalid_entry_does_not_invalidate_or_change_valid_sibling(self):
        preparation = AssetPreparation(requirements=[self.gear, self.housing], constraints=['Keep camera fixed'])
        before = preparation.model_dump(mode='json')
        (self.root / 'housing.glb').write_bytes(b'broken')

        valid, invalid = [], []
        for requirement in preparation.requirements:
            try:
                validate_requirement(requirement, self.models, self.prompt, self.root)
            except ValueError as exc:
                invalid.append((requirement.id, str(exc)))
            else:
                valid.append(requirement.id)

        self.assertEqual(valid, ['gear'])
        self.assertEqual(invalid, [('housing', 'Asset GLB không hợp lệ hoặc đã bị xóa: housing.glb')])
        self.assertEqual(preparation.model_dump(mode='json'), before)
        with self.assertRaisesRegex(ValueError, 'housing.glb'):
            validate_preparation(preparation, self.models, self.prompt, self.root)

    def test_fresh_catalog_accepts_new_asset_and_retains_existing_requirement(self):
        write_glb(self.root / 'new-shaft.glb')
        shaft = PreparedRequirement(
            id='shaft', label='Shaft', source='shaft', role='prop', reason='New library shaft',
            objects=[{'name': 'shaft', 'kind': 'model', 'asset': 'new-shaft.glb'}],
        )
        prompt = self.prompt + ' and shaft'
        with self.assertRaisesRegex(ValueError, 'new-shaft.glb'):
            validate_requirement(shaft, self.models, prompt, self.root)

        fresh_models = model_inventory(catalog(self.root), self.root)
        self.assertIn('new-shaft.glb', {model['path'] for model in fresh_models})
        validate_requirement(shaft, fresh_models, prompt, self.root)
        validate_requirement(self.gear, fresh_models, prompt, self.root)

    def test_existing_rig_hierarchy_pivots_and_instance_properties_are_unchanged(self):
        requirement = PreparedRequirement(
            id='drive', label='Drive', source='Gear', role='prop', reason='Existing articulated gear',
            objects=[
                {'name': 'pivot', 'kind': 'empty', 'location': [0.25, 0, 0]},
                {'name': 'gear', 'kind': 'model', 'asset': 'gear.glb', 'parent': 'pivot',
                 'location': [0, 0, 0.5], 'rotation': [0, 90, 0], 'scale': [1, 2, 1],
                 'asset_nodes': ['GearMesh'], 'asset_pivot': [0.125, 0, 0.25], 'recolor': '#FFAA00'},
            ],
            rigs=[{'name': 'DriveRig', 'root': 'pivot', 'bones': [
                {'name': 'Axle', 'head': [0, 0, 0], 'tail': [0, 0, 1], 'objects': ['gear']},
            ]}],
        )
        before = requirement.model_dump(mode='json')
        rig, pivot, gear = requirement.rigs[0], requirement.objects[0], requirement.objects[1]

        validate_requirement(requirement, self.models, self.prompt, self.root)
        validate_preparation(AssetPreparation(requirements=[requirement]), self.models, self.prompt, self.root)

        self.assertEqual(requirement.model_dump(mode='json'), before)
        self.assertIs(requirement.rigs[0], rig)
        self.assertIs(requirement.objects[0], pivot)
        self.assertIs(requirement.objects[1], gear)

    def test_full_inventory_still_rejects_duplicate_ids(self):
        duplicate = self.housing.model_copy(update={'id': self.gear.id})
        validate_requirement(self.gear, self.models, self.prompt, self.root)
        validate_requirement(duplicate, self.models, self.prompt, self.root)
        with self.assertRaisesRegex(ValueError, 'Mã vật thể/bối cảnh phải riêng biệt'):
            validate_preparation(AssetPreparation(requirements=[self.gear, duplicate]), self.models, self.prompt, self.root)


if __name__ == '__main__':
    unittest.main()
