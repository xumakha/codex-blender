"""Optional Eevee backend: same packet semantics as the Unity timeline; server stays bpy-free."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from codex_blender.timeline_sampling import value_at

ROOT = Path(__file__).resolve().parents[1]


class TimelineSamplingTests(unittest.TestCase):
    def test_matches_unity_value_semantics(self):
        data = {'location': [0, 0, 0], 'visible': True, 'keyframes': [
            {'time': 1, 'location': [2, 0, 0], 'visible': None},
            {'time': 3, 'location': [2, 4, 0], 'visible': False}]}
        # Base value is the implicit key at t=0 (Unity interpolates from it).
        self.assertEqual(value_at(data, 'location', .5), [1, 0, 0])
        self.assertEqual(value_at(data, 'location', 2), [2, 2, 0])
        self.assertEqual(value_at(data, 'location', 9), [2, 4, 0])
        # Visibility steps at its key; keys without the property are skipped.
        self.assertTrue(value_at(data, 'visible', 2.99))
        self.assertFalse(value_at(data, 'visible', 3))
        self.assertIsNone(value_at({'keyframes': [{'time': 2, 'opacity': .5}]}, 'opacity', 1))
        self.assertEqual(value_at({'opacity': 1, 'keyframes': [{'time': 2, 'opacity': 0}]}, 'opacity', 1), .5)

    def test_backend_module_does_not_import_blender(self):
        code = 'import sys, codex_blender.eevee_backend; print("bpy" in sys.modules)'
        out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), 'False')


@unittest.skipUnless(os.environ.get('FRAME_STUDIO_EEVEE_TEST'), 'set FRAME_STUDIO_EEVEE_TEST=1 to render with Blender')
class EeveeRenderIntegrationTests(unittest.TestCase):
    def test_preview_packet_renders_review_frames(self):
        from codex_blender.eevee_backend import render_packet
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shot = {'title': 't', 'duration': 1, 'start_frame': 0, 'frame_count': 30, 'background': '#F3EBDD',
                    'ambient': .6, 'lights': [{'location': [2, -3, 4], 'energy': 800, 'color': '#FFFFFF', 'size': 2}],
                    'camera': {'location': [0, -6, 1], 'target': [0, 0, 1], 'lens': 35, 'keyframes': []},
                    'objects': [{'name': 'label', 'kind': 'text', 'text': 'Hi', 'color': '#203040',
                                 'location': [0, 0, 1], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'keyframes': []}],
                    'node_tracks': []}
            packet = folder/'packet.json'
            packet.write_text(json.dumps({'width': 72, 'height': 128, 'fps': 30, 'shots': [shot]}))
            report = render_packet(packet, folder/'out', folder, mode='preview', samples=1)
            self.assertEqual(report['shots'][0]['frames'], 5)
            self.assertTrue((folder/'out/review/shot_01_0.50.png').is_file())


if __name__ == '__main__':
    unittest.main()
