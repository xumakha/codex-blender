from pathlib import Path
import tempfile
import unittest
from codex_blender.models import Object
from codex_blender.asset_preparation import PreparedRequirement, ComponentLink
from codex_blender.asset_generation import GeneratedAssembly, validate_generated
from codex_blender.asset_recovery import _retain_partial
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
