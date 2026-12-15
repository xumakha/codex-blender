import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from codex_blender import gemini, gemini_textures, runtime_skills, unity_assets
from codex_blender.studio import Draft
from codex_blender.unity_backend import action_review_times


class ExpertPipelineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_opposite_quaternion_signs_give_the_same_positive_probe(self):
        a = math.radians(5)
        q = [math.cos(a), -math.sin(a), 0, 0]
        self.assertEqual(unity_assets.probe_axis(q), [-1, 0, 0])
        self.assertEqual(unity_assets.probe_axis([-v for v in q]), [-1, 0, 0])
        for invalid in ([1, 0, 0, 0], [0, 1, 0, 0], [math.nan, 0, 0, 0], [2*v for v in q]):
            with self.assertRaises(ValueError):
                unity_assets.probe_axis(invalid)

    def test_calibration_rejects_reflections_and_repeated_axes(self):
        x, y, z = [1, 0, 0], [0, -1, 0], [0, 0, -1]
        unity_assets.validate_joint_axes({'thigh': [x, y, z]})
        for basis in ([[-1, 0, 0], y, z], [x, x, z], [x, y], [x, y, [0, 0, -2]]):
            with self.assertRaisesRegex(ValueError, 'thigh'):
                unity_assets.validate_joint_axes({'thigh': basis})

    def test_sparse_node_keys_find_peak_and_hold_without_sampling_linear_keys(self):
        keys = [{'time': t, 'rotation': [v, 0, 0]} for t, v in
                [(0, 0), (.3, 5), (.6, 10), (.7, 10), (1.1, 0), (1.4, 15)]]
        keys.append({'time': .55, 'location': [1, 2, 3]})
        shot = {'node_tracks': [{'keyframes': keys[::-1]}]}
        self.assertEqual(action_review_times(shot, 4), [.6, 1.1])
        self.assertEqual(action_review_times(shot, 4, limit=0), [])

    def test_brief_touch_near_fixed_sample_beats_approximate_windows(self):
        shot = {'reaches': [{'contact': 1.08, 'release': 1.08}, {'contact': 2, 'release': 2.5}],
                'bindings': [{'start': .5, 'end': 3.5}]}
        self.assertEqual(action_review_times(shot, 4, limit=2), [1.08, 2.5])

    def document(self):
        return {'asset': {'version': '2.0'}, 'meshes': [{'name': 'cap', 'primitives': [
            {'attributes': {'POSITION': 0, 'NORMAL': 1}, 'material': 0}]}],
            'accessors': [{'count': 3, 'type': kind} for kind in ('VEC3', 'VEC3', 'VEC2')],
            'materials': [{'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}}]}

    def test_only_referenced_uv_sets_are_required_and_must_match_vertices(self):
        doc = self.document()
        material = doc['materials'][0]
        attrs = doc['meshes'][0]['primitives'][0]['attributes']
        texture = material.pop('pbrMetallicRoughness')['baseColorTexture']
        unity_assets.validate_export_attributes(doc)
        material['normalTexture'] = {**texture, 'extensions': {'KHR_texture_transform': {'texCoord': 1}}}
        with self.assertRaisesRegex(ValueError, 'TEXCOORD_1'):
            unity_assets.validate_export_attributes(doc)
        attrs['TEXCOORD_1'] = 2
        unity_assets.validate_export_attributes(doc)
        doc['accessors'][2]['count'] = 2
        with self.assertRaisesRegex(ValueError, 'invalid TEXCOORD_1'):
            unity_assets.validate_export_attributes(doc)
        del attrs['NORMAL']
        with self.assertRaisesRegex(ValueError, 'missing NORMAL'):
            unity_assets.validate_export_attributes(doc)

    def write_bad_export(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self.document()).encode()
        data += b' ' * (-len(data) % 4)
        path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(data), len(data), b'JSON') + data)
        path.with_suffix('.unity.json').write_text('{"validation":{"errors":[]}}')
        path.with_name('assembly.json').write_text('{"objects":[]}')

    def test_invalid_export_stops_before_thumbnail_or_registration(self):
        asset = 'generated/unity-prepared/example/assembly.glb'
        self.write_bad_export(self.root/asset)
        preview = self.root/'preview.png'
        Image.new('RGB', (2, 2)).save(preview)
        with self.assertRaisesRegex(ValueError, 'TEXCOORD_0'):
            unity_assets.register_reviewed(self.root, asset, preview)
        self.assertFalse((self.root/asset).with_suffix('.png').exists())
        self.assertFalse((self.root/'asset_registry.json').exists())

    def test_bad_texture_variant_falls_back_before_catalog_update(self):
        catalog = {'cap': {'asset': 'original.glb', 'name': 'Cap'}}
        (self.root/'original.glb').write_bytes(b'original')
        def worker(request, folder):
            if request['action'] == 'apply':
                self.write_bad_export(folder/'assembly.glb')
        with patch.object(gemini, 'settings', return_value={'enabled': True}), \
             patch.object(gemini, 'key', return_value='test'), patch.object(gemini, 'texture'), \
             patch.object(unity_assets, '_run_bakes'), patch.object(gemini_textures, '_worker', worker):
            (self.root/'assembly.json').write_text('{"objects":[]}')
            result = gemini_textures.enhance(catalog, self.root, self.root/'work', enabled=True)
        self.assertEqual(result, catalog)
        report = json.loads((self.root/'work/gemini-textures.json').read_bytes())
        self.assertEqual(report['assets'][0]['state'], 'fallback')

    def test_unity_planner_receives_direction_within_existing_budget(self):
        skills = runtime_skills
        planner = Mock(return_value=skills.RuntimeSkillPlan(selections=[
            skills.SkillUse(skill='spatial-reasoning', phases=['layout'], reason='Support'),
            skills.SkillUse(skill='animation-principles', phases=['motion'], reason='Lift')]))
        draft = Draft(renderer='unity', prompt='Lift the lid and hold it.')
        def context(stage, schema):
            return skills.context_for('p', draft, self.root, {}, stage, schema, planner, self.root)
        layout = context('unity-layout', 'UnityLayout')
        motion = context('shot-01', 'ShotDesign')
        for rule in ('framing.side', 'lights[0]', 'elbow breakdown', 'reaches.contact',
                     'clip-blending.md', 'shot-presets.md', 'spatial-reasoning/SKILL.md'):
            self.assertIn(rule, layout)
        self.assertIn('off the straight path', motion)
        self.assertLessEqual(max(len(layout), len(motion)), skills.MAX_CONTEXT)
