import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from codex_blender import runtime_skills as skills
from codex_blender.studio import Draft


def selection():
    return skills.RuntimeSkillPlan(selections=[
        skills.SkillUse(skill='visual-storytelling', phases=['story'], reason='Show a causal change'),
        skills.SkillUse(skill='object-design', phases=['object'], reason='Unfamiliar functional shape'),
        skills.SkillUse(skill='spatial-reasoning', phases=['layout'], reason='Supported moving subject'),
        skills.SkillUse(skill='animation-principles', phases=['motion'], scenes=[0], reason='Contact then release'),
        skills.SkillUse(skill='camera-direction', phases=['motion'], scenes=[1], reason='Keep primary action legible'),
        skills.SkillUse(skill='visual-validation', phases=['review'], reason='Inspect actual output')])


class RuntimeSkillsTests(unittest.TestCase):
    def test_semantic_selection_is_cached_and_scene_specific_without_topic_lookup(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            planner = Mock(return_value=selection())
            draft = Draft(prompt='An unfamiliar object transfers a load, then releases it.')
            first = skills.context_for('p', draft, folder, {}, 'shot-01', 'ShotDesign', planner, folder)
            second = skills.context_for('p', draft, folder, {}, 'shot-02', 'ShotDesign', planner, folder)
            planner.assert_called_once()
            self.assertIn('animation-principles', first)
            self.assertNotIn('camera-direction/SKILL.md', first)
            self.assertIn('camera-direction', second)
            self.assertNotIn('character-animation', first+second)
            records = [json.loads(path.read_text()) for path in (folder/'runtime-skills').glob('shot-*.json')]
            self.assertEqual({row['scene_index'] for row in records}, {0, 1})
            self.assertTrue(all(row['characters'] <= skills.MAX_CONTEXT for row in records))

    def test_rejects_unknown_skill_reference_traversal_and_incomplete_plan(self):
        for field, value in [('skill', '../outside'), ('references', ['../../secret']), ('scenes', [-1])]:
            data = selection().model_dump()
            data['selections'][0][field] = value
            with self.assertRaises(ValueError):
                skills.RuntimeSkillPlan.model_validate(data)
        with self.assertRaises(ValueError):
            skills.RuntimeSkillPlan(selections=[])

    def test_all_skill_documents_are_original_packaged_and_bounded(self):
        self.assertTrue({'unity-scene-authoring','unity-humanoid-animation'} <= set(skills.catalog()))
        for name, item in skills.catalog().items():
            self.assertGreater(item['version'], 0)
            self.assertLess(len((skills.SKILLS/name/'SKILL.md').read_text()), 2500)

    def test_broad_selection_trims_whole_documents_without_failing_project(self):
        plan=skills.RuntimeSkillPlan(selections=[skills.SkillUse(skill=name,
            phases=['object'],reason='This broad brief needs this capability',
            references=item['references']) for name,item in skills.catalog().items()])
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            context=skills.context_for('p',Draft(prompt='Broad creative brief'),folder,{},
                'generate-test','GeneratedAssembly',Mock(return_value=plan),folder)
            self.assertLessEqual(len(context),skills.MAX_CONTEXT)
            record=json.loads(next((folder/'runtime-skills').glob('generate-test-*.json')).read_text())
            self.assertTrue(record['omitted'])
            self.assertTrue(all(row['reason']=='context budget' for row in record['omitted']))


if __name__ == '__main__':
    unittest.main()
