import subprocess
import sys
import textwrap
import unittest

from codex_blender.config import ROOT


class ReviewImportTests(unittest.TestCase):
    def check_imports(self, source):
        result = subprocess.run(
            [sys.executable, '-c', textwrap.dedent(source)],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_review_modules_and_studio_import_without_blender_in_any_order(self):
        for first in ('visual_validation', 'director', 'unity_quality', 'webapp'):
            with self.subTest(first=first):
                self.check_imports(f'''
                    import importlib
                    import sys
                    importlib.import_module('codex_blender.{first}')
                    from codex_blender.visual_validation import FunctionalReview
                    from codex_blender.director import PreviewReview
                    from codex_blender.unity_quality import ShotReview
                    import codex_blender.webapp
                    assert issubclass(PreviewReview, FunctionalReview)
                    assert issubclass(ShotReview, FunctionalReview)
                    assert 'bpy' not in sys.modules
                ''')

    def test_lazy_planners_import_when_legacy_visual_validation_is_cached(self):
        for first in ('director', 'unity_quality'):
            with self.subTest(first=first):
                self.check_imports(f'''
                    import importlib
                    import codex_blender.visual_validation as cached
                    # An open Studio can retain the previous module while the
                    # planner's first lazy import reads updated files from disk.
                    del cached.FunctionalReview
                    cached.FUNCTIONAL_REVIEW = 'Previous review policy'
                    importlib.import_module('codex_blender.{first}')
                    from codex_blender.director import PreviewReview, REVIEW
                    from codex_blender.unity_quality import ShotReview, FUNCTIONAL_REVIEW
                    from codex_blender.visual_review_policy import FunctionalReview
                    assert issubclass(PreviewReview, FunctionalReview)
                    assert issubclass(ShotReview, FunctionalReview)
                    assert FUNCTIONAL_REVIEW in REVIEW
                    assert 'Previous review policy' not in REVIEW
                ''')


if __name__ == '__main__':
    unittest.main()
