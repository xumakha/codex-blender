import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import config, launcher
from unittest.mock import MagicMock


class CodexRuntimeTests(unittest.TestCase):
    def test_planner_disables_unrelated_plugins_per_invocation(self):
        from codex_blender.studio import planner_mcp_overrides
        args=planner_mcp_overrides()
        self.assertIn('features.apps=false',args)
        self.assertIn('features.plugins=false',args)
        self.assertIn('features.unbounded_connection_retries=false',args)

    def test_cli_environment_supplies_home_without_changing_parent(self):
        with patch.dict(os.environ,{'USERPROFILE':'C:/Users/Test'},clear=True), patch.object(config.Path,'home',return_value=Path('C:/Users/Test')):
            env=config.codex_environment()
            self.assertEqual(env['HOME'],'C:\\Users\\Test' if os.name=='nt' else 'C:/Users/Test')
            self.assertEqual(Path(env['CODEX_HOME']),Path('C:/Users/Test/.codex'))
            self.assertNotIn('HOME',os.environ)

    def test_cli_environment_preserves_explicit_paths(self):
        with patch.dict(os.environ,{'HOME':'C:/custom','CODEX_HOME':'C:/custom-codex'}):
            env=config.codex_environment()
            self.assertEqual(env['HOME'],'C:/custom')
            self.assertEqual(env['CODEX_HOME'],'C:/custom-codex')

    def test_launcher_does_not_reuse_old_server(self):
        with patch.object(launcher,'source_revision',return_value='new'):
            with patch.object(launcher,'server_info',return_value={'application':'frame-studio'}):
                self.assertFalse(launcher.ready())
            with patch.object(launcher,'server_info',return_value={'application':'frame-studio','server_revision':'old'}):
                self.assertFalse(launcher.ready())
            with patch.object(launcher,'server_info',return_value={'application':'frame-studio','server_revision':'new'}):
                self.assertTrue(launcher.ready())

    def test_stale_server_restart_checks_process_ownership_and_busy_work(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(launcher,'DATA',Path(directory)):
            root=Path(directory)
            (root/'server.pid').write_text('1234')
            process=MagicMock()
            process.cwd.return_value=str(config.ROOT)
            process.cmdline.return_value=['python','-m','unrelated.service']
            process.children.return_value=[]
            with patch.object(launcher.psutil,'Process',return_value=process), patch.object(launcher.psutil,'net_connections',return_value=[]):
                with self.assertRaisesRegex(RuntimeError,'xác minh'):launcher.stop_stale_server()
                process.terminate.assert_not_called()
                process.cmdline.return_value=['python','-m','codex_blender.cli','studio']
                folder=root/'projects'/'test';folder.mkdir(parents=True)
                (folder/'project.json').write_text('{"state":"planning"}')
                with self.assertRaisesRegex(RuntimeError,'tác vụ'):launcher.stop_stale_server()
                process.terminate.assert_not_called()
                (folder/'project.json').write_text('{"state":"ready"}')
                launcher.stop_stale_server()
                process.terminate.assert_called_once()

    def test_restart_recovers_socket_owner_when_saved_pid_is_stale(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(launcher,'DATA',Path(directory)):
            owner=MagicMock()
            owner.cwd.return_value=str(config.ROOT)
            owner.cmdline.return_value=['python','-m','codex_blender.cli','studio']
            owner.children.return_value=[]
            connection=MagicMock(pid=42,status=launcher.psutil.CONN_LISTEN)
            connection.laddr.ip='127.0.0.1'
            connection.laddr.port=8765
            with patch.object(launcher.psutil,'net_connections',return_value=[connection]), patch.object(launcher.psutil,'Process',return_value=owner) as lookup:
                launcher.stop_stale_server()
            lookup.assert_called_once_with(42)
            owner.terminate.assert_called_once()

    def test_restart_waits_for_windows_child(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(launcher,'DATA',Path(directory)):
            (Path(directory)/'server.pid').write_text('1234')
            parent=MagicMock()
            child=MagicMock()
            for process in (parent,child):
                process.cwd.return_value=str(config.ROOT)
                process.cmdline.return_value=['python','-m','codex_blender.cli','studio']
            parent.children.return_value=[child]
            with patch.object(launcher.psutil,'net_connections',return_value=[]), patch.object(launcher.psutil,'Process',return_value=parent):
                launcher.stop_stale_server()
            child.terminate.assert_called_once()
            child.wait.assert_called_once_with(timeout=10)

    def test_native_executable_does_not_require_npm(self):
        with patch.dict(os.environ, {'CODEX_PATH': 'C:/Apps/Codex/codex.exe'}), patch.object(config.shutil, 'which', return_value=None):
            self.assertEqual(config.codex_command(), ['C:/Apps/Codex/codex.exe'])

    def test_npm_wrapper_uses_node_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = root / 'node_modules/@openai/codex/bin/codex.js'
            entry.parent.mkdir(parents=True)
            entry.touch()
            with patch.dict(os.environ, {'CODEX_PATH': str(root / 'codex.cmd')}), patch.object(config.shutil, 'which', return_value='node'):
                self.assertEqual(config.codex_command(), ['node', str(entry)])

    @unittest.skipUnless(os.name == 'nt', 'Windows extension layout')
    def test_discovers_vscode_bundled_cli_without_path(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            binary = home / '.vscode/extensions/openai.chatgpt-test/bin/windows-x86_64/codex.exe'
            binary.parent.mkdir(parents=True)
            binary.touch()
            with patch.dict(os.environ, {'CODEX_PATH': ''}), patch.object(config.shutil, 'which', return_value=None), patch.object(config.Path, 'home', return_value=home):
                self.assertEqual(config.codex_command(), [str(binary)])
