import json
import struct
import tempfile
import unittest
from pathlib import Path

from codex_blender.inventory_geometry import _nodes, _selected


def _write_glb(path, nodes):
    data = json.dumps({'asset': {'version': '2.0'}, 'nodes': nodes}).encode()
    data += b' ' * (-len(data) % 4)
    path.write_bytes(b'glTF' + struct.pack('<II', 2, 20 + len(data))
                     + struct.pack('<I4s', len(data), b'JSON') + data)


class AssetNodeSelectionTest(unittest.TestCase):
    def test_selector_naming_a_group_selects_its_meshes(self):
        # Same layout as a composed assembly: authored groups are empties whose
        # mesh children carry generic names such as 'Cylinder.048'.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _write_glb(root / 'grid.glb', [
                {'name': 'Cylinder.048', 'mesh': 0},
                {'name': 'street_lights', 'children': [0]},
                {'name': 'Cube.001', 'mesh': 1},
                {'name': 'power_poles', 'children': [2]},
                {'name': 'grid', 'children': [1, 3]},
            ])
            names = _nodes('grid.glb', root)
            self.assertEqual(_selected({'asset_nodes': ['street_lights']}, names), {0})
            self.assertEqual(_selected({'asset_nodes': ['Cube.001']}, names), {2})
            self.assertEqual(_selected({'asset_nodes': ['missing']}, names), set())
            self.assertEqual(_selected({'asset_nodes': []}, names), {0, 2})


if __name__ == '__main__':
    unittest.main()
