"""Project fonts travel with the package instead of depending on a local library."""
import tempfile
import unittest
from pathlib import Path
from codex_blender import fonts
from codex_blender.config import validate_assets
from codex_blender.models import SceneSpec
from codex_blender.studio import Draft

class ProjectFontTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_new_project_restores_default_in_empty_library(self):
        preferred = Draft().font
        self.assertEqual(preferred, fonts.DEFAULT_PROJECT_FONT)
        actual = fonts.ensure_font(self.root, preferred)
        source = Path(fonts.__file__).parent / 'resources/fonts/Montserrat-Black.ttf'
        self.assertEqual((self.root / actual).read_bytes(), source.read_bytes())
        self.assertTrue(fonts.supports_vietnamese(self.root / actual))
        self.assertEqual(fonts.ensure_font(self.root, preferred), actual)

    def test_saved_custom_font_missing_on_other_machine_uses_bundled_default(self):
        scene = SceneSpec(font='fonts/NANGPicaflor-SemiBold-9705694e.ttf', objects=[{'name':'root','kind':'empty'}])
        validate_assets(scene, self.root)
        self.assertEqual(scene.font, fonts.DEFAULT_PROJECT_FONT)
        self.assertTrue((self.root / scene.font).is_file())

    def test_existing_selected_font_is_preserved(self):
        target = self.root / 'selected.ttf'
        target.write_bytes(fonts.caption_font().read_bytes())
        self.assertEqual(fonts.ensure_font(self.root, 'selected.ttf'), 'selected.ttf')
        self.assertEqual(target.read_bytes(), fonts.caption_font().read_bytes())

    def test_missing_paths_outside_library_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'inside'):
            fonts.ensure_font(self.root, '../outside.ttf')
        self.assertFalse((self.root / 'fonts').exists())

    def test_missing_non_font_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'ttf or otf'):
            fonts.ensure_font(self.root, 'fonts/wrong.glb')
