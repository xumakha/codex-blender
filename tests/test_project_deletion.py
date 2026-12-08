import tempfile
import json
import os
import subprocess
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from codex_blender import jobs, studio, config, project_cleanup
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


class ProjectFrameCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.assets=self.root/'assets';self.assets.mkdir()
        self.outputs=self.root/'outputs';self.outputs.mkdir()
        self.enterContext(patch.object(studio,'DATA',self.root/'data'))
        self.enterContext(patch.object(config,'DATA',self.root/'data'))
        self.enterContext(patch.object(studio,'OUTPUTS',self.outputs))
        self.enterContext(patch.object(jobs,'OUTPUTS',self.outputs))
        self.enterContext(patch.object(config,'ASSETS',self.assets))
        self.enterContext(patch.object(config,'assets_dir',return_value=self.assets))
        self.stop=self.enterContext(patch.object(studio,'stop_project_processes'))
        self.timer=self.enterContext(patch.object(project_cleanup.threading,'Timer'))
        self.addCleanup(project_cleanup.stop)
        self.project=studio.create_project()
        self.pid=self.project['id']

    def job(self, jid, *, owner=None):
        path=self.outputs/jid;path.mkdir()
        jobs.write_json(path/'status.json',{'id':jid,'project_id':owner or self.pid,
            'state':'completed','mode':'video','frames_total':1})
        for name in ('frames','review'):
            (path/name).mkdir();(path/name/'frame.png').write_bytes(b'frames'*100)
        (path/'video.mp4').write_bytes(b'completed video')
        (path/'preview.png').write_bytes(b'preview')
        (path/'scene.blend').write_bytes(b'editable scene')
        return path

    def test_delete_cleans_every_owned_job_and_keeps_assets_exports_checkpoints_and_other_projects(self):
        owned=self.job('a'*32)
        preview=self.job('b'*32)
        # Legacy job has no ownership marker, but its checkpoint identifies it.
        jobs.write_json(preview/'status.json',{'state':'completed'})
        folder=studio.project_path(self.pid)
        check=folder/'unity-quality/key';check.mkdir(parents=True)
        jobs.write_json(check/'preview-job.json',{'id':preview.name})
        (folder/'checkpoint.json').write_text('saved')
        studio.save_project(self.pid,jobs=[owned.name])
        orphan=self.job('c'*32)  # Created before its ID was saved into project.jobs.
        other=studio.create_project()
        unrelated=self.job('d'*32,owner=other['id'])
        asset=self.assets/'source.glb';asset.write_bytes(b'original asset')
        response=studio.delete_project(self.pid)
        for path in (owned,preview,orphan):
            self.assertFalse((path/'frames').exists())
            self.assertFalse((path/'review').exists())
            self.assertEqual((path/'video.mp4').read_bytes(),b'completed video')
            self.assertTrue((path/'preview.png').exists())
        self.assertTrue((unrelated/'frames').is_dir())
        self.assertEqual(asset.read_bytes(),b'original asset')
        self.assertEqual((studio.DATA/'deleted-projects'/self.pid/'checkpoint.json').read_text(),'saved')
        self.assertEqual(response['cleanup']['freed_bytes'],3600)
        self.assertEqual(response['cleanup']['pending_jobs'],[])

    def test_shared_job_is_preserved_until_last_live_project_is_deleted(self):
        path=self.job('a'*32)
        other=studio.create_project()
        studio.save_project(self.pid,quality_job=path.name)
        studio.save_project(other['id'],current_job=path.name)
        result=studio.delete_project(self.pid)
        self.assertTrue((path/'frames').exists())
        self.assertFalse((path/'.cancelled').exists())
        self.assertEqual(result['cleanup']['preserved_shared_jobs'],[path.name])
        studio.delete_project(other['id'])
        self.assertFalse((path/'frames').exists())

    def test_locked_files_are_retried_after_restart_with_correct_freed_byte_total(self):
        path=self.job('a'*32)
        real=project_cleanup.shutil.rmtree
        def locked(target):
            if Path(target).name=='review':raise PermissionError('Open Unity frame')
            return real(target)
        with patch.object(project_cleanup.shutil,'rmtree',side_effect=locked):
            result=studio.delete_project(self.pid)
        self.assertEqual(result['cleanup']['pending_jobs'],[path.name])
        self.assertEqual(result['cleanup']['freed_bytes'],600)
        self.timer.return_value.start.assert_called_once()
        project_cleanup.stop()
        project_cleanup.restore()
        report=studio.DATA/'deleted-projects'/self.pid/'output-cleanup.json'
        state=json.loads(report.read_text())
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['freed_bytes'],1200)
        self.assertFalse((path/'review').exists())

    def test_configured_library_inside_cache_is_never_deleted(self):
        path=self.job('a'*32)
        library=path/'frames'/'library';library.mkdir()
        source=library/'source.glb';source.write_bytes(b'keep asset')
        with patch.object(config,'assets_dir',return_value=library):
            result=studio.delete_project(self.pid)
        self.assertEqual(source.read_bytes(),b'keep asset')
        self.assertEqual(result['cleanup']['pending_jobs'],[path.name])

    def test_linked_output_or_cache_cannot_delete_external_data(self):
        external=self.root/'external';external.mkdir()
        source=external/'source.glb';source.write_bytes(b'preserve')
        path=self.job('a'*32)
        link=path/'frames'/'linked'
        try:
            os.symlink(external,link,target_is_directory=True)
        except OSError:
            if os.name!='nt':
                self.skipTest('Directory symlink unavailable')
            created=subprocess.run(['cmd','/c','mklink','/J',str(link),str(external)],capture_output=True)
            self.assertEqual(created.returncode,0,created.stderr)
            self.addCleanup(lambda: os.rmdir(link) if link.exists() else None)
        result=studio.delete_project(self.pid)
        self.assertEqual(source.read_bytes(),b'preserve')
        self.assertEqual(result['cleanup']['pending_jobs'],[path.name])

    def test_invalid_or_linked_job_directory_is_not_followed(self):
        external=self.root/'external';external.mkdir()
        (external/'preserved.txt').write_text('keep')
        link=self.outputs/('f'*32)
        if os.name=='nt':
            made=subprocess.run(['cmd','/c','mklink','/J',str(link),str(external)],capture_output=True)
            self.assertEqual(made.returncode,0,made.stderr)
            self.addCleanup(lambda: os.rmdir(link) if link.exists() else None)
        else:
            os.symlink(external,link,target_is_directory=True)
        with self.assertRaises(ValueError):project_cleanup.job_directory(self.outputs,link.name)
        self.assertEqual((external/'preserved.txt').read_text(),'keep')

    def test_unity_cancellation_is_acknowledged_before_removing_frames(self):
        path=self.job('a'*32)
        jobs.write_json(path/'unity-status.json',{'state':'rendering'})
        studio.save_project(self.pid,jobs=[path.name])
        def acknowledge(seconds):
            self.assertTrue((path/'.cancelled').is_file())
            self.assertTrue((path/'frames/frame.png').is_file())
            jobs.write_json(path/'unity-status.json',{'state':'cancelled'})
        with patch.object(project_cleanup.time,'sleep',side_effect=acknowledge):
            result=studio.delete_project(self.pid)
        self.assertEqual(result['cleanup']['status'],'completed')
        self.assertFalse((path/'frames').exists())

    def test_deleted_project_cannot_allocate_a_late_worker_or_cleanup_external_ids(self):
        studio.delete_project(self.pid)
        with patch.object(jobs,'_submit') as submit:
            with self.assertRaises(studio.ProjectDeleted):jobs.submit(None,project_id=self.pid)
        submit.assert_not_called()
        with self.assertRaises(ValueError):project_cleanup.job_directory(self.outputs,'../assets')
