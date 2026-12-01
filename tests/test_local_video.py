import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
from codex_blender import local_video, studio, config, library
from codex_blender.component_reuse import primitive_key
from codex_blender.webapp import app


def document(**scene):
    return json.dumps({'format': 'local-video-v1', 'scene': {
        'duration': 2, 'objects': [{'name': 'box', 'kind': 'cube', 'location': [0, 0, 1],
                                 'keyframes': [{'time': 2, 'rotation': [0, 0, 90]}]}], **scene}})


def glb(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    chunk = json.dumps({'meshes': [{}]}).encode()
    chunk += b' ' * (-len(chunk) % 4)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(chunk), len(chunk), b'JSON')+chunk)


class LocalVideoTests(unittest.TestCase):
    def setUp(self):
        config.OUTPUTS.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=config.OUTPUTS)))
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        self.enterContext(patch.object(studio, 'DATA', self.root/'data'))
        self.enterContext(patch.object(studio, 'assets_dir', return_value=self.assets))
        self.draft = studio.Draft(generation_workflow='local', voice_mode='none', prompt=document(),
                                  width=720, height=1280, fps=25)

    def test_defaults_fences_and_explicit_output(self):
        scene, _ = local_video.compile_document('```json\n'+document()+'\n```', self.assets, self.draft)
        self.assertEqual((scene.width, scene.height, scene.fps), (720, 1280, 25))
        scene, _ = local_video.compile_document(document(width=1080, height=1920, fps=30), self.assets, self.draft)
        self.assertEqual((scene.width, scene.height, scene.fps), (1080, 1920, 30))

    def test_no_ai_on_compile_render_or_recompile_even_with_full_ai_setting(self):
        self.draft.asset_generation_mode = 'full_ai'
        project = studio.create_project(self.draft)
        with patch('codex_blender.director.call_planner', side_effect=AssertionError('AI called')), \
             patch.object(studio, 'submit', return_value={'id': 'f'*32}) as submit, \
             patch.object(studio, 'status', return_value={'state': 'queued'}):
            studio.plan_scene(project['id'], self.draft, self.assets, auto_render=True)
            result = studio.read_project(project['id'])
            self.assertEqual(result['state'], 'ready', result.get('error'))
            self.assertEqual(result['local_validation']['codex_calls'], 0)
            self.assertEqual(submit.call_args.args[0].fps, 25)
            self.assertFalse(submit.call_args.args[0].speech_enabled)
            submit.assert_called_once()

    def test_invalid_input_fails_without_ai_fallback(self):
        project = studio.create_project(self.draft)
        self.draft.prompt = 'make a new refrigerator'
        with patch('codex_blender.director.call_planner', side_effect=AssertionError('AI called')):
            studio.plan_scene(project['id'], self.draft, self.assets)
        result = studio.read_project(project['id'])
        self.assertEqual(result['state'], 'error')
        self.assertIn('JSON', result['error'])

    def test_explicit_topic_names_local_project_without_changing_video_title(self):
        title = 'Chúc mừng, bạn đã phát minh ra cầu treo!'
        self.draft.prompt = document(title=title, project_name='CẦU TREO')
        project = studio.create_project(self.draft)
        with patch('codex_blender.director.call_planner', side_effect=AssertionError('AI called')):
            studio.plan_scene(project['id'], self.draft, self.assets)
            result = studio.read_project(project['id'])
            self.assertEqual(result['state'], 'ready', result.get('error'))
            self.assertEqual(result['draft']['title'], 'CẦU TREO')
            self.assertEqual(result['draft']['scene']['title'], title)
            self.assertEqual(result['draft']['scene']['project_name'], 'CẦU TREO')
            self.assertEqual(result['local_validation']['codex_calls'], 0)

    def test_generated_program_rejected_before_schema_interpreter(self):
        text = document(objects=[{'name': 'x', 'kind': 'mesh', 'mesh': {'program': 'import os'}}])
        with patch('codex_blender.mesh_program.build_mesh', side_effect=AssertionError('interpreted')):
            with self.assertRaisesRegex(ValueError, 'code/program'):
                local_video.compile_document(text, self.assets, self.draft)

    def test_bad_paths_parents_and_scales_reported(self):
        for objects in (
            [{'name':'x', 'kind':'model', 'asset':'../outside.glb'}],
            [{'name':'x', 'kind':'cube', 'parent':'absent'}],
            [{'name':'x', 'kind':'cube', 'scale':[0, 1, 1]}],
            [{'name':'x', 'kind':'cube', 'keyframes':[{'time':1, 'scale':[-1, 1, 1]}]}],
        ):
            with self.subTest(objects=objects), self.assertRaises(ValueError):
                local_video.compile_document(document(objects=objects), self.assets, self.draft)

    def test_reuse_shared_geometry_preserves_animation_and_color(self):
        obj = {'name':'x', 'kind':'cube', 'color':'#FF5500',
               'keyframes':[{'time':1, 'rotation':[0, 0, 90]}]}
        relative = f'generated/shared-geometry/{primitive_key(obj)}.glb'
        glb(self.assets/relative)
        scene, _ = local_video.compile_document(document(objects=[obj]), self.assets, self.draft)
        self.assertEqual(scene.objects[0].asset, relative)
        self.assertEqual(scene.objects[0].recolor, '#FF5500')
        self.assertEqual(scene.objects[0].keyframes[0].rotation, (0, 0, 90))

    def test_context_discovers_new_assets_and_does_not_call_ai(self):
        client = self.enterContext(TestClient(app, headers={'X-Studio-Request':'1'}))
        with patch('codex_blender.webapp.assets_dir', return_value=self.assets), \
             patch('codex_blender.director.call_planner', side_effect=AssertionError('AI called')):
            before = client.post('/api/local-video/context', json={'query':'fridge'})
            self.assertEqual(before.status_code, 200)
            glb(self.assets/'fridge.glb')
            after = client.post('/api/local-video/context', json={'query':'fridge'}).json()['prompt']
            self.assertNotIn('fridge.glb', before.json()['prompt'])
            self.assertIn('fridge.glb', after)
            schema = json.loads(after.split('SCENE_JSON_SCHEMA:\n')[1].split('\n\nCURRENT_LIBRARY:')[0])
            self.assertNotIn('program', schema['$defs']['MeshGeometry']['properties'])
            demo = client.get('/api/local-video/context').json()
            self.assertEqual(demo['format'], 'local-video-v1')
            local_video.compile_document(json.dumps(demo), self.assets, self.draft)

    def test_voice_selection_does_not_erase_structured_audio(self):
        scene, _ = local_video.compile_document(document(music_style='playful'), self.assets, self.draft)
        (self.assets/'voices').mkdir()
        (self.assets/'voices/recording.wav').write_bytes(b'uploaded audio fixture')
        self.enterContext(patch('codex_blender.audio.audio_duration',return_value=2))
        for mode in ('auto', 'none', 'upload', 'tts'):
            draft = self.draft.model_copy(update={'scene':scene, 'voice_mode':mode,
                                                'voice_file':'voices/recording.wav'})
            rendered = studio.scene_for_render(draft)
            self.assertEqual(rendered.music_style, 'playful')
            self.assertEqual(rendered.speech_enabled, mode == 'auto')
            self.assertEqual(rendered.voice_audio, 'voices/recording.wav' if mode == 'upload' else None)

    def test_captions_automatically_use_bundled_montserrat(self):
        scene, _ = local_video.compile_document(document(captions=True), self.assets, self.draft)
        self.assertEqual(scene.font, 'fonts/Montserrat-Black.ttf')
        self.assertTrue((self.assets / scene.font).is_file())


if __name__ == '__main__':
    unittest.main()
