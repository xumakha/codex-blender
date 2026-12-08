import tempfile
import unittest
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from starlette.testclient import TestClient
from codex_blender import studio, director
from codex_blender.models import ShotDesign
from codex_blender.process_control import checkpoint, ProcessPaused
from codex_blender.webapp import app


class ProcessPauseTests(unittest.TestCase):
    def test_explicit_quality_resume_requests_fresh_failed_shot_review(self):
        studio.save_project(self.pid,state='error',error='Unity: hình ảnh hoặc hành động chưa đạt ở cảnh 1.',
            unity_quality={'failed_shots':[0],'report':str(self.root/'unity-quality'/'scene-key'/'review.json')})
        with patch.object(studio,'start_plan',return_value={}) as start:
            studio.resume_process(self.pid)
        value=studio.read_project(self.pid)['unity_quality_recheck']
        self.assertEqual(value['shots'],[0])
        self.assertEqual(value['visual_key'],'scene-key')
        self.assertTrue(value['id'])
        start.assert_called_once()
    def setUp(self):
        self.enterContext(patch('codex_blender.runtime_skills.context_for', return_value=''))
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        data=patch.object(studio,'DATA',self.root/'data')
        data.start();self.addCleanup(data.stop)
        self.project=studio.create_project(studio.Draft(prompt='A moving gear'))
        self.pid=self.project['id']
        studio.save_project(self.pid,state='planning')

    def test_pause_stops_before_next_stage_and_survives_restart(self):
        studio.control_render(self.pid,'pause')
        self.assertTrue(studio.read_project(self.pid)['pause_requested'])
        with self.assertRaises(ProcessPaused):checkpoint(self.pid)
        with TestClient(app,headers={'X-Studio-Request':'1'}) as client:
            history=client.get('/api/processes').json()
            self.assertEqual(history[0]['state'],'paused')
            self.assertTrue(history[0]['can_resume'])
            with patch.object(studio.POOL,'submit') as submit:
                response=client.post(f'/api/projects/{self.pid}/control/resume',json={})
            self.assertEqual(response.status_code,200,response.text)
            submit.assert_called_once()
            self.assertFalse(response.json()['pause_requested'])

    def test_cannot_resume_before_current_step_acknowledges_pause(self):
        studio.control_render(self.pid,'pause')
        with patch.object(studio.POOL,'submit') as submit:
            with self.assertRaises(ValueError):studio.resume_process(self.pid)
        submit.assert_not_called()
        self.assertEqual(studio.read_project(self.pid)['state'],'planning')

    def test_planner_saves_inflight_result_before_pausing_and_reuses_it(self):
        draft=studio.Draft(prompt='A moving gear')
        value=ShotDesign(objects=[{'name':'gear','kind':'cube'}])
        def complete(command,**kwargs):
            Path(command[command.index('-o')+1]).write_text(value.model_dump_json(),encoding='utf-8')
            studio.control_render(self.pid,'pause')
            return SimpleNamespace(returncode=0)
        with patch.object(director,'codex_command',return_value=['codex']),patch.object(studio,'planner_mcp_overrides',return_value=[]),patch.object(director.subprocess,'run',side_effect=complete) as run:
            with self.assertRaises(ProcessPaused):
                director.call_planner(self.pid,draft,self.root,ShotDesign,{},'Test','shot-test')
            studio.save_project(self.pid,state='planning',pause_requested=False)
            cached=director.call_planner(self.pid,draft,self.root,ShotDesign,{},'Test','shot-test')
            self.assertEqual(cached,value)
            run.assert_called_once()

    def test_paused_audio_resumes_audio_instead_of_replanning(self):
        studio.save_project(self.pid,state='preparing_audio')
        studio.control_render(self.pid,'pause')
        with self.assertRaises(ProcessPaused):checkpoint(self.pid)
        with patch.object(studio,'render_project',return_value={}) as render,patch.object(studio,'start_plan') as plan:
            studio.resume_process(self.pid)
        render.assert_called_once_with(self.pid,'video')
        plan.assert_not_called()

    def test_planner_timeout_is_actionable_and_preserves_checkpoints(self):
        marker=studio.project_path(self.pid)/'completed-checkpoint.json'
        marker.write_text('{}',encoding='utf-8')
        with patch.object(director,'codex_command',return_value=['codex']), \
             patch.object(studio,'planner_mcp_overrides',return_value=[]), \
             patch.dict('os.environ',{'CODEX_PLANNER_TIMEOUT_SECONDS':'1234'}), \
             patch.object(director.subprocess,'run',side_effect=subprocess.TimeoutExpired(['codex'],1234)) as run:
            with self.assertRaisesRegex(director.PlannerInterrupted,'1234.*screenplay'):
                director.call_planner(self.pid,studio.Draft(prompt='Test'),self.root,ShotDesign,{},'Test','screenplay')
        self.assertEqual(run.call_args.kwargs['timeout'],1234)
        self.assertTrue(marker.exists())

    def test_timeout_after_complete_output_still_saves_checkpoint(self):
        value=ShotDesign(objects=[{'name':'gear','kind':'cube'}])
        def complete(command,**kwargs):
            Path(command[command.index('-o')+1]).write_text(value.model_dump_json(),encoding='utf-8')
            raise subprocess.TimeoutExpired(command,1800)
        with patch.object(director,'codex_command',return_value=['codex']), \
             patch.object(studio,'planner_mcp_overrides',return_value=[]), \
             patch.object(director.subprocess,'run',side_effect=complete) as run:
            for _ in range(2):
                result=director.call_planner(self.pid,studio.Draft(prompt='Test'),self.root,ShotDesign,{},'Test','shot')
                self.assertEqual(result,value)
            run.assert_called_once()
