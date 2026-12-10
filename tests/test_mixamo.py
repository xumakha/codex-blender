import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import mixamo,config
from codex_blender.models import AnimationClipUse


class MixamoTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config,'assets_dir',return_value=self.root))

    def test_import_copies_fbx_and_preserves_original_filename_only_as_metadata(self):
        payload=b'Kaydara FBX Binary  '+b'fixture'*100
        with patch('codex_blender.unity_sync.sync_once',return_value={'enabled':True}):
            value=mixamo.import_fbx(io.BytesIO(payload),'Walking.fbx','Walk forward')
        target=self.root/'animations/mixamo'/(value['id']+'.fbx')
        self.assertEqual(target.read_bytes(),payload)
        self.assertEqual(json.loads(target.with_suffix('.json').read_text())['name'],'Walk forward')
        with self.assertRaises(ValueError):mixamo.import_fbx(io.BytesIO(b'not an FBX'),'invalid.fbx')

    def test_only_verified_clips_fit_existing_objects_and_timeline(self):
        use=AnimationClipUse(object='actor',clip='a'*24,end=2)
        known=[{'id':'a'*24,'human_motion':True}]
        objects=[{'name':'actor','kind':'model','assembly_metadata':{}}]
        mixamo.validate_uses([use],objects,3,known=known)
        for change in ({'end':4},{'object':'unknown'},{'clip':'b'*24}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                mixamo.validate_uses([use.model_copy(update=change)],objects,3,known=known)
        with self.assertRaises(ValueError):mixamo.validate_uses([use,use],objects,3,known=known)
        objects[0]['assembly_metadata']={'rig_geometry':{'rig':{'bone':{}}}}
        with self.assertRaises(ValueError):mixamo.validate_uses([use],objects,3,known=known)

    def test_mapping_cannot_invent_bones_or_reuse_one_bone_for_two_roles(self):
        use=AnimationClipUse(object='actor',clip='a'*24,end=2,rig='rig',humanoid_bones={'Hips':'missing'})
        objects=[{'name':'actor','kind':'model','assembly_metadata':{'rig_geometry':{'rig':{'pelvis':{}}}}}]
        with self.assertRaises(ValueError):mixamo.validate_uses([use],objects,3,known=[{'id':'a'*24,'human_motion':True}])


if __name__=='__main__':unittest.main()
