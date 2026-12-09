"""Count repairs keep valid parts without forcing the planner to restate inert defaults."""
import json
import struct
import tempfile
import unittest
from pathlib import Path

from codex_blender.inventory_planning import _preserve_assembly


def minimal_glb(path):
    document = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}]}).encode()
    document += b' '*(-len(document) % 4)
    length = 12+8+len(document)
    path.write_bytes(struct.pack('<4sII', b'glTF', 2, length)
                     + struct.pack('<I4s', len(document), b'JSON') + document)


def requirement(objects):
    return {'id': 'water_drops', 'label': 'Water drops', 'source': 'A few water drops',
            'role': 'prop', 'count': 3, 'reason': 'Shared drop', 'objects': objects}


class InertFieldRepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        # The saved row omits the empty's color; reading it supplies a hidden default.
        self.old = requirement([
            {'name': 'liquid_visuals', 'kind': 'empty', 'location': [0, 0, 0]},
            {'name': 'drop', 'kind': 'model', 'asset': 'drop.glb', 'parent': 'liquid_visuals',
             'location': [0, 0, .1], 'scale': [.1, .1, .14], 'recolor': '#7FD3FF'}])
        minimal_glb(self.root/'drop.glb')
        self.models = [{'path': 'drop.glb', 'name': 'Drop'}]

    def fixed(self, **changes):
        root = {'name': 'liquid_visuals', 'kind': 'empty', 'location': [0, 0, 0],
                'color': '#FFFFFF', 'roughness': .5, 'metallic': 0}
        drop = {**self.old['objects'][1], **changes}
        return requirement([root, drop])

    def test_strict_schema_color_on_empty_is_not_a_component_change(self):
        _preserve_assembly(self.old, self.fixed(), self.models, self.root)

    def test_omitted_default_equals_explicit_default(self):
        fixed = self.fixed()
        fixed['objects'][0] = {'name': 'liquid_visuals', 'kind': 'empty', 'location': [0, 0, 0]}
        _preserve_assembly(self.old, fixed, self.models, self.root)

    def test_visible_changes_to_real_parts_are_still_rejected(self):
        for changes in ({'recolor': '#FF0000'}, {'location': [1, 0, .1]}, {'asset': 'other.glb'}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'drop'):
                _preserve_assembly(self.old, self.fixed(**changes), self.models, self.root)

    def test_changing_an_empty_into_geometry_is_rejected(self):
        fixed = self.fixed()
        fixed['objects'][0].update(kind='model', asset='drop.glb')
        with self.assertRaisesRegex(ValueError, 'liquid_visuals'):
            _preserve_assembly(self.old, fixed, self.models, self.root)


if __name__ == '__main__':
    unittest.main()
