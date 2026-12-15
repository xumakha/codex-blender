import json
import tempfile
import unittest
from pathlib import Path

from codex_blender.unity_assets import rebaked_replacement

IDENTITY = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
FLIPPED = [[1, 0, 0], [0, 1, 0], [0, 0, -1]]  # left-handed: rejected


class RebakedReplacementTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def bake(self, key, *, aliases=None, axes=None, recipe=None):
        folder = self.root / 'generated/unity-prepared' / key
        folder.mkdir(parents=True)
        (folder / 'assembly.glb').write_bytes(b'glTF')
        (folder / 'assembly.json').write_text(json.dumps(recipe or {'objects': [{'name': 'body'}], 'rigs': []}))
        (folder / 'assembly.unity.json').write_text(json.dumps({
            'nodes': ['body'], 'rigs': {'rig': ['thigh_L']}, 'node_aliases': aliases or {'body': 'body'},
            'bone_axes': {'rig/thigh_L': axes or IDENTITY}}))
        return f'generated/unity-prepared/{key}/assembly.glb'

    def registry(self, old, new, superseded=True):
        entry = {'asset_id': 'old', 'source_file': old}
        if superseded:
            entry['superseded_by'] = 'new'
        return [entry, {'asset_id': 'new', 'source_file': new}]

    def test_identical_rebake_replaces_superseded_asset(self):
        old, new = self.bake('a', axes=FLIPPED), self.bake('b')
        self.assertEqual(rebaked_replacement(old, self.root, self.registry(old, new)), new)

    def test_structural_change_keeps_original(self):
        old, new = self.bake('a'), self.bake('b', aliases={'body': 'body.001'})
        self.assertIsNone(rebaked_replacement(old, self.root, self.registry(old, new)))
        old2, new2 = self.bake('c'), self.bake('d', recipe={'objects': [{'name': 'other'}], 'rigs': []})
        self.assertIsNone(rebaked_replacement(old2, self.root, self.registry(old2, new2)))

    def test_not_superseded_or_invalid_replacement_keeps_original(self):
        old, new = self.bake('a'), self.bake('b')
        self.assertIsNone(rebaked_replacement(old, self.root, self.registry(old, new, superseded=False)))
        old2, bad = self.bake('c'), self.bake('d', axes=FLIPPED)
        self.assertIsNone(rebaked_replacement(old2, self.root, self.registry(old2, bad)))
        self.assertIsNone(rebaked_replacement('generated/missing.glb', self.root, []))


if __name__ == '__main__':
    unittest.main()
