import os
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from codex_blender import video_encoding as encoding


class GPUEncodingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'CODEX_BLENDER_VIDEO_ENCODER': 'AUTO'}))
        encoding.nvenc_support.cache_clear()
        self.addCleanup(encoding.nvenc_support.cache_clear)
        self.command = ['ffmpeg', '-y', '-framerate', '30', '-i', 'frame_%04d.png',
                        '-i', 'voice.wav', '-filter_complex', '[1:a]volume=1[a]', '-map', '0:v',
                        '-map', '[a]', '-vf', 'ass=captions.ass', '-pix_fmt', 'yuv420p',
                        '-t', '87.26', 'video.mp4']

    def test_probe_encodes_a_real_frame_and_is_cached_for_the_same_binary(self):
        with patch.object(encoding.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stderr='')) as run:
            self.assertEqual(encoding.nvenc_support('ffmpeg'), (True, ''))
            self.assertEqual(encoding.nvenc_support('ffmpeg'), (True, ''))
        run.assert_called_once()
        self.assertIn('h264_nvenc', run.call_args.args[0])
        self.assertIn('color=c=black:s=64x64:r=1', run.call_args.args[0])

    def test_gpu_encoder_preserves_audio_captions_duration_and_frame_rate(self):
        with patch.object(encoding, 'nvenc_support', return_value=(True, '')), \
             patch.object(encoding.subprocess, 'run', return_value=SimpleNamespace(stderr='')) as run:
            encoding.encode_video_command(self.command, cwd='output')
        command = run.call_args.args[0]
        self.assertEqual(command, [*self.command[:-1], *encoding.NVENC_OPTIONS, self.command[-1]])
        self.assertEqual(self.command[-1], 'video.mp4')

    def test_unavailable_nvenc_uses_cpu_without_changing_filters(self):
        with patch.object(encoding, 'nvenc_support', return_value=(False, 'driver unsupported')), \
             patch.object(encoding.subprocess, 'run') as run:
            encoding.encode_video_command(self.command, cwd='output')
        self.assertEqual(run.call_args.args[0], [*self.command[:-1], *encoding.CPU_OPTIONS, self.command[-1]])

    def test_explicit_cpu_skips_gpu_probe(self):
        os.environ['CODEX_BLENDER_VIDEO_ENCODER'] = 'CPU'
        with patch.object(encoding, 'nvenc_support') as probe, patch.object(encoding.subprocess, 'run'):
            encoding.encode_video_command(self.command, cwd='output')
        probe.assert_not_called()

    def test_probe_timeout_is_an_unavailable_encoder(self):
        with patch.object(encoding.subprocess, 'run', side_effect=subprocess.TimeoutExpired('ffmpeg', 15)):
            capable, reason = encoding.nvenc_support('ffmpeg')
        self.assertFalse(capable)
        self.assertIn('15', reason)

    def test_runtime_gpu_failure_retries_only_encoder_and_keeps_output_overwrite(self):
        failure = subprocess.CalledProcessError(1, 'ffmpeg', stderr='NVENC: device unavailable')
        with patch.object(encoding, 'nvenc_support', return_value=(True, '')), \
             patch.object(encoding.subprocess, 'run', side_effect=[failure, None]) as run:
            encoding.encode_video_command(self.command, cwd='output')
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0], [*self.command[:-1], *encoding.CPU_OPTIONS, self.command[-1]])
        self.assertIn('-y', run.call_args.args[0])

    def test_unrelated_filter_failure_does_not_retry_on_cpu(self):
        failure = subprocess.CalledProcessError(1, 'ffmpeg',
            stderr='configuration: --enable-nvenc --enable-cuda\nError opening captions.ass')
        with patch.object(encoding, 'nvenc_support', return_value=(True, '')), \
             patch.object(encoding.subprocess, 'run', side_effect=failure) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                encoding.encode_video_command(self.command, cwd='output')
        run.assert_called_once()

    def test_forced_nvenc_runtime_error_does_not_silently_switch_to_cpu(self):
        os.environ['CODEX_BLENDER_VIDEO_ENCODER'] = 'NVENC'
        failure = subprocess.CalledProcessError(1, 'ffmpeg', stderr='NVENC: device unavailable')
        with patch.object(encoding, 'nvenc_support', return_value=(True, '')), \
             patch.object(encoding.subprocess, 'run', side_effect=failure) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                encoding.encode_video_command(self.command, cwd='output')
        run.assert_called_once()

    def test_forced_nvenc_reports_unavailable_hardware_without_cpu_fallback(self):
        os.environ['CODEX_BLENDER_VIDEO_ENCODER'] = 'NVENC'
        with patch.object(encoding, 'nvenc_support', return_value=(False, 'missing driver')), \
             patch.object(encoding.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'missing driver'):
                encoding.encode_video_command(self.command, cwd='output')
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
