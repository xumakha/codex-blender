import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import psutil
from codex_blender import launcher


class LauncherTests(unittest.TestCase):
    def test_running_owner_and_reused_pid(self):
        project={'state':'planning','planning_owner':{'pid':123,'created':10}}
        process=Mock()
        process.is_running.return_value=True
        process.create_time.return_value=10
        with patch.object(launcher.psutil,'Process',return_value=process):
            self.assertTrue(launcher.project_is_running(project))
            process.create_time.return_value=20
            self.assertFalse(launcher.project_is_running(project))
        with patch.object(launcher.psutil,'Process',side_effect=psutil.NoSuchProcess(123)):
            self.assertFalse(launcher.project_is_running(project))
        with patch.object(launcher.psutil,'Process',side_effect=psutil.AccessDenied(123)):
            self.assertTrue(launcher.project_is_running(project))

    def test_legacy_and_other_active_stages_are_protected(self):
        for state in ('planning','preparing_audio','exporting'):
            self.assertTrue(launcher.project_is_running({'state':state}))
        self.assertFalse(launcher.project_is_running({'state':'paused'}))
        self.assertFalse(launcher.project_is_running({'state':'error'}))

    def test_busy_server_opens_without_restart_or_launching_another_server(self):
        with tempfile.TemporaryDirectory() as work, \
             patch.object(launcher,'DATA',Path(work)), \
             patch.object(launcher,'source_revision',return_value='new'), \
             patch.object(launcher,'server_info',return_value={'application':'frame-studio','server_revision':'old'}), \
             patch.object(launcher,'stop_stale_server',side_effect=launcher.StudioBusy('busy')), \
             patch.object(launcher.subprocess,'Popen') as start, \
             patch.object(launcher.webbrowser,'open') as browser:
            launcher.main()
            browser.assert_called_once_with(launcher.URL)
            start.assert_not_called()

    def test_stale_project_record_does_not_block_verified_server_restart(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            folder=root/'projects'/'a';folder.mkdir(parents=True)
            record={'state':'planning','planning_owner':{'pid':123,'created':10}}
            path=folder/'project.json';path.write_text(json.dumps(record))
            (root/'server.pid').write_text('456')
            server=Mock()
            server.cwd.return_value=str(launcher.ROOT)
            server.cmdline.return_value=['python','-m','codex_blender.cli','studio']
            server.children.return_value=[]
            def process(pid):
                if pid==123:raise psutil.NoSuchProcess(pid)
                return server
            with patch.object(launcher,'DATA',root), \
                 patch.object(launcher.psutil,'net_connections',return_value=[]), \
                 patch.object(launcher.psutil,'Process',side_effect=process):
                launcher.stop_stale_server()
            server.terminate.assert_called_once()
            self.assertEqual(json.loads(path.read_text()),record)


if __name__=='__main__':
    unittest.main()
