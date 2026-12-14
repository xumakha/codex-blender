"""Previz storyboard rows come from actual review frames and carry the shot direction."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from codex_blender.storyboard import build


class StoryboardTests(unittest.TestCase):
    def test_one_row_per_rendered_shot_with_three_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            review = Path(folder)/'review'
            review.mkdir()
            for shot in (1, 2):
                for fraction in ('0.00', '0.25', '0.50', '0.75', '0.99'):
                    Image.new('RGB', (72, 128), '#336699').save(review/f'shot_{shot:02d}_{fraction}.png')
            shots = [{'title': 'Mở đầu', 'direction': {'shot': 'wide', 'purpose': 'Giới thiệu căn phòng'}},
                     {'title': 'Cận cảnh'}, {'title': 'Chưa render'}]
            target = build(folder, shots, Path(folder)/'storyboard.jpg')
            with Image.open(target) as sheet:
                row = round(180*128/72) + 14
                self.assertEqual(sheet.height, 14 + 2*row)
            with tempfile.TemporaryDirectory() as empty:
                self.assertIsNone(build(empty, shots, Path(empty)/'none.jpg'))


if __name__ == '__main__':
    unittest.main()
