import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from codex_blender import jobs
from codex_blender.process_control import stop_project_processes
from codex_blender.pause_control import checkpoint


class ProjectDeletionTests(unittest.TestCase):
    def test_terminate_only_matching_project_and_job_processes(self):
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)/'projects'/('a'*32)
            current=Mock(pid=1)
            planner=Mock(pid=2)
            planner.cmdline.return_value=['codex','-o',str(folder/'shot-output.json')]
            planner.children.return_value=[]
            other=Mock(pid=3)
            other.cmdline.return_value=['codex','-o',str(folder.parent/('b'*32)/'shot.json')]
            worker=Mock(pid=4)
            worker.cmdline.return_value=['python','-m','codex_blender.worker','c'*32]
            worker.children.return_value=[]
            unrelated_worker=Mock(pid=5)
            unrelated_worker.cmdline.return_value=['python','-m','codex_blender.worker','d'*32]
            current.children.return_value=[planner,other,worker,unrelated_worker]
            with patch('psutil.Process',return_value=current), \
                 patch('psutil.wait_procs',return_value=([],[])):
                stop_project_processes(folder,['c'*32])
            planner.terminate.assert_called_once()
            worker.terminate.assert_called_once()
            other.terminate.assert_not_called()
            unrelated_worker.terminate.assert_not_called()
            current.terminate.assert_not_called()

    def test_cancelled_render_cannot_continue_or_be_retried(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);folder=root/('a'*32);folder.mkdir()
            (folder/'.cancelled').touch()
            jobs.write_json(folder/'status.json',{'id':folder.name,'state':'queued','mode':'preview','frames_total':1})
            with patch.object(jobs,'OUTPUTS',root):
                self.assertEqual(jobs.status(folder.name)['state'],'cancelled')
                with self.assertRaises(ValueError):jobs.retry(folder.name)
            with self.assertRaisesRegex(RuntimeError,'hủy'):checkpoint(folder)
