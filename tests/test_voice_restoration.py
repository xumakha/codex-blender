import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,patch
from codex_blender import studio,audio
from codex_blender.models import SceneSpec


class VoiceRestorationTests(unittest.TestCase):
    def scene(self):
        return SceneSpec(duration=2,shots=[{'title':'Test','start':0,'end':2,'setting':'Room','actions':['Hold'],
            'narration':[{'start':0,'end':2,'text':'Xin chào'}],'objects':[{'name':'Box','kind':'cube'}]}],
            effects=[{'start':0,'end':1,'kind':'chime'}])

    def test_prompt_voice_and_effects_are_preserved(self):
        scene=studio.scene_for_render(studio.Draft(scene=self.scene(),voice_mode='auto'))
        self.assertEqual(scene.audio_mode,'full');self.assertTrue(scene.speech_enabled)
        self.assertEqual(scene.shots[0].narration[0].text,'Xin chào')
        self.assertEqual(len(scene.effects),1)

    def test_none_and_upload_do_not_synthesize_timeline_voice(self):
        for mode in ('none','upload'):
            scene=studio.scene_for_render(studio.Draft(scene=self.scene(),voice_mode=mode,voice_file='voice.wav'))
            self.assertFalse(scene.speech_enabled)
            self.assertEqual(scene.voice_audio,'voice.wav' if mode=='upload' else None)
            self.assertEqual(len(scene.effects),1)

    def test_tts_with_shots_uses_selected_global_narration(self):
        with tempfile.TemporaryDirectory() as tmp:
            draft=studio.Draft(scene=self.scene(),voice_mode='tts',narration='Lời đọc đã chọn')
            scene=studio.scene_for_render(draft)
            with patch.object(audio,'synthesize',new_callable=AsyncMock) as tts,patch.object(audio,'synthesize_cues',new_callable=AsyncMock) as cues,\
                 patch('codex_blender.sounddesign.prepare_sound'),patch.object(studio,'checkpoint'),patch.object(studio,'progress'),\
                 patch.object(studio,'submit',return_value={'id':'job'}),patch.object(studio,'read_project',return_value={'jobs':[]}),patch.object(studio,'save_project'):
                studio.prepare_and_render('pid',draft,scene,Path(tmp),'video')
            tts.assert_awaited_once();cues.assert_not_called()
            self.assertEqual(tts.call_args.args[0],'Lời đọc đã chọn')
            self.assertIsNotNone(scene.voice_audio)

    def test_voice_controls_visible_in_html(self):
        html=(Path(studio.__file__).parent/'web/index.html').read_text(encoding='utf-8')
        self.assertIn('id="muted-voice-controls">',html)
