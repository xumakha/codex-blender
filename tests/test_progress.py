import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from codex_blender import studio
from codex_blender.progress import update


class ProgressTests(unittest.TestCase):
    def test_stage_counts_persist_and_keep_previous_stages(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio,'DATA',Path(tmp)):
            project=studio.create_project()
            update(project['id'],'inventory',1,1)
            update(project['id'],'assets',2,5,'Third asset')
            studio.save_project(project['id'],state='paused')
            saved=studio.read_project(project['id'])
            self.assertEqual(saved['progress']['inventory']['state'],'completed')
            self.assertEqual(saved['progress']['assets']['completed'],2)
            self.assertEqual(saved['progress']['assets']['total'],5)
            self.assertEqual(saved['progress_stage'],'assets')
            self.assertEqual(saved['progress']['assets']['detail'],'Third asset')
