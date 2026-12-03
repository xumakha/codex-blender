import json
from pathlib import Path
import tempfile
import unittest

from codex_blender.library import asset_slug, catalog


class LibraryComponentTests(unittest.TestCase):
    def test_generated_names_are_readable_portable_and_safe(self):
        self.assertEqual(asset_slug('  Bình nước & đòn gánh!  '), 'binh-nuoc-don-ganh')
        self.assertEqual(asset_slug('../../Tháp nước : mới?'), 'thap-nuoc-moi')
        self.assertEqual(asset_slug('💧'), 'asset')
        self.assertLessEqual(len(asset_slug('Bình nước '*100)), 60)

    def test_additional_generated_previews_belong_to_the_model_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('assembly.glb', 'preview.png', 'preview-side.png', 'preview-top.png', 'detail.png', 'reference.png'):
                (root/name).write_bytes(b'fixture')
            meta={'preview':'preview.png', 'preview_images':['preview.png', 'detail.png']}
            (root/'assembly.asset.json').write_text(json.dumps(meta),encoding='utf-8')
            items={item['path']:item for item in catalog(root)}
            for name in ('preview.png', 'preview-side.png', 'preview-top.png', 'detail.png'):
                self.assertTrue(items[name]['internal'])
            self.assertFalse(items['reference.png']['internal'])

    def test_matching_finished_assembly_is_retrieved_before_its_parts(self):
        from codex_blender.asset_context import select_models
        models=[{'path':'a-part.glb','name':'Bình nước','internal':True},
                {'path':'z-assembly.glb','name':'Bình nước',
                 'prepared_assembly':{'objects':[{'asset':'a-part.glb'}],'rigs':[]}},
                {'path':'another.glb','name':'Wheel','prepared_assembly':{'objects':[],'rigs':[]}}]
        selected=select_models(models,'binh nuoc',limit=1)
        self.assertEqual(selected[0]['path'],'z-assembly.glb')
        self.assertIn('a-part.glb',{model['path'] for model in selected})
        self.assertNotIn('another.glb',{model['path'] for model in selected})

    def test_components_stay_available_but_only_assembly_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,meta in [('assembly',{'preview':'preview.png'}),
                              ('arm',{'component_of':'assembly.glb','preview':'preview.png'}),
                              ('hand',{'component_of':'assembly.glb','preview':'preview.png'}),
                              ('orphan',{'component_of':'missing.glb'})]:
                (root/(name+'.glb')).write_bytes(b'fixture')
                (root/(name+'.asset.json')).write_text(json.dumps(meta),encoding='utf-8')
            (root/'preview.png').write_bytes(b'preview')
            (root/'reference.png').write_bytes(b'user image')
            items={item['path']:item for item in catalog(root)}
            self.assertEqual(len(items),6)
            self.assertTrue(items['arm.glb']['internal'])
            self.assertTrue(items['hand.glb']['internal'])
            self.assertTrue(items['preview.png']['internal'])
            self.assertFalse(items['assembly.glb']['internal'])
            self.assertFalse(items['reference.png']['internal'])
            self.assertFalse(items['orphan.glb']['internal'])


if __name__=='__main__':
    unittest.main()
