from pathlib import Path
import tempfile
import unittest
import json
from codex_blender.models import Object
from codex_blender.asset_preparation import PreparedRequirement, ComponentLink
from codex_blender.asset_generation import GeneratedAssembly, validate_generated
from codex_blender.asset_recovery import _retain_partial
from codex_blender import asset_recovery as recovery
from codex_blender.component_reuse import primitive_key, reuse_prototype
from tests.test_asset_recovery import glb


class ComponentRepairsTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        glb(self.root/'source.glb')
        self.models=[{'path':'source.glb'}]
        self.requirement=PreparedRequirement(id='vessel',label='Vessel',source='A container',
            role='prop',reason='Must hold contents',missing='Replace the solid wall with an open cavity.',
            objects=[Object(name='root',kind='empty'),
                     Object(name='body',kind='model',asset='source.glb',parent='root'),
                     Object(name='handle',kind='model',asset='source.glb',parent='root')],
            required_links=[ComponentLink(child='body',parent='root')])

    def design(self):
        objects=[obj.model_dump(mode='json') for obj in self.requirement.objects]
        objects[1].update(kind='empty',asset=None)
        objects.append({'name':'new_wall','kind':'mesh','parent':'body','location':[0,0,0],
                        'mesh':{'revolve':{'profile':[[0,0],[1,0],[1,2],[.9,2],[.9,.1],[0,.1]]}}})
        return GeneratedAssembly(objects=objects,reference_assets=['source.glb'],description='Open cavity',
            component_repairs=[{'name':'body','source':self.requirement.missing}])

    def test_defective_geometry_can_change_under_stable_pivot_and_other_parts(self):
        design=self.design()
        _retain_partial(self.requirement,design,self.models,self.root)
        self.assertEqual(design.objects[1].kind,'empty')
        self.assertEqual(design.objects[2],self.requirement.objects[2])
        self.assertEqual(design.objects[1].location,self.requirement.objects[1].location)

    def test_scoped_repair_cannot_move_pivot_change_other_part_or_invent_authority(self):
        for defect in ('pivot','unrelated','quote','link'):
            design=self.design()
            if defect=='pivot':design.objects[1].location=(1,2,3)
            if defect=='unrelated':design.objects[2].scale=(2,2,2)
            if defect=='quote':design.component_repairs[0].source='Invented permission'
            if defect=='link':design.objects[1].parent=None
            with self.subTest(defect=defect),self.assertRaises(ValueError):
                _retain_partial(self.requirement,design,self.models,self.root)

    def test_empty_catalog_allows_original_geometry_without_registered_reference(self):
        design=GeneratedAssembly(objects=[{'name':'novel','kind':'mesh',
            'mesh':{'vertices':[[0,0,0],[1,0,0],[0,1,1]],'faces':[[0,1,2]]}}],
            reference_assets=[],description='Original unfamiliar form')
        validate_generated(design,[],self.root)

    def baked_replacement(self):
        self.requirement.objects[1].asset_pivot=(0,0,.74)
        design=GeneratedAssembly(objects=[obj.model_copy(deep=True) for obj in self.requirement.objects],
            reference_assets=['source.glb'],description='A new component under the existing pivot',
            component_repairs=[{'name':'body','source':self.requirement.missing}])
        design.objects[1]=design.objects[1].model_copy(update={'kind':'cube','asset':None})
        _retain_partial(self.requirement,design,self.models,self.root)
        folder=self.root/'generated/auto-prepared/replacement'
        folder.mkdir(parents=True)
        glb(folder/'assembly.glb')
        (folder/'assembly.blend').write_bytes(b'BLENDER-v500'+b'\0'*16)
        (folder/'preview.png').write_bytes(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\x00IEND\xaeB`\x82')
        recipe={'objects':[],'rigs':[], 'component_repairs':[r.model_dump(mode='json') for r in design.component_repairs]}
        for obj in design.objects:
            data=obj.model_dump(mode='json')
            if primitive_key(data):
                asset='generated/shared-geometry/'+primitive_key(data)+'.glb'
                glb(self.root/asset)
                data=reuse_prototype(data,asset)
            recipe['objects'].append(data)
        recovery._record_source_design(folder,design)
        self.write_recipe(folder,recipe)
        return folder,design,recipe

    def write_recipe(self,folder,recipe):
        for name in ('assembly.json','result.json'):
            (folder/name).write_text(json.dumps(recipe),encoding='utf-8')

    def test_exported_replacement_accepts_only_the_exact_compiler_pivot_rebase(self):
        folder,design,recipe=self.baked_replacement()
        objects,_=recovery._recipe(folder,self.root,self.models,1,requirement=self.requirement)
        self.assertEqual(objects[1].asset_pivot,(0,0,0))
        self.assertEqual(design.objects[1].asset_pivot,(0,0,.74))
        for field,value in (('location',[2,0,0]),('scale',[2,2,2]),('asset_pivot',[0,0,.5])):
            original=recipe['objects'][1][field]
            recipe['objects'][1][field]=value
            self.write_recipe(folder,recipe)
            with self.subTest(field=field),self.assertRaises(ValueError):
                recovery._recipe(folder,self.root,self.models,1,requirement=self.requirement)
            recipe['objects'][1][field]=original

    def test_source_design_cannot_authorize_an_unrelated_pivot_move(self):
        folder,design,recipe=self.baked_replacement()
        design.objects[1].location=(2,0,0)
        (folder/'source-design.json').write_text(design.model_dump_json(),encoding='utf-8')
        recipe['objects'][1]['location']=[2,0,0]
        self.write_recipe(folder,recipe)
        with self.assertRaises(ValueError):
            recovery._recipe(folder,self.root,self.models,1,requirement=self.requirement)

    def test_only_declared_component_can_change_visibility_for_a_required_state(self):
        design=self.design()
        design.objects[1].opacity=0
        _retain_partial(self.requirement,design,self.models,self.root)
        design.objects[2].opacity=0
        with self.assertRaises(ValueError):
            _retain_partial(self.requirement,design,self.models,self.root)
