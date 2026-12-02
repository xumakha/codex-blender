import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from codex_blender import config, jobs, unity_backend
from codex_blender.models import SceneSpec, Shot, Object, Camera, Keyframe, NodeTrack


class UnityBackendTests(unittest.TestCase):
    def test_register_only_rendered_validated_assemblies_and_skip_text(self):
        from codex_blender.unity_assets import register_scene_assets
        from codex_blender.asset_manager import AssetManager
        asset = 'generated/unity-prepared/test/assembly.glb'
        source = self.assets / asset
        source.parent.mkdir(parents=True)
        source.write_bytes(self.model.read_bytes())
        metadata = {'name':'Assembly','bounds':[[0,0,0],[1,1,1]],'rigs':{},'validation':{'errors':[]}}
        source.with_suffix('.unity.json').write_text(json.dumps(metadata))
        source.with_name('assembly.json').write_text('{"objects":[],"rigs":[]}')
        review = self.root/'review'
        review.mkdir()
        Image.new('RGB',(2,2)).save(review/'shot_01_0.50.png')
        packet = {'shots':[{'objects':[{'kind':'text','asset':None},{'kind':'model','asset':asset}]}]}
        self.assertEqual(register_scene_assets(packet,self.assets,self.root,'preview'),[asset])
        original_thumbnail = source.with_suffix('.png').read_bytes()
        Image.new('RGB',(2,2),'red').save(review/'shot_01_0.50.png')
        register_scene_assets(packet,self.assets,self.root,'preview')
        self.assertEqual(len(AssetManager(self.assets).read()['assets']),1)
        self.assertEqual(source.with_suffix('.png').read_bytes(),original_thumbnail)
        metadata['validation']={'errors':['missing material']}
        source.with_suffix('.unity.json').write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError,'validated geometry'):
            register_scene_assets(packet,self.assets,self.root,'preview')

    def test_voice_extension_retimes_native_node_tracks_with_camera(self):
        from codex_blender.audio import extend_scene_to_audio
        result = extend_scene_to_audio(self.scene, 2.2)
        self.assertEqual(result.shots[0].node_tracks[0].keyframes[-1].time, 2.2)
        self.assertEqual(result.shots[0].node_tracks[0].keyframes[-1].rotation, (0, 0, 720))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        data = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}]}).encode()
        data += b' ' * (-len(data) % 4)
        self.model = self.assets / 'assembly.glb'
        self.model.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20 + len(data), len(data), b'JSON') + data)
        self.model.with_suffix('.unity.json').write_text(json.dumps({
            'nodes': ['hinge'], 'rigs': {'rig': ['arm']},
            'bone_axes': {'rig/arm': [[1,0,0], [0,1,0], [0,0,1]]}}))
        self.shot = Shot(title='Test', start=0, end=1.1, setting='Test', actions=[], ground=False,
            objects=[Object(name='assembly', kind='model', asset='assembly.glb', location=(0,0,0))],
            node_tracks=[NodeTrack(object='assembly', node='hinge', keyframes=[
                Keyframe(time=0, rotation=(0,0,0)), Keyframe(time=1.1, rotation=(0,0,720))])])
        self.scene = SceneSpec(renderer='unity', title='Test', duration=1.1, fps=30, shots=[self.shot])

    def tearDown(self):
        self.temporary.cleanup()

    def test_packet_preserves_native_pivots_hierarchy_keys_and_coordinate_contract(self):
        packet = unity_backend.compile_packet(self.scene, self.assets)
        self.assertEqual(packet['frames_total'], 33)
        self.assertEqual(packet['shots'][0]['frame_count'], 33)
        self.assertEqual(packet['shots'][0]['objects'][0]['unity_asset'], 'Assets/FrameStudio/Library/assembly.glb')
        self.assertEqual(packet['shots'][0]['node_tracks'][0]['keyframes'][-1]['rotation'], [0., 0., 720.])
        self.assertIn('Z-up', packet['coordinate_system'])
        self.assertIn('rig/arm', packet['shots'][0]['objects'][0]['assembly_metadata']['bone_axes'])

    def test_rejects_unknown_nodes_duplicate_tracks_and_out_of_shot_times(self):
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks[0].node = 'invented-part'
        with self.assertRaisesRegex(ValueError, 'Unknown movable'):
            unity_backend.compile_packet(invalid, self.assets)
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks.append(invalid.shots[0].node_tracks[0].model_copy(deep=True))
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            unity_backend.compile_packet(invalid, self.assets)
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks[0].keyframes[-1].time = 2
        with self.assertRaisesRegex(ValueError, 'fit their shot'):
            unity_backend.compile_packet(invalid, self.assets)

    def test_unity_render_rejects_unbaked_geometry_instead_of_silently_omitting_it(self):
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].objects = [Object(name='new_geometry', kind='cube')]
        with self.assertRaisesRegex(ValueError, 'Blender must export'):
            unity_backend.compile_packet(invalid, self.assets)

    def test_submit_uses_unity_without_launching_blender_and_retains_backend_for_resume(self):
        output = self.root / 'outputs'
        output.mkdir()
        with patch.object(jobs, 'OUTPUTS', output), patch.object(jobs, 'launch_worker'), \
             patch.object(jobs, 'blender_command', side_effect=AssertionError('Blender used for Unity render')), \
             patch.object(unity_backend, 'project_directory', return_value=self.root):
            result = jobs.submit(self.scene, 'preview', self.assets)
            self.assertEqual(result['renderer'], 'unity')
            saved = json.loads((output / result['id'] / 'scene.json').read_text())
            self.assertEqual(saved['renderer'], 'unity')

    def test_completed_unity_job_does_not_require_a_blend_file(self):
        path = self.root / ('a' * 32)
        path.mkdir()
        (path / 'unity-scene.json').write_text('{"renderer":"unity"}')
        (path / 'unity-scenes.json').write_text('{"scenes":[{"scene_path":"Assets/Scenes/Test.unity"}]}')
        Image.new('RGB', (2, 2)).save(path / 'preview.png')
        jobs.write_json(path / 'status.json', {'id':path.name,'title':'Test','state':'completed',
            'renderer':'unity','mode':'preview','frames_total':1})
        with patch.object(jobs, 'OUTPUTS', self.root):
            self.assertEqual(jobs.status(path.name)['state'], 'completed')
            self.assertIn('unity-scenes.json', jobs.status(path.name)['artifacts'])
        self.assertFalse((path / 'scene.blend').exists())

    def test_speech_float_endpoints_are_snapped_without_retiming_narration(self):
        from codex_blender.unity_planner import UnityLayouts, UnityLayout, Placement, build_scene
        from codex_blender.models import VideoPlan, ShotBrief, ActionBinding
        from codex_blender.studio import Draft
        duration = 10.899999999999999
        plan = VideoPlan(title='Test',duration=duration,fps=30,width=720,height=1280,style='Soft',
            shots=[ShotBrief(title='Test',start=0,end=duration,setting='Test',actions=['Turn'])])
        layouts = UnityLayouts(shots=[UnityLayout(shot_index=0,background='#101010',ambient=.5,lights=[],
            camera=Camera(),placements=[Placement(name='assembly',requirement='assembly',
                keyframes=[Keyframe(time=0,rotation=(0,0,0)),Keyframe(time=10.9,rotation=(0,0,90))])],
            bindings=[ActionBinding(action_index=0,objects=['assembly'],start=0,end=10.9)])])
        scene = build_scene(layouts, plan, {'assembly':{'asset':'assembly.glb'}}, Draft(renderer='unity'))
        self.assertEqual(scene.shots[0].objects[0].keyframes[-1].time, duration)
        self.assertEqual(scene.duration, duration)
        self.assertEqual(layouts.shots[0].placements[0].keyframes[-1].time, 10.9)


if __name__ == '__main__':
    unittest.main()
