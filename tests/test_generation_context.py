import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from codex_blender.asset_generation import compact_generation_task, generation_context


class GenerationContextTests(unittest.TestCase):
    def test_timeout_compaction_preserves_named_recipes_transitive_inputs_and_feedback(self):
        parts = [{'path':'assembly.glb','assembly_recipe':'source.json',
                  'prepared_assembly':{'objects':[{'asset':'link.glb'}], 'rigs':[{'name':'arm'}]}},
                 {'path':'link.glb','prepared_assembly':{'objects':[{'asset':'tip.glb'}]}},
                 {'path':'tip.glb','attachment_points':['end']},
                 {'path':'retained.glb','attachment_points':['pivot']},
                 {'path':'extra.glb','description':'other','prepared_assembly':{'objects':[{'name':'part'}]}}]
        refs = [{'path':m['path'],'nodes':[{'name':'joint','bounds_z_up':[1,2]}]} for m in parts]
        task = {'requirement':{'objects':[{'asset':'retained.glb'}], 'missing':'Use source.json'},
                'repair_feedback':{'error':'hinge'},'models':parts,'reference_details':refs}
        before = json.dumps(task)
        reduced = compact_generation_task(task, retry=True)
        self.assertEqual(reduced['models'][:-1], parts[:-1])
        self.assertEqual(reduced['reference_details'][:-1], refs[:-1])
        self.assertNotIn('prepared_assembly', reduced['models'][-1])
        self.assertEqual(reduced['reference_details'][-1]['node_names'], ['joint'])
        self.assertEqual(reduced['repair_feedback'], task['repair_feedback'])
        self.assertEqual(json.dumps(task), before)

    def test_compact_recipe_round_trips_geometry_rig_and_motion_without_changing_library(self):
        import copy
        from codex_blender.asset_context import compact_model
        from codex_blender.models import Object, Rig
        objects = [Object(name='root', kind='empty'),
                   Object(name='part', kind='model', asset='part.glb', parent='root',
                          location=(1, 2, 3), asset_pivot=(.1, 0, 0), visible=False,
                          opacity=0, recolor='#ABCDEF', keyframes=[{'time':1, 'rotation':[0, 0, 30]}])]
        rig = Rig(name='rig', root='root', bones=[{'name':'hinge', 'head':[0, 0, 0],
                                                'tail':[0, 0, 1], 'objects':['part']}])
        model = dict(path='assembly.glb', prepared_assembly={
            'objects':[obj.model_dump(mode='json') for obj in objects],
            'rigs':[rig.model_dump(mode='json')]})
        before = copy.deepcopy(model)
        compact = compact_model(model)
        recipe = compact['prepared_assembly']
        self.assertEqual([Object.model_validate(obj) for obj in recipe['objects']], objects)
        self.assertEqual([Rig.model_validate(item) for item in recipe['rigs']], [rig])
        self.assertLess(len(json.dumps(compact)), len(json.dumps(model)) * .7)
        self.assertEqual(model, before)

    def test_large_library_retrieves_relevant_candidates_and_mesh_details(self):
        models=[{'path':f'character-{i}.glb','name':'Unrelated character',
                 'prepared_assembly':{'objects':['x'*20000]}} for i in range(500)]
        models += [{'path':'core-sphere.glb','name':'Core sphere'},
                   {'path':'food.glb','name':'Thực phẩm tươi và hỏng'}]
        requirement=SimpleNamespace(label='Bộ thực phẩm tươi và hỏng',missing='Tạo thực phẩm')
        def inspect(path,root):
            return {'path':path,'nodes':[{'name':'part','center':[0.123456789,0,0]}],
                    'metadata':{'preview':path+'.png','unneeded':'x'*1000000}}
        with patch('codex_blender.asset_generation.inspect_reference',side_effect=inspect) as read:
            compact,details=generation_context(requirement,models,None)
        self.assertLessEqual(len(compact),36)
        self.assertIn('food.glb',[m['path'] for m in compact])
        self.assertEqual(details[0]['path'],'food.glb')
        self.assertIn('core-sphere.glb',[d['path'] for d in details])
        self.assertLessEqual(read.call_count,12)
        self.assertLess(len(json.dumps({'models':compact,'details':details})),200000)
        self.assertEqual(details[0]['nodes'][0]['center'][0],0.12346)

    def test_retrieval_keeps_recipe_dependencies_and_removes_file_metadata(self):
        from codex_blender.asset_context import select_models
        models=[{'path':'chair.glb','name':'chair','bytes':999,'modified':123,
                 'prepared_assembly':{'objects':[{'asset':'leg.glb'}]}},
                {'path':'leg.glb','name':'leg'}, {'path':'other.glb','name':'other'}]
        chosen=select_models(models,'chair',limit=1)
        self.assertEqual({m['path'] for m in chosen},{'chair.glb','leg.glb'})
        self.assertNotIn('bytes',chosen[0]);self.assertNotIn('modified',chosen[0])

    def test_mesh_details_respect_budget(self):
        models=[{'path':f'food-{i}.glb','name':'Food'} for i in range(15)]
        with patch('codex_blender.asset_generation.inspect_reference',
                   side_effect=lambda path,root:dict(path=path,nodes=['x'*100000])):
            compact,details=generation_context(SimpleNamespace(label='food',missing='food'),models,None)
        self.assertEqual(len(compact),15)
        self.assertLessEqual(len(json.dumps(details)),300000)

    def test_corrupt_reference_does_not_block_healthy_library_models(self):
        import struct
        models=[{'path':'broken.glb','name':'Food'}, {'path':'healthy.glb','name':'Food'}]
        with patch('codex_blender.asset_generation.inspect_reference',
                   side_effect=[struct.error('truncated GLB'), {'path':'healthy.glb','nodes':[]}]):
            _,details=generation_context(SimpleNamespace(label='food',missing='food'),models,None)
        self.assertEqual([item['path'] for item in details],['healthy.glb'])

    def test_partial_repair_uses_authored_nodes_and_omits_unrelated_recipe_details(self):
        import copy
        from codex_blender.models import Object
        requirement = SimpleNamespace(label='Machine', missing='Split the existing panel',
            objects=[Object(name='panel',kind='model',asset='source.glb',asset_nodes=['panel*'])])
        models = [{'path':'source.glb','name':'Machine source'},
                  *[{'path':f'machine-{i}.glb','name':'Machine',
                     'prepared_assembly':{'objects':[{'name':'root','kind':'empty'}], 'rigs':[]}}
                    for i in range(20)]]
        before = copy.deepcopy(models)
        def detail(path, root):
            return {'path':path, 'nodes':[{'name':'panel_L'}, {'name':'panel_R'}, {'name':'unrelated'}],
                    'recipe':{'objects':['x'*200000]}}
        with patch('codex_blender.asset_generation.inspect_reference',side_effect=detail) as inspect:
            compact, details = generation_context(requirement,models,None)
        self.assertEqual([item['path'] for item in details], ['source.glb'])
        self.assertEqual([node['name'] for node in details[0]['nodes']], ['panel_L','panel_R'])
        self.assertNotIn('recipe', details[0])
        self.assertTrue(all('prepared_assembly' not in item for item in compact))
        self.assertTrue(any('recipe_summary' in item for item in compact))
        self.assertLess(len(json.dumps({'models':compact,'details':details})),20000)
        self.assertEqual(models,before)
        inspect.assert_called_once_with('source.glb',None)

    def test_candidate_recipe_is_not_duplicated_in_reference_details(self):
        recipe = {'objects':[{'name':'root','kind':'empty'}], 'rigs':[]}
        models = [{'path':'machine.glb','name':'Machine','prepared_assembly':recipe}]
        with patch('codex_blender.asset_generation.inspect_reference',
                   return_value={'path':'machine.glb','nodes':[],'recipe':recipe}):
            compact, details = generation_context(SimpleNamespace(label='Machine',missing='Add panel'),models,None)
        self.assertIn('prepared_assembly',compact[0])
        self.assertNotIn('recipe',details[0])


if __name__=='__main__':
    unittest.main()
