import unittest
from codex_blender.models import Object, Rig, validate_rigs

class BoneAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.objects = [Object(name='root', kind='empty'),
                        Object(name='pivot', kind='empty', parent='root'),
                        Object(name='wing', kind='cube', parent='pivot')]
        self.rig = Rig(name='rig', root='root', bones=[
            {'name': 'grip', 'head': [0,0,0], 'tail': [0,0,1], 'attachments': ['pivot']}])

    def test_pivot_attachment_is_valid_and_serializes(self):
        validate_rigs([self.rig], self.objects, 1)
        self.assertEqual(Rig.model_validate_json(self.rig.model_dump_json()), self.rig)

    def test_missing_pivot_and_rig_root_are_rejected(self):
        for name in ('absent', 'root', 'wing'):
            self.rig.bones[0].attachments = [name]
            with self.assertRaises(ValueError):
                validate_rigs([self.rig], self.objects, 1)

    def test_double_deformation_is_rejected(self):
        self.rig.bones[0].objects = ['wing']
        with self.assertRaisesRegex(ValueError, 'overlap'):
            validate_rigs([self.rig], self.objects, 1)
