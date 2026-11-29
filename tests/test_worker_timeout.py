import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from codex_blender import worker

PNG = b'\x89PNG\r\n\x1a\ncomplete\x00\x00\x00\x00IEND\xaeB`\x82'

class WorkerTimeoutTests(unittest.TestCase):
    def test_timeout_continues_saved_frames_and_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'frames').mkdir()
            data = {'mode': 'video', 'frames_total': 3}
            def attempt(*args):
                index = len(list((root/'frames').glob('*.png'))) + 1
                (root/'frames'/f'frame_{index:04d}.png').write_bytes(PNG)
                if index < 3:
                    raise subprocess.TimeoutExpired(['renderer'], 1)
            with patch.object(worker, 'render_attempt', side_effect=attempt) as run:
                worker.render_with_resume([], root, {}, data, lambda **kw: data.update(kw))
            self.assertEqual(run.call_count, 3)
            self.assertEqual(data['timeout_restarts'], 2)
            self.assertTrue(all(worker.complete_png(p) for p in (root/'frames').glob('*.png')))

    def test_no_progress_stops_and_truncated_frames_do_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'frames').mkdir()
            (root/'frames/frame_0001.png').write_bytes(b'truncated')
            with patch.object(worker, 'render_attempt', side_effect=subprocess.TimeoutExpired([], 1)) as run:
                with self.assertRaisesRegex(RuntimeError, 'twice'):
                    worker.render_with_resume([], root, {}, {'mode':'video','frames_total':1}, lambda **kw: None)
            self.assertEqual(run.call_count, 2)

    def test_real_errors_and_cancellation_are_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {'mode':'video','frames_total':1}
            with patch.object(worker, 'render_attempt', side_effect=subprocess.CalledProcessError(1, [])) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    worker.render_with_resume([], root, {}, data, lambda **kw: None)
                self.assertEqual(run.call_count, 1)
            (root/'.cancelled').touch()
            with patch.object(worker, 'render_attempt') as run:
                with self.assertRaises(RuntimeError):
                    worker.render_with_resume([], root, {}, data, lambda **kw: None)
                run.assert_not_called()

    def test_timeout_reaps_renderer_before_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker.subprocess, 'Popen') as launch, patch.object(worker.time, 'sleep'), patch.object(worker.time, 'monotonic', side_effect=[0, 2]), patch.dict(worker.os.environ, {'CODEX_BLENDER_RENDER_TIMEOUT':'1'}):
                child = launch.return_value.__enter__.return_value
                child.poll.return_value = None
                with self.assertRaises(subprocess.TimeoutExpired):
                    worker.render_attempt([], Path(tmp), {})
                child.kill.assert_called_once()
                child.wait.assert_called_once()
