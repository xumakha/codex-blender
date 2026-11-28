import json
import tempfile
import unittest
from pathlib import Path
from codex_blender.asset_manager import AssetManager,FIELDS
from codex_blender.object_builder import validate_blueprint,compile_description
from codex_blender.procedural_examples import examples
from codex_blender.procedural_library import blueprint,MECHANICAL,ARCHITECTURE,EFFECTS


class ProceduralTests(unittest.TestCase):
    def test_all_modules_are_valid_generic_blueprints(self):
        for group,names in [('mechanical',MECHANICAL),('architecture',ARCHITECTURE),('effects',EFFECTS)]:
            for name in names:
                with self.subTest(group=group,name=name):validate_blueprint(blueprint(group,name))
        self.assertEqual(len(examples()),5)
        for value in examples().values():validate_blueprint(value)

    def test_blueprint_rejects_cycles_and_missing_parents(self):
        for parts in [[{'name':'a','parent':'a'}],[{'name':'a','parent':'missing'}],[{'name':'a'},{'name':'a'}]]:
            with self.assertRaises(ValueError):validate_blueprint({'parts':parts})

    def test_registry_persistence_search_duplicate_and_path_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager=AssetManager(tmp);(Path(tmp)/'gear.glb').write_bytes(b'model')
            entry={key:None for key in FIELDS}
            entry.update(asset_id='gear',name='Bánh răng',category='mechanical',description='Reusable drive',tags=['gear'],
                source_file='gear.glb',dimensions=[1,1,1],version=1)
            manager.register(entry);manager.register(entry)
            self.assertEqual(len(AssetManager(tmp).search('banh rang')),1)
            self.assertEqual(len(manager.search(tags=['gear'],category='mechanical')),1)
            self.assertEqual(manager.search(category='effects'),[])
            with self.assertRaises(ValueError):manager.path('../escape')
            (Path(tmp)/'other.glb').write_bytes(b'model')
            with self.assertRaises(ValueError):manager.register({**entry,'source_file':'other.glb'})
            manager.register({**entry,'asset_id':'copy','source_file':'other.glb'})
            self.assertEqual(manager.detect_duplicates(),[['gear','copy']])

    def test_description_compiler_can_return_new_combinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=compile_description('An unfamiliar device',AssetManager(tmp),compiler=lambda task:{'name':'Novel','parts':[{'name':'body','kind':'sphere'}]})
            self.assertEqual(result['name'],'Novel')

    def test_blender_side_suffixes_are_valid_rig_bone_names(self):
        from codex_blender.models import Bone,Rig
        bone=Bone(name='upper_arm.L',head=[0,0,0],tail=[0,0,1])
        rig=Rig(name='Humanoid',root='root',bones=[bone])
        self.assertEqual(rig.bones[0].name,'upper_arm.L')
        with self.assertRaises(ValueError):Bone(name='../escape',head=[0,0,0],tail=[0,0,1])
