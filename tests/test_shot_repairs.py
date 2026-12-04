import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from codex_blender.models import ShotDesign, ShotBrief, VideoPlan, validate_objects
from codex_blender.shot_repairs import ShotVisualRepair, apply_repair, repair_context
from codex_blender.prepared_layout import PreparedShotLayout, apply_layout
from codex_blender.visual_validation import ShotNeedsRepair, review_prepared_shot
from codex_blender.director import PreviewReview, prepared_shots


class ShotRepairTests(unittest.TestCase):
    def design(self):
        return ShotDesign(ground=False,objects=[
            {'name':'root','kind':'empty','location':[0,0,0]},
            {'name':'arm','kind':'model','asset':'original.glb','parent':'root'},
            {'name':'unchanged','kind':'cube','location':[4,0,1]}],rigs=[
                {'name':'Rig','root':'root','bones':[{'name':'arm','head':[0,0,0],
                    'tail':[0,0,1],'objects':['arm']}]}])

    def test_local_edits_preserve_geometry_rest_bones_and_other_objects(self):
        original=self.design();before=original.model_dump(mode='json')
        result=apply_repair(original,ShotVisualRepair(
            object_edits=[{'name':'root','location':[1,2,0]}],
            bone_edits=[{'rig':'Rig','bone':'arm','keyframes':[{'time':1,'rotation':[20,0,0]}]}]))
        self.assertEqual(original.model_dump(mode='json'),before)
        self.assertEqual(result.objects[0].location,(1,2,0))
        self.assertEqual(result.objects[1:],original.objects[1:])
        self.assertEqual(result.rigs[0].bones[0].head,original.rigs[0].bones[0].head)
        self.assertEqual(result.rigs[0].bones[0].objects,['arm'])
        self.assertEqual(len(result.rigs[0].bones[0].keyframes),1)

    def test_unknown_duplicate_or_conflicting_targets_fail_without_mutation(self):
        original=self.design();before=original.model_dump(mode='json')
        for values in [dict(object_edits=[{'name':'unknown'}]),
                       dict(object_edits=[{'name':'root'},{'name':'root'}]),
                       dict(object_edits=[{'name':'arm','parent':'root','detach':True}]),
                       dict(bone_edits=[{'rig':'Rig','bone':'missing'}])]:
            with self.subTest(values=values),self.assertRaises(ValueError):
                apply_repair(original,ShotVisualRepair(**values))
            self.assertEqual(original.model_dump(mode='json'),before)

    def test_context_removes_null_keyframe_fields_and_keeps_hidden_objects(self):
        design=self.design();design.objects[-1].visible=False
        before=design.model_dump(mode='json');context=repair_context(design)
        self.assertNotIn('mesh',context['objects'][0])
        self.assertFalse(context['objects'][-1]['visible'])
        self.assertEqual(design.model_dump(mode='json'),before)
        self.assertLess(len(json.dumps(context)),len(json.dumps(before)))

    def test_visual_retry_requests_a_small_patch_then_renders_the_repaired_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'01';folder.mkdir()
            image=folder/'actual.png';image.write_bytes(b'fixture')
            design=self.design()
            brief=ShotBrief(title='Hold',start=0,end=1,setting='Studio',actions=[],animate=False)
            plan=VideoPlan(title='Hold',duration=1,style='Simple',shots=[brief])
            draft=Mock(max_repair_attempts=1,auto_repair=True,samples=4,prompt='Keep the whole scene')
            planner=Mock(return_value=ShotVisualRepair(object_edits=[{'name':'root','location':[0,0,.2]}]))
            def validate(value):validate_objects(value.objects,value.camera,1)
            def render(work,*args):
                work.mkdir(parents=True,exist_ok=True)
                return {'visible_times':{}},[image]
            with patch('codex_blender.visual_validation.cached_shot_preview',side_effect=render) as renderer, \
                 patch('codex_blender.visual_validation.inspect_frames',side_effect=[ValueError('Foot contact'),PreviewReview(issues=[],warnings=[])]):
                fixed,_=review_prepared_shot('p',draft,folder,plan,brief,design,folder,validate,planner)
            self.assertEqual(planner.call_args.args[3],ShotVisualRepair)
            self.assertEqual(planner.call_args.kwargs['images'],[image])
            self.assertEqual(fixed.objects[0].location,(0,0,.2))
            self.assertEqual(renderer.call_count,2)
            self.assertTrue((folder/'attempt-00/repaired-design.json').is_file())
            with patch('codex_blender.visual_validation.cached_shot_preview',side_effect=render) as renderer, \
                 patch('codex_blender.visual_validation.inspect_frames',return_value=PreviewReview(issues=[],warnings=[])):
                restored,_=review_prepared_shot('p',draft,folder,plan,brief,design,folder,validate,planner)
            self.assertEqual(restored,fixed)
            self.assertEqual(renderer.call_args.args[0],folder/'attempt-01')
            planner.assert_called_once()

    def test_prepared_work_finishes_other_shots_before_recomposing_failed_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root/'preview.png'
            image.write_bytes(b'evidence fixture')
            briefs = [ShotBrief(title=title, start=i, end=i+1, setting='Room', actions=[], animate=False)
                      for i, title in enumerate(('First', 'Second'))]
            plan = VideoPlan(title='Two shots', duration=2, style='Simple', shots=briefs)
            design = self.design()
            layout = PreparedShotLayout(object_edits=[{'name': 'root', 'location': [1, 0, 0]}])
            fixed = apply_layout(design, layout)
            reviewed = []

            def review(pid, draft, root, plan, brief, candidate, folder, validate, planner, *, verify_only=False):
                reviewed.append((brief.title, verify_only))
                if brief.title == 'First' and not verify_only:
                    raise ShotNeedsRepair('Required action is hidden', candidate, [image])
                return candidate, []

            draft = Mock(auto_repair=True, max_repair_attempts=1)
            with patch('codex_blender.director.checkpoint'), patch('codex_blender.director.progress'), \
                 patch('codex_blender.studio.save_project'), patch('codex_blender.director.check_design_assets'), \
                 patch('codex_blender.director.validate_assets'), \
                 patch('codex_blender.visual_validation.review_prepared_shot', side_effect=review), \
                 patch('codex_blender.director.call_planner', side_effect=[design, design, layout]) as planner:
                shots, _ = prepared_shots('p', draft, root, plan, None, root, 'key', {})
                self.assertEqual(reviewed, [('First', False), ('Second', False), ('First', True)])
                self.assertEqual([shot.title for shot in shots], ['First', 'Second'])
                self.assertEqual(shots[0].objects, fixed.objects)
                self.assertEqual(shots[1].objects, design.objects)
                self.assertEqual(planner.call_args.args[6], 'shot-01-recompose')
                self.assertIs(planner.call_args.args[3], PreparedShotLayout)
                self.assertEqual(planner.call_args.kwargs['images'], [image])
                self.assertEqual(prepared_shots('p', draft, root, plan, None, root, 'key', {})[0], shots)
                self.assertEqual(planner.call_count, 3)


if __name__=='__main__':unittest.main()
