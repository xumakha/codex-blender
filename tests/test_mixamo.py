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

    def test_directory_sync_once_reuses_content_and_preserves_source(self):
        source = self.root/'source'
        source.mkdir()
        payload = b'Kaydara FBX Binary  '+b'fixture'*100
        for name in ('Walk.fbx','WalkCopy.fbx'):
            (source/name).write_bytes(payload)
        with patch('codex_blender.unity_sync.sync_once',return_value={'enabled':True}) as sync:
            self.assertEqual(mixamo.import_directory(source)['added'], ['Walk.fbx'])
            sync.assert_called_once()
            self.assertEqual(mixamo.import_directory(source)['added'], [])
        self.assertEqual(len(list((self.root/'animations/mixamo').glob('*.fbx'))), 1)
        self.assertEqual((source/'Walk.fbx').read_bytes(), payload)

    def test_grip_needs_a_real_hand_and_independent_prop(self):
        bones = {b: {'head':[0,0,1], 'tail':[0,0,.9]} for b in mixamo.PROCEDURAL.values()}
        actor = {'name':'actor','kind':'model','assembly_metadata':{'rig_geometry':{'body':bones}}}
        prop = {'name':'box','kind':'model'}
        use = AnimationClipUse(object='actor',clip='a'*24,end=1,rig='body',
            humanoid_bones=mixamo.PROCEDURAL,grip={'prop':'box','hand':'LeftHand','handle':[0,0,1]})
        known = [{'id':use.clip,'human_motion':True}]
        mixamo.validate_uses([use],[actor,prop],2,known=known)
        with self.assertRaises(ValueError):
            mixamo.validate_uses([use],[actor],2,known=known)
        bones['hand_L'] = {}
        with self.assertRaises(ValueError):
            mixamo.validate_uses([use],[actor,prop],2,known=known)

    def test_review_excludes_only_the_sampled_proportions(self):
        self.enterContext(patch.object(config, 'DATA', self.root))
        bones = {b: {'head':[0,0,1]} for b in mixamo.PROCEDURAL.values()}
        actor = {'rig_geometry':{'body':bones},'rigs':{'body':list(bones)}}
        clip = {'id':'a'*24,'human_motion':True,'length':2,'name':'Bend'}
        path = mixamo.review_path(bones)
        path.parent.mkdir()
        path.write_text(json.dumps({'excluded':{clip['id']:'floor contact'}}))
        with patch.object(mixamo,'catalog',return_value={'clips':[clip]}):
            self.assertEqual(mixamo.planning_context({'hero':actor}), {})
            bones['head']['head'][2] = 1.2
            self.assertEqual(mixamo.planning_context({'hero':actor})['available_animation_clips'][0]['id'],clip['id'])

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
