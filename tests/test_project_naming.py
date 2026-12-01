import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_blender import studio
from codex_blender.models import SceneSpec, VideoPlan
from codex_blender.planning import signature
from codex_blender.project_naming import topic_name
from codex_blender.screenplay_planning import StoryOutline


TITLE = 'Chúc mừng, bạn đã phát minh ra cầu treo!'


def scene(**values):
    return SceneSpec(title=TITLE, objects=[{'name': 'bridge', 'kind': 'cube'}], **values)


class ProjectNamingTests(unittest.TestCase):
    def test_legacy_headline_becomes_the_topic_without_topic_specific_rules(self):
        for subject in ('cầu treo', 'khinh khí cầu', 'động cơ hơi nước'):
            with self.subTest(subject=subject):
                title = f'Chúc mừng, bạn đã phát minh ra {subject}!'
                self.assertEqual(topic_name(title), subject.upper())

    def test_planner_topic_is_used_instead_of_the_full_headline(self):
        self.assertEqual(topic_name('Vì sao mưa lại xuất hiện?', 'vòng tuần hoàn nước'),
                         'VÒNG TUẦN HOÀN NƯỚC')
        self.assertEqual(topic_name(TITLE, '  “cầu treo”  '), 'CẦU TREO')
        self.assertEqual(topic_name('Cầu treo'), 'CẦU TREO')

    def test_old_scene_plan_and_outline_documents_still_parse(self):
        self.assertIsNone(scene().project_name)
        plan = VideoPlan(title=TITLE, style='Warm blocks', duration=5, shots=[{
            'title': 'Build the bridge', 'start': 0, 'end': 5,
            'setting': 'A valley', 'actions': []}])
        self.assertIsNone(plan.project_name)
        outline = StoryOutline(title=TITLE, style='Warm blocks', shots=[{
            'id': 'bridge', 'title': 'Build the bridge', 'source': 'Build a bridge.',
            'section_ids': [0], 'goal': 'Show the bridge'}])
        self.assertIsNone(outline.project_name)

    def test_project_name_changes_do_not_invalidate_planning_progress(self):
        draft = studio.Draft(title=TITLE, prompt='Build a suspension bridge.')
        original = signature(draft)
        draft.title = 'CẦU TREO'
        self.assertEqual(signature(draft), original)

    def test_imported_scene_uses_topic_but_keeps_its_full_video_title(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(studio, 'DATA', Path(temporary)):
            project = studio.create_project(studio.Draft(title=TITLE, scene=scene()))
            self.assertEqual(project['draft']['title'], 'CẦU TREO')
            self.assertEqual(project['draft']['scene']['title'], TITLE)

    def test_explicit_project_names_are_preserved_on_create_and_save(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(studio, 'DATA', Path(temporary)):
            project = studio.create_project(studio.Draft(title='Dự án riêng',
                scene=scene(project_name='CẦU TREO')))
            self.assertEqual(project['draft']['title'], 'Dự án riêng')
            draft = project['draft']
            draft['title'] = 'Tên do tôi chọn'
            studio.save_project(project['id'], draft=draft)
            self.assertEqual(studio.read_project(project['id'])['draft']['title'], 'Tên do tôi chọn')

    def test_render_metadata_keeps_full_video_title_and_uses_current_project_name(self):
        for workflow in ('prepared', 'direct', 'local'):
            for structured in (False, True):
                with self.subTest(workflow=workflow, structured=structured):
                    source = scene()
                    if structured:
                        source = SceneSpec(title=TITLE, shots=[{
                            'title': 'Show the bridge', 'start': 0, 'end': 5,
                            'setting': 'A valley', 'actions': [],
                            'objects': [{'name': 'bridge', 'kind': 'cube'}]}])
                    draft = studio.Draft(title='CẦU TREO', scene=source,
                                         generation_workflow=workflow)
                    rendered = studio.scene_for_render(draft)
                    self.assertEqual(rendered.title, TITLE)
                    self.assertEqual(rendered.project_name, 'CẦU TREO')
                    self.assertIsNone(source.project_name)


if __name__ == '__main__':
    unittest.main()
