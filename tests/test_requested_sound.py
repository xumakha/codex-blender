import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from array import array

from codex_blender import audio
from codex_blender.requested_sound import manifest_path, prompt_hash, requested_effects


class RequestedSoundTests(unittest.TestCase):
    def spec(self):
        return dict(prompt='Tiếng bước chân và gió nhẹ.', duration=2, fps=30,
                    width=64, height=64, captions=False, music=None,
                    speech_enabled=False, shots=[dict(start=0, end=2, narration=[])])

    def manifest(self, root, spec, **overrides):
        path = manifest_path(root, spec['prompt'])
        path.parent.mkdir(exist_ok=True)
        data = dict(prompt_hash=prompt_hash(spec['prompt']), source='Tiếng bước chân và gió nhẹ.',
                    effects=[dict(shot=0, start=.25, end=.75, kind='chime', volume=.3)])
        data.update(overrides)
        path.write_text(json.dumps(data), encoding='utf-8')

    def test_exact_prompt_request_maps_to_measured_shot_time_and_reuses_wave(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = self.spec()
            self.manifest(root, spec)
            spec['shots'][0].update(start=4, end=10)
            spec['duration'] = 10
            before = copy.deepcopy(spec)
            cues = requested_effects(spec, root)
            self.assertEqual((cues[0].start, cues[0].end), (5.5, 8.5))
            path = root / cues[0].audio
            self.assertAlmostEqual(audio.audio_duration(path), 3, places=3)
            modified = path.stat().st_mtime_ns
            self.assertEqual(requested_effects(spec, root), cues)
            self.assertEqual(path.stat().st_mtime_ns, modified)
            self.assertEqual(spec, before)
            spec['prompt'] += ' Khác.'
            self.assertEqual(requested_effects(spec, root), [])

    def test_no_request_and_explicit_music_only_do_not_generate_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = self.spec()
            spec['effects'] = [dict(kind='footstep', audio='old-missing.wav')]
            self.assertEqual(requested_effects(spec, root), [])
            self.manifest(root, spec)
            spec['audio_mode'] = 'music_only'
            self.assertEqual(requested_effects(spec, root), [])
            self.assertFalse((root / 'audio-generated').exists())

    def test_invalid_request_is_reported_instead_of_silently_dropping_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = self.spec()
            for override in [dict(prompt_hash='0' * 64),
                             dict(effects=[dict(shot=5, start=.2, end=.4, kind='footstep')]),
                             dict(effects=[dict(shot=0, start=.8, end=.4, kind='footstep')])]:
                with self.subTest(override=override):
                    self.manifest(root, spec, **override)
                    with self.assertRaises(ValueError):
                        requested_effects(spec, root)

    def test_real_encoder_adds_requested_sound_at_its_interval_and_keeps_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = self.spec()
            self.manifest(root, spec)
            ffmpeg = audio.imageio_ffmpeg.get_ffmpeg_exe()
            source = root / 'silent.mp4'
            subprocess.run([ffmpeg, '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'color=s=64x64:r=30:d=2', '-an', '-c:v', 'libx264', str(source)],
                           check=True, capture_output=True)
            audio.encode_video(root, spec, root, source_video=source, output=root / 'with-sound.mp4')
            pcm = subprocess.run([ffmpeg, '-v', 'error', '-i', str(root / 'with-sound.mp4'),
                                  '-vn', '-ac', '1', '-ar', '24000', '-f', 's16le', '-'],
                                 check=True, capture_output=True).stdout
            samples = array('h', pcm)
            def energy(start, end):
                values = samples[round(start * 24000):round(end * 24000)]
                return sum(x * x for x in values) / len(values)
            self.assertLess(energy(.05, .4), 10)
            self.assertGreater(energy(.55, .9), 10000)
            self.assertLess(energy(1.7, 1.9), 10)
            self.assertAlmostEqual(len(samples) / 24000, 2, delta=.05)


if __name__ == '__main__':
    unittest.main()
