from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import psutil

from codex_blender import unity_editor, unity_backend


class UnityEditorConnectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.expected = root/'ExpectedUnity'
        self.other = root/'OtherUnity'
        for project in (self.expected, self.other):
            (project/'ProjectSettings').mkdir(parents=True)
            (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.0.85f2')

    def process(self, name='Unity.exe', args=None, cwd=None):
        return Mock(info={'name': name}, pid=42,
                    cmdline=Mock(return_value=args or ['Unity.exe']),
                    cwd=Mock(return_value=str(cwd or self.other)))

    def test_explicit_project_argument_wins_over_working_directory(self):
        process = self.process(args=['Unity.exe', '-projectPath', str(self.expected)])
        with patch.object(psutil, 'process_iter', return_value=[process]):
            unity_editor.check_project(self.expected)
        process.cwd.assert_not_called()

    def test_equals_argument_and_multiple_editors_can_include_target(self):
        processes = [self.process(), self.process(args=['Unity.exe', f'-projectPath={self.expected}'])]
        with patch.object(psutil, 'process_iter', return_value=processes):
            unity_editor.check_project(self.expected)

    def test_wrong_project_fails_before_install_sync_or_render_queue(self):
        with patch.object(psutil, 'process_iter', return_value=[self.process()]), \
                patch.object(unity_backend, 'project_directory', return_value=self.expected), \
                patch.object(unity_backend, 'install') as install, \
                patch('codex_blender.unity_sync.sync_once') as sync:
            with self.assertRaisesRegex(RuntimeError, 'project mismatch:.*ExpectedUnity.*OtherUnity'):
                unity_backend._render_once(None, None, None, 'preview', None)
        install.assert_not_called()
        sync.assert_not_called()

    def test_unity_hub_is_not_a_running_editor(self):
        with patch.object(psutil, 'process_iter', return_value=[self.process(name='Unity Hub.exe')]):
            with self.assertRaisesRegex(RuntimeError, 'not open.*ExpectedUnity'):
                unity_editor.check_project(self.expected)

    def test_inaccessible_or_exited_process_is_not_a_false_mismatch(self):
        for error in (psutil.AccessDenied(42), psutil.NoSuchProcess(42)):
            process = self.process()
            process.cmdline.side_effect = error
            with self.subTest(error=type(error).__name__), \
                    patch.object(psutil, 'process_iter', return_value=[process]):
                unity_editor.check_project(self.expected)

    def test_timeout_names_actual_configured_project_and_keeps_frame_evidence(self):
        message = unity_editor.unresponsive_message(self.expected)
        self.assertIn(str(self.expected), message)
        self.assertNotIn('FrameStudioUnity', message)
        self.assertIn('importing/compiling', message)
        self.assertIn('Saved frames are retained', message)


if __name__ == '__main__':
    unittest.main()
