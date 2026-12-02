import copy
from array import array
import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from codex_blender import audio, studio
from codex_blender.models import SceneSpec, VideoPlan
from codex_blender.sounddesign import prepare_sound, voice_and_music


class VoiceMusicTests(unittest.TestCase):
    def test_real_ducking_keeps_music_audible_and_restores_it_after_last_voice(self):
        # Measure the music frequency separately from speech in the actual mix.
        rate=48000
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,frequency,seconds in [('voice.wav',220,1),('loud-voice.wav',220,1),('music.wav',1000,4)]:
                amplitude = .6 if name == 'loud-voice.wav' else .2
                samples=array('h',(round(amplitude*32767*math.sin(2*math.pi*frequency*i/rate))
                                   for i in range(rate*seconds)))
                with wave.open(str(root/name),'wb') as out:
                    out.setnchannels(1);out.setsampwidth(2);out.setframerate(rate)
                    out.writeframes(samples.tobytes())
            spec=self.scene().model_dump(mode='json')
            spec.update(duration=4,music='music.wav',music_volume=.03,voice_volume=1.3,captions=False)
            spec['shots'][0]['narration']=[{'start':1,'end':2,'text':'Speech','audio':'voice.wav'}]
            ffmpeg=audio.imageio_ffmpeg.get_ffmpeg_exe()
            command=self.capture_command(root,spec)
            # Replace only the picture input: execute the production audio graph.
            graph=command[command.index('-filter_complex')+1]
            inputs=command[command.index('-i')+2:command.index('-filter_complex')]
            for voice in ('voice.wav','loud-voice.wav'):
                with self.subTest(voice=voice):
                    source=[str(root/voice) if value==str(root/'voice.wav') else value for value in inputs]
                    result=subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','anullsrc=r=48000:cl=mono',
                        *source,'-filter_complex',graph,'-map','[a]','-ac','1','-ar',str(rate),
                        '-f','f32le','pipe:1'],capture_output=True,check=True,timeout=30)
                    samples=array('f');samples.frombytes(result.stdout)
                    self.assertGreaterEqual(len(samples),int(3.95*rate),'Music must survive the final voice clip')
                    def music_level(start,end):
                        first,last=round(start*rate),round(end*rate)
                        return 2*abs(sum(samples[i]*math.sin(2*math.pi*1000*i/rate)
                                         for i in range(first,last)))/(last-first)
                    before=music_level(.4,.8)
                    during=music_level(1.4,1.8)
                    after=music_level(3.2,3.6)
                    self.assertGreater(during,before*.49,'Ducking must retain at least half the music amplitude')
                    self.assertLess(during,before*.8,'Speech must still lower the music')
                    self.assertGreater(after,before*.9)

    def test_new_draft_scene_and_plan_share_balanced_defaults_with_ducking(self):
        plan=VideoPlan(title='Default audio',duration=3,style='3D',shots=[{
            'title':'Hold','start':0,'end':3,'setting':'Room','actions':['Hold'],
        }])
        scene=SceneSpec(objects=[{'name':'Box','kind':'cube'}])
        for model in (studio.Draft(),scene,plan):
            with self.subTest(model=type(model).__name__):
                self.assertEqual(model.voice_volume,1.3)
                self.assertEqual(model.music_volume,.03)
                self.assertTrue(model.duck_music)

    def scene(self):
        return SceneSpec(duration=3,shots=[{
            'title':'Speech','start':0,'end':3,'setting':'Room','actions':['Hold'],
            'objects':[{'name':'Box','kind':'cube','keyframes':[{'time':2,'location':[0,0,1]}]}],
            'narration':[{'start':.25,'end':2.5,'text':'Xin chào bạn','audio':'voice.wav'}],
        }], music='old-bed.wav',music_style='ambient',
            music_cues=[{'start':0,'end':1,'style':'playful','audio':'missing-cue.wav','volume':.1}],
            effects=[{'start':0,'end':1,'kind':'footstep','audio':'missing-effect.wav'}],
            captions=True,voice_volume=1.4,music_volume=.12,duck_music=True)

    def capture_command(self,root,spec):
        with patch.object(audio.imageio_ffmpeg,'get_ffmpeg_exe',return_value='ffmpeg'), \
             patch('codex_blender.video_encoding.encode_video_command') as encode:
            audio.encode_video(root,spec,root)
        encode.assert_called_once()
        return encode.call_args.args[0]

    def test_audio_policy_preserves_narration_timing_captions_geometry_and_voice_settings(self):
        source=self.scene()
        before=source.model_dump(mode='json')
        scene=voice_and_music(source.model_copy(deep=True),'chosen.wav',.02)
        self.assertEqual(scene.music,'chosen.wav')
        self.assertEqual(scene.music_volume,.02)
        self.assertEqual(scene.effects,[])
        self.assertEqual(scene.music_cues,[])
        for key in ('shots','captions','voice_volume','duck_music','voice_audio',
                    'speech_enabled','use_timed_voice','audio_mode'):
            self.assertEqual(scene.model_dump(mode='json')[key],before[key],key)
        self.assertEqual(source.model_dump(mode='json'),before)

    def test_preparation_uses_selected_music_without_generating_incidental_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            scene=self.scene()
            with patch('codex_blender.sounddesign.write_sound') as create:
                prepare_sound(scene,root)
            create.assert_not_called()
            self.assertEqual(scene.music,'old-bed.wav')
            self.assertEqual(scene.effects,[])
            self.assertEqual(scene.music_cues,[])
            self.assertEqual(scene.shots[0].narration[0].audio,'voice.wav')
            self.assertEqual(list((root/'audio-generated').iterdir()),[])

    def test_scene_preparation_respects_all_voice_modes_and_explicit_gains(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'upload.wav').write_bytes(b'voice fixture')
            for mode in ('auto','none','upload','tts'):
                with self.subTest(mode=mode),patch.object(studio,'assets_dir',return_value=root), \
                     patch.object(audio,'audio_duration',return_value=3):
                    draft=studio.Draft(scene=self.scene(),voice_mode=mode,voice_file='upload.wav',
                        narration='Manual narration',voice_volume=1.25,music_volume=.04,duck_music=False)
                    scene=studio.scene_for_render(draft)
                self.assertEqual(scene.speech_enabled,mode=='auto')
                self.assertEqual(scene.use_timed_voice,mode=='auto')
                self.assertEqual(scene.voice_audio,'upload.wav' if mode=='upload' else None)
                self.assertEqual(scene.voice_volume,1.25)
                self.assertEqual(scene.music_volume,.04)
                self.assertFalse(scene.duck_music)
                self.assertEqual(scene.shots[0].narration[0].text,'Xin chào bạn')
                self.assertEqual(scene.effects,[])

    def test_encoder_uses_selected_continuous_bed_ignoring_stale_missing_cues_and_sfx(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('voice.wav','selected.wav'):
                (root/name).write_bytes(b'audio fixture')
            spec=self.scene().model_dump(mode='json')
            spec.update(music='selected.wav',captions=False,voice_volume=1.25,music_volume=.02)
            before=copy.deepcopy(spec)
            command=self.capture_command(root,spec)
            self.assertEqual(spec,before)
            self.assertEqual(command.count('-i'),3)
            self.assertEqual(command.count('-stream_loop'),1)
            self.assertIn(str((root/'selected.wav').resolve()),command)
            self.assertFalse(any('missing-' in str(value) or 'old-bed' in str(value) for value in command))
            graph=command[command.index('-filter_complex')+1]
            self.assertIn('atrim=duration=2.25',graph)
            self.assertIn('volume=1.25,adelay=250:all=1',graph)
            self.assertIn('atrim=duration=3.0',graph)
            self.assertIn('volume=0.02,afade',graph)
            self.assertIn('sidechaincompress',graph)
            self.assertEqual(command[command.index('-map')+1],'0:v:0')

    def test_encoder_uses_first_legacy_music_file_as_full_length_bed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'legacy.wav').write_bytes(b'music fixture')
            spec=self.scene().model_dump(mode='json')
            spec.update(music=None,speech_enabled=False,captions=False,music_volume=.03,
                music_cues=[{'start':1,'end':2,'audio':'legacy.wav','volume':.1},
                            {'start':2,'end':3,'audio':'missing-later.wav','volume':.1}])
            command=self.capture_command(root,spec)
            self.assertEqual(command.count('-i'),2)
            graph=command[command.index('-filter_complex')+1]
            self.assertIn('atrim=duration=3.0',graph)
            self.assertIn('volume=0.03,afade',graph)
            self.assertIn('adelay=0:all=1',graph)
            self.assertNotIn('sidechaincompress',graph)

    def test_encoder_uploaded_or_manual_voice_ignores_stale_timeline_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('manual.wav','selected.wav'):
                (root/name).write_bytes(b'audio fixture')
            spec=self.scene().model_dump(mode='json')
            spec.update(music='selected.wav',voice_audio='manual.wav',speech_enabled=False,
                        use_timed_voice=False,captions=False,duck_music=False)
            command=self.capture_command(root,spec)
            self.assertEqual(command.count('-i'),3)
            self.assertIn(str((root/'manual.wav').resolve()),command)
            graph=command[command.index('-filter_complex')+1]
            self.assertNotIn('sidechaincompress',graph)
            self.assertIn('alimiter',graph)

    def test_encoder_missing_audio_settings_uses_balanced_gains_and_ducks_music(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('voice.wav','selected.wav'):
                (root/name).write_bytes(b'audio fixture')
            spec=self.scene().model_dump(mode='json')
            spec.update(music='selected.wav',captions=False)
            for key in ('voice_volume','music_volume','duck_music'):
                spec.pop(key)
            command=self.capture_command(root,spec)
            graph=command[command.index('-filter_complex')+1]
            self.assertIn('volume=1.3,adelay',graph)
            self.assertIn('volume=0.03,afade',graph)
            self.assertIn('sidechaincompress',graph)

    def test_audio_revision_copies_picture_and_preserves_existing_caption_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('voice.wav','selected.wav','original.mp4'):
                (root/name).write_bytes(b'existing fixture')
            captions=root/'captions.ass'
            timing=root/'caption-timing.json'
            captions.write_text('original burned captions',encoding='utf-8')
            timing.write_text('{"estimated": false}',encoding='utf-8')
            spec=self.scene().model_dump(mode='json')
            spec.update(music='selected.wav',subtitles='Existing subtitles')
            output=root/'remixed.mp4'
            with patch.object(audio.imageio_ffmpeg,'get_ffmpeg_exe',return_value='ffmpeg'), \
                 patch.object(audio.subprocess,'run') as run, \
                 patch('codex_blender.video_encoding.encode_video_command') as reencode, \
                 patch('codex_blender.fonts.caption_font') as font:
                audio.encode_video(root,spec,root,source_video=root/'original.mp4',output=output)
            run.assert_called_once()
            reencode.assert_not_called()
            font.assert_not_called()
            command=run.call_args.args[0]
            self.assertEqual(command[command.index('-i')+1],str(root/'original.mp4'))
            self.assertEqual(command[command.index('-c:v')+1],'copy')
            self.assertEqual(command[-1],str(output))
            self.assertNotIn('-vf',command)
            self.assertNotIn('-framerate',command)
            self.assertNotIn('-pix_fmt',command)
            self.assertEqual(captions.read_text(encoding='utf-8'),'original burned captions')
            self.assertEqual(timing.read_text(encoding='utf-8'),'{"estimated": false}')

    def test_muted_revision_excludes_previous_mixed_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            spec=self.scene().model_dump(mode='json')
            spec.update(music=None,music_cues=[],speech_enabled=False,use_timed_voice=False,captions=False)
            with patch.object(audio.imageio_ffmpeg,'get_ffmpeg_exe',return_value='ffmpeg'), \
                 patch.object(audio.subprocess,'run') as run:
                audio.encode_video(root,spec,root,source_video=root/'original.mp4',output=root/'muted.mp4')
            command=run.call_args.args[0]
            self.assertEqual(command.count('-map'),1)
            self.assertEqual(command[command.index('-map')+1],'0:v:0')
            self.assertIn('-an',command)

    def test_audio_revision_refuses_to_overwrite_source_while_reading_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaisesRegex(ValueError,'file mới'):
                audio.encode_video(root,{},root,source_video=root/'video.mp4')


if __name__=='__main__':
    unittest.main()
