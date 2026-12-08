import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from codex_blender import automatic_visual_review as automatic, studio
from codex_blender.director import PreviewReview
from codex_blender.visual_validation import VisualReviewPending, inspect_frames


class AutomaticVisualReviewTests(unittest.TestCase):
    def blocked(self, name='scene-a'):
        from codex_blender.unity_quality import UnityQualityBlocked
        report=self.root/'projects'/self.pid/'unity-quality'/name/'review.json'
        report.parent.mkdir(parents=True,exist_ok=True)
        report.write_text('{"shots":[]}')
        error=UnityQualityBlocked('Unity: hình ảnh hoặc hành động chưa đạt ở cảnh 1.',record=report)
        studio.save_project(self.pid,state='error',error=str(error),unity_quality={
            'failed_shots':[0],'report':str(report)})
        return error

    def test_critical_review_automatically_resumes_with_fresh_failed_evidence(self):
        error=self.blocked()
        self.assertTrue(automatic.schedule_if_pending(self.pid,error))
        with patch.object(studio,'resume_process') as resume, \
             patch('codex_blender.manual_visual_review.decide',side_effect=AssertionError('No approval handoff')):
            self.fire()
        resume.assert_called_once_with(self.pid)
        project=studio.read_project(self.pid)
        self.assertEqual(project['automatic_visual_review']['status'],'running')
        self.assertEqual(project['unity_quality_recheck']['shots'],[0])
        self.assertEqual(project['unity_quality_recheck']['visual_key'],'scene-a')

    def test_critical_budget_survives_new_layouts_and_intervening_service_failure(self):
        for attempt in range(1,len(automatic.DELAYS)+1):
            error=self.blocked(f'scene-{attempt}')
            automatic.schedule_if_pending(self.pid,error)
            self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['attempt'],attempt)
            with patch.object(studio,'resume_process'):self.fire()
            studio.save_project(self.pid,state='error',error=str(self.error))
            automatic.schedule_if_pending(self.pid,self.error)
            with patch.object(studio,'resume_process'):self.fire()
        automatic.schedule_if_pending(self.pid,self.blocked('another-layout'))
        state=studio.read_project(self.pid)['automatic_visual_review']
        self.assertEqual(state['status'],'unavailable')
        self.assertEqual(state['attempt'],len(automatic.DELAYS))

    def test_restore_rearms_interrupted_critical_recovery_without_consuming_budget(self):
        automatic.schedule_if_pending(self.pid,self.blocked())
        with patch.object(studio,'resume_process'):self.fire()
        automatic.stop()
        studio.save_project(self.pid,error='Interrupted by Studio restart')
        automatic.restore()
        project=studio.read_project(self.pid)
        self.assertEqual(project['automatic_visual_review']['status'],'waiting')
        self.assertEqual(project['unity_quality_recovery']['attempt'],1)
        with patch.object(studio,'resume_process') as resume:self.fire()
        resume.assert_called_once_with(self.pid)

    def test_restore_recovers_legacy_critical_failure_without_manual_continue(self):
        self.blocked()
        automatic.restore()
        state=studio.read_project(self.pid)['automatic_visual_review']
        self.assertEqual(state['kind'],'unity_quality')
        self.assertEqual(state['status'],'waiting')

    def test_critical_pause_and_success_do_not_bypass_review_or_restart_work(self):
        error=self.blocked()
        studio.save_project(self.pid,pause_requested=True)
        self.assertFalse(automatic.schedule_if_pending(self.pid,error))
        studio.save_project(self.pid,pause_requested=False)
        automatic.schedule_if_pending(self.pid,error)
        automatic.quality_completed(self.pid)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'],'waiting')
        studio.save_project(self.pid,unity_quality={'failed_shots':[]})
        automatic.quality_completed(self.pid)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'],'completed')
        self.assertEqual(studio.read_project(self.pid)['unity_quality_recovery']['attempt'],0)
        with patch.object(studio,'resume_process') as resume:self.fire()
        resume.assert_not_called()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(studio, 'DATA', self.root))
        self.timer = self.enterContext(patch.object(automatic.threading, 'Timer'))
        self.addCleanup(automatic.stop)
        self.pid = studio.create_project(studio.Draft(prompt='Automatic review', voice_mode='none'))['id']
        self.folder = studio.project_path(self.pid)/'visual-review'
        self.folder.mkdir()
        self.record = self.folder/'decision.json'
        self.record.write_text('{"status":"pending"}')
        self.error = VisualReviewPending('Temporary image review failure', record=self.record)
        studio.save_project(self.pid, state='error', error=str(self.error),
            resume_options={'auto_render': False, 'render_mode': 'preview', 'asset_root': str(self.root)})

    def fire(self):
        state = studio.read_project(self.pid)['automatic_visual_review']
        automatic._retry(self.pid, state['key'], state['attempt'])

    def test_pending_review_resumes_automatically_without_a_human_decision(self):
        with patch('codex_blender.manual_visual_review.decide', side_effect=AssertionError('No manual handoff')), \
             patch.object(studio, 'resume_process') as resume:
            self.assertTrue(automatic.schedule_if_pending(self.pid, self.error))
            state = studio.read_project(self.pid)['automatic_visual_review']
            self.assertEqual((state['status'], state['attempt'], state['mode']), ('waiting', 1, 'automatic'))
            self.timer.return_value.start.assert_called_once()
            self.assertTrue(self.timer.return_value.daemon)
            self.fire()
            resume.assert_called_once_with(self.pid)
        self.assertEqual(json.loads(self.record.read_text())['status'], 'pending')

    def test_duplicate_notifications_do_not_schedule_duplicate_work(self):
        automatic.schedule_if_pending(self.pid, self.error)
        automatic.schedule_if_pending(self.pid, self.error)
        self.assertEqual(self.timer.call_count, 1)
        with patch.object(studio, 'resume_process') as resume:
            self.fire()
            self.fire()
        resume.assert_called_once()

    def test_retries_are_bounded_and_never_turn_missing_vision_into_approval(self):
        with patch.object(studio, 'resume_process'):
            for attempt in range(1, len(automatic.DELAYS)+1):
                automatic.schedule_if_pending(self.pid, self.error)
                self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['attempt'], attempt)
                self.fire()
            automatic.schedule_if_pending(self.pid, self.error)
        state = studio.read_project(self.pid)['automatic_visual_review']
        self.assertEqual(state['status'], 'unavailable')
        self.assertIsNone(state['next_retry_at'])
        self.assertEqual(self.timer.call_count, len(automatic.DELAYS))
        self.assertEqual(json.loads(self.record.read_text())['status'], 'pending')

    def test_user_pause_cancels_the_scheduled_retry_and_keeps_the_record(self):
        automatic.schedule_if_pending(self.pid, self.error)
        project = studio.control_render(self.pid, 'pause')
        self.assertEqual(project['state'], 'paused')
        self.timer.return_value.cancel.assert_called_once()
        with patch.object(studio, 'resume_process') as resume:
            self.fire()
        resume.assert_not_called()
        self.assertEqual(json.loads(self.record.read_text())['status'], 'pending')

    def test_restore_rearms_a_saved_waiting_review_without_spending_another_attempt(self):
        automatic.schedule_if_pending(self.pid, self.error)
        automatic.stop()
        automatic.restore()
        self.assertEqual(self.timer.call_count, 2)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['attempt'], 1)
        with patch.object(studio, 'resume_process') as resume:
            self.fire()
        resume.assert_called_once_with(self.pid)

    def test_restore_respects_a_saved_user_pause(self):
        automatic.schedule_if_pending(self.pid, self.error)
        studio.control_render(self.pid, 'pause')
        automatic.restore()
        self.assertEqual(self.timer.call_count, 1)

    def test_restore_migrates_a_legacy_wrapped_pending_review_without_manual_action(self):
        studio.save_project(self.pid, error='Chưa hoàn tất chuẩn bị video: Chưa duyệt được hình ảnh; '+str(self.folder))
        automatic.restore()
        state = studio.read_project(self.pid)['automatic_visual_review']
        self.assertEqual(state['status'], 'waiting')
        self.assertEqual(state['record'], str(self.record))
        self.timer.return_value.start.assert_called_once()

    def test_a_completed_ai_decision_cancels_a_stale_timer(self):
        automatic.schedule_if_pending(self.pid, self.error)
        automatic.mark_completed(self.pid, self.record)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'waiting')
        self.record.write_text('{"status":"approved","reviewer":"vision-model"}')
        automatic.mark_completed(self.pid, self.record)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'completed')
        with patch.object(studio, 'resume_process') as resume:
            self.fire()
        resume.assert_not_called()

    def test_a_different_failure_is_not_mistaken_for_a_pending_image_review(self):
        self.assertFalse(automatic.schedule_if_pending(self.pid, ValueError('Critical visual defect')))
        self.timer.assert_not_called()
        automatic.schedule_if_pending(self.pid, self.error)
        studio.save_project(self.pid, error='Unrelated render problem')
        with patch.object(studio, 'resume_process') as resume:
            self.fire()
        resume.assert_not_called()
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'superseded')

    def test_an_unrelated_failure_after_resume_is_not_retried_on_restart(self):
        automatic.schedule_if_pending(self.pid, self.error)
        with patch.object(studio, 'resume_process'):
            self.fire()
        studio.save_project(self.pid, error='Critical geometry problem')
        self.assertFalse(automatic.schedule_if_pending(self.pid, ValueError('Critical geometry problem')))
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'superseded')
        automatic.restore()
        self.assertEqual(self.timer.call_count, 1)

    def test_reusing_an_approved_legacy_decision_finishes_the_automatic_retry(self):
        from codex_blender.visual_validation import REVIEW_POLICY
        frame = self.root/'frame.png'
        frame.write_bytes(b'controlled image evidence')
        with self.assertRaises(VisualReviewPending) as pending:
            inspect_frames(self.pid, None, self.root, {}, [frame], self.folder, 'review',
                           Mock(side_effect=RuntimeError('Temporary vision failure')))
        studio.save_project(self.pid, error=str(pending.exception))
        automatic.schedule_if_pending(self.pid, pending.exception)
        current = Path(pending.exception.record)
        legacy = json.loads(current.read_text())
        legacy.update(policy=REVIEW_POLICY-1, status='approved', reviewer='vision-model',
                      review={'issues': [], 'warnings': ['Preserved historical review']})
        identity = {key: legacy[key] for key in ('task', 'images', 'policy')}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        (self.folder/(key+'.json')).write_text(json.dumps(legacy))
        planner = Mock()
        review = inspect_frames(self.pid, None, self.root, {}, [frame], self.folder, 'review', planner)
        planner.assert_not_called()
        self.assertEqual(review.warnings, ['Preserved historical review'])
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'completed')
        self.assertEqual(json.loads(current.read_text())['status'], 'pending')

    def test_prepared_shots_preserve_the_design_when_the_image_service_is_unavailable(self):
        from codex_blender import director
        from codex_blender.models import ShotBrief, ShotDesign, VideoPlan
        draft = studio.Draft.model_validate(studio.read_project(self.pid)['draft'])
        brief = ShotBrief(title='Hold', start=0, end=1, setting='Studio', actions=[], animate=False)
        plan = VideoPlan(title='Hold', duration=1, style='Simple', shots=[brief])
        design = ShotDesign(objects=[{'name': 'prop', 'kind': 'cube'}])
        with patch.object(director, 'check_design_assets'), \
             patch.object(director, 'call_planner', return_value=design) as planner, \
             patch('codex_blender.visual_validation.review_prepared_shot',
                   side_effect=[self.error, (design, [])]) as review:
            with self.assertRaises(VisualReviewPending) as pending:
                director.prepared_shots(self.pid, draft, self.root, plan, None, self.root, 'key', {})
            self.assertIs(pending.exception, self.error)
            self.assertEqual(review.call_count, 1)
            shots, _ = director.prepared_shots(self.pid, draft, self.root, plan, None, self.root, 'key', {})
            planner.assert_called_once()
        self.assertEqual(shots[0].objects, design.objects)

    def test_deleted_projects_are_not_recreated_by_a_timer(self):
        automatic.schedule_if_pending(self.pid, self.error)
        with patch.object(studio, 'read_project', side_effect=studio.ProjectDeleted('Deleted')), \
             patch.object(studio, 'save_project', side_effect=studio.ProjectDeleted('Deleted')), \
             patch.object(studio, 'resume_process') as resume:
            state = json.loads((studio.project_path(self.pid)/'project.json').read_text())['automatic_visual_review']
            automatic._retry(self.pid, state['key'], state['attempt'])
        resume.assert_not_called()

    def test_planning_failure_retries_saved_evidence_and_continues_without_manual_approval(self):
        draft = studio.Draft.model_validate(studio.read_project(self.pid)['draft'])
        frame = self.root/'frame.png'
        frame.write_bytes(b'controlled image evidence')
        with self.assertRaises(VisualReviewPending) as pending:
            inspect_frames(self.pid, draft, self.root, {}, [frame], self.folder, 'review',
                           Mock(side_effect=RuntimeError('Temporary vision failure')))
        with patch('codex_blender.director.plan_project', side_effect=pending.exception):
            studio.plan_scene(self.pid, draft, self.root)
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'waiting')
        with patch.object(studio.POOL, 'submit') as submit, \
             patch('codex_blender.manual_visual_review.decide', side_effect=AssertionError('No human step')):
            self.fire()
            submit.assert_called_once()
            ai = Mock(return_value=PreviewReview(verdict='pass'))
            inspect_frames(self.pid, draft, self.root, {}, [frame], self.folder, 'review', ai)
            ai.assert_called_once()
            self.assertEqual(ai.call_args.kwargs['images'], [frame])
        self.assertEqual(frame.read_bytes(), b'controlled image evidence')
        decision = next(json.loads(p.read_text()) for p in self.folder.glob('*.json') if p != self.record)
        self.assertEqual((decision['status'], decision['reviewer'], decision['mode']),
                         ('approved', 'vision-model', 'automatic'))
        self.assertEqual(studio.read_project(self.pid)['automatic_visual_review']['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
