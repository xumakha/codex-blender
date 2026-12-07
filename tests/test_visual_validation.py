import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from codex_blender.director import PreviewReview
from codex_blender.visual_validation import inspect_frames, VisualReviewPending, cached_shot_preview, REVIEW_POLICY


class VisualValidationTests(unittest.TestCase):
    def test_ai_review_uses_automatic_retry_budget_and_never_calls_the_manual_decision_api(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            image = folder/'frame.png'
            image.write_bytes(b'controlled rendered evidence')
            planner = Mock(return_value=PreviewReview(verdict='pass'))
            with patch('codex_blender.manual_visual_review.decide', side_effect=AssertionError('No manual review')):
                inspect_frames('p', None, folder, {}, [image], folder/'reviews', 'auto-review', planner)
            self.assertEqual(planner.call_args.kwargs['attempts'], 2)
            record = json.loads(next((folder/'reviews').glob('*.json')).read_text())
            self.assertEqual(record['reviewer'], 'vision-model')
            self.assertEqual(record['mode'], 'automatic')
            self.assertEqual(record['status'], 'approved')

    def test_user_pause_during_ai_review_is_preserved_without_a_failure_handoff(self):
        from codex_blender.process_control import ProcessPaused
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            image = folder/'frame.png'
            image.write_bytes(b'controlled rendered evidence')
            planner = Mock(side_effect=ProcessPaused())
            with self.assertRaises(ProcessPaused):
                inspect_frames('p', None, folder, {}, [image], folder/'reviews', 'auto-review', planner)
            record = json.loads(next((folder/'reviews').glob('*.json')).read_text())
            self.assertEqual(record['status'], 'pending')
            self.assertNotIn('error', record)

    def test_advisory_verdict_keeps_notes_without_blocking_or_requesting_a_repair(self):
        from unittest.mock import patch
        from codex_blender.models import ShotBrief, ShotDesign, VideoPlan
        from codex_blender.visual_validation import review_prepared_shot
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root/'frame.png'
            image.write_bytes(b'actual evidence fixture')
            design = ShotDesign(objects=[{'name': 'actor', 'kind': 'cube'}])
            brief = ShotBrief(title='Hold', start=0, end=1, setting='Room', actions=[], animate=False)
            plan = VideoPlan(title='Hold', duration=1, style='Simple', shots=[brief])
            planner = Mock(return_value=PreviewReview(verdict='advisory',
                issues=['Hand contact is approximate', 'Secondary prop is partly cropped'], warnings=[]))
            draft = Mock(auto_repair=True, max_repair_attempts=3, samples=4, prompt='A readable scene')
            with patch('codex_blender.visual_validation.cached_shot_preview',
                       return_value=({'visible_times': {}}, [image])) as render:
                result, notes = review_prepared_shot('p', draft, root, plan, brief, design,
                    root/'shot', Mock(), planner)
            self.assertEqual(result, design)
            self.assertEqual(notes, ['Hand contact is approximate', 'Secondary prop is partly cropped'])
            render.assert_called_once()
            planner.assert_called_once()
            record = next((root/'shot').rglob('visual-review/*.json'))
            self.assertEqual(json.loads(record.read_text())['status'], 'approved')

    def test_prior_approved_and_human_rejected_images_keep_their_decisions(self):
        for status, reviewer in [('approved', 'vision-model'), ('failed', 'human')]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                image = root/'frame.png'
                image.write_bytes(b'actual evidence fixture')
                evidence = {'task': {}, 'images': [{'path': str(image),
                    'sha256': hashlib.sha256(image.read_bytes()).hexdigest()}], 'policy': REVIEW_POLICY-1}
                key = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
                record = {**evidence, 'status': status, 'reviewer': reviewer,
                    'review': {'issues': ['Main action unreadable'] if status == 'failed' else [], 'warnings': []}}
                (root/f'{key}.json').write_text(json.dumps(record))
                planner = Mock(side_effect=AssertionError('Reuse the retained decision'))
                if status == 'failed':
                    with self.assertRaisesRegex(ValueError, 'Main action unreadable'):
                        inspect_frames('p', None, root, {}, [image], root, 'review', planner)
                else:
                    self.assertFalse(inspect_frames('p', None, root, {}, [image], root, 'review', planner).issues)
                planner.assert_not_called()

    def test_previous_policy_failure_is_reassessed_and_critical_evidence_still_blocks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root/'frame.png'
            image.write_bytes(b'actual evidence fixture')
            evidence = {'task': {}, 'images': [{'path': str(image),
                'sha256': hashlib.sha256(image.read_bytes()).hexdigest()}], 'policy': REVIEW_POLICY-1}
            key = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
            old = root/f'{key}.json'
            old.write_text(json.dumps({**evidence, 'status': 'failed',
                'review': {'issues': ['Small gap'], 'warnings': []}}))
            before = old.read_bytes()
            planner = Mock(return_value=PreviewReview(verdict='critical',
                issues=['Main subject absent throughout the sampled sequence'], warnings=[]))
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, 'Main subject absent'):
                    inspect_frames('p', None, root, {}, [image], root, 'review', planner)
            planner.assert_called_once()
            self.assertEqual(old.read_bytes(), before)

    def test_updated_policy_reconsiders_old_failure_using_same_images(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root/'frame.png'
            image.write_bytes(b'actual evidence fixture')
            evidence = {'task': {}, 'images': [{'path': str(image),
                'sha256': hashlib.sha256(image.read_bytes()).hexdigest()}]}
            key = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
            old = root/f'{key}.json'
            rejected = {**evidence, 'policy': 1, 'status': 'failed',
                        'review': {'issues': ['Minor detail should be smaller'], 'warnings': []}}
            old.write_text(json.dumps(rejected), encoding='utf-8')
            planner = Mock(return_value=PreviewReview(issues=[], warnings=['Minor detail']))
            for _ in range(2):
                value = inspect_frames('p', None, root, {}, [image], root, 'shot-review', planner)
                self.assertEqual(value.warnings, ['Minor detail'])
            planner.assert_called_once()
            self.assertEqual(planner.call_args.kwargs['images'], [image])
            self.assertEqual(json.loads(old.read_text(encoding='utf-8')), rejected)

    def test_manual_resume_reuses_the_same_rendered_evidence_without_vision_call(self):
        from unittest.mock import patch
        from PIL import Image
        from codex_blender.models import VideoPlan, ShotBrief, ShotDesign
        from codex_blender.manual_visual_review import decide
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            brief=ShotBrief(title='Hold',start=0,end=1,setting='Studio',actions=[],animate=False)
            plan=VideoPlan(title='Hold',duration=1,style='Simple',font=None,shots=[brief])
            design=ShotDesign(objects=[{'name':'prop','kind':'cube'}])
            def render(folder,*args):
                image=folder/'actual.png';Image.new('RGB',(4,4),'orange').save(image)
                return {'images':[{'file':image.name,'second':0}],'visible_times':{}},[image]
            with patch('codex_blender.director.render_shot_review',side_effect=render) as renderer:
                _,images=cached_shot_preview(root/'previews',root,plan,brief,design,4)
                planner=Mock(side_effect=RuntimeError('Vision unavailable'))
                with self.assertRaises(VisualReviewPending):
                    inspect_frames('p',None,root,{},images,root/'visual-review','review',planner)
                record=next((root/'visual-review').glob('*.json'))
                decide(root,root,record.relative_to(root).as_posix(),True,'Inspected actual still')
                _,same_images=cached_shot_preview(root/'previews',root,plan,brief,design,4)
                review=inspect_frames('p',None,root,{},same_images,root/'visual-review','review',planner)
                self.assertFalse(review.issues)
                renderer.assert_called_once();planner.assert_called_once()

    def test_actual_images_reach_review_and_only_same_evidence_reuses_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root/'frame.png'
            image.write_bytes(b'actual evidence fixture')
            planner = Mock(return_value=PreviewReview(issues=[], warnings=[]))
            for _ in range(2):
                inspect_frames('p', None, root, {'action': 'hold'}, [image], root/'reviews', 'shot-review', planner)
            planner.assert_called_once()
            self.assertEqual(planner.call_args.kwargs['images'], [image])
            image.write_bytes(b'changed evidence')
            inspect_frames('p', None, root, {'action': 'hold'}, [image], root/'reviews', 'shot-review', planner)
            self.assertEqual(planner.call_count, 2)

    def test_critical_issue_blocks_and_unavailable_vision_remains_pending(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root/'frame.png'
            image.write_bytes(b'frame')
            planner = Mock(return_value=PreviewReview(verdict='critical',
                issues=['Main subject entirely missing throughout the sampled sequence'], warnings=[]))
            with self.assertRaisesRegex(ValueError, 'Main subject entirely missing'):
                inspect_frames('p', None, root, {}, [image], root/'failed', 'review', planner)
            planner.side_effect = RuntimeError('Vision unavailable')
            with self.assertRaises(VisualReviewPending):
                inspect_frames('p', None, root, {}, [image], root/'pending', 'review', planner)
            self.assertIn('"status": "pending"', next((root/'pending').glob('*.json')).read_text())
