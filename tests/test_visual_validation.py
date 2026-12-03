import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from codex_blender.director import PreviewReview
from codex_blender.visual_validation import inspect_frames, VisualReviewPending, cached_shot_preview


class VisualValidationTests(unittest.TestCase):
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
            planner = Mock(return_value=PreviewReview(issues=['Disconnected grip at 1s'], warnings=[]))
            with self.assertRaisesRegex(ValueError, 'Disconnected grip'):
                inspect_frames('p', None, root, {}, [image], root/'failed', 'review', planner)
            planner.side_effect = RuntimeError('Vision unavailable')
            with self.assertRaises(VisualReviewPending):
                inspect_frames('p', None, root, {}, [image], root/'pending', 'review', planner)
            self.assertIn('"status": "pending"', next((root/'pending').glob('*.json')).read_text())
