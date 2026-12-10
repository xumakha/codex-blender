import copy
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import director,studio,config
from codex_blender.asset_preparation import (AssetPreparation,model_inventory,fingerprint,validate_preparation,
    check_plan_assets,check_design_assets,check_scene_assets)
from codex_blender.library import catalog
from codex_blender.models import VideoPlan,ShotDesign,SceneSpec,Object

def write_glb(path):
    document=json.dumps({'asset':{'version':'2.0'},'meshes':[{'primitives':[]}]}).encode()
    document+=b' '*((-len(document))%4)
    path.write_bytes(struct.pack('<4sIII4s',b'glTF',2,20+len(document),len(document),b'JSON')+document)


def planner_result(value,validate,options):
    if options.get('on_response'):
        options['on_response'](value.model_dump_json())
    validate(value)
    return value


class AssetPreparationTests(unittest.TestCase):
    def test_completed_large_character_group_round_trips_with_all_parts_and_rigs(self):
        from codex_blender.models import Rig
        from codex_blender.asset_preparation import ComponentLink
        objects = [Object(name='vendors', kind='empty')]
        rigs, links = [], []
        for index in range(4):
            root = f'vendor_{index}'
            objects.append(Object(name=root, kind='empty', parent='vendors'))
            parts = [f'{root}_part_{part}' for part in range(38)]
            objects.extend(Object(name=name, kind='model', asset='core-cube.glb', parent=root)
                           for name in parts)
            rigs.append(Rig(name=f'{root}_rig', root=root, bones=[{
                'name': 'body', 'head': [0, 0, 0], 'tail': [0, 0, 1], 'objects': parts,
            }]))
            links.append(ComponentLink(child=root, parent='vendors'))
        requirement = self.prepared.requirements[0]
        # Completion/reuse merges parts into an existing requirement in memory.
        requirement.objects, requirement.rigs, requirement.required_links = objects, rigs, links
        self.assertEqual(len(objects), 157)
        validate_preparation(self.prepared, self.models, 'Gear drive', self.root)
        saved = self.prepared.model_dump_json()
        restored = AssetPreparation.model_validate_json(saved)
        validate_preparation(restored, self.models, 'Gear drive', self.root)
        self.assertEqual(restored.model_dump(mode='json'), self.prepared.model_dump(mode='json'))

    def test_prepared_assemblies_still_enforce_the_configured_expanded_object_budget(self):
        import os
        # Repetitions count toward the real render budget, including when the
        # compact recipe has far fewer than 150 entries.
        with patch.dict(os.environ, {'CODEX_BLENDER_OBJECT_BUDGET': '2'}):
            with self.assertRaisesRegex(ValueError, 'exceeds 2 objects'):
                validate_preparation(self.prepared, self.models, 'Gear drive', self.root)

    def test_partial_assembly_keeps_valid_geometry_but_still_blocks_preflight(self):
        from codex_blender.asset_preparation import preflight_assets
        requirement=self.prepared.requirements[0]
        requirement.missing='Add the missing drive shaft; retain the gear and housing.'
        requirement.count=20
        before=requirement.model_dump(mode='json')
        validate_preparation(self.prepared,self.models,'Gear drive',self.root)
        self.assertEqual(requirement.model_dump(mode='json'),before)
        with self.assertRaisesRegex(ValueError,'chưa hoàn tất'):
            preflight_assets(self.prepared,self.models,'Gear drive',self.root)
        from codex_blender.asset_preparation import ComponentLink
        requirement.required_links=[ComponentLink(child='gear',parent='absent')]
        with self.assertRaises(ValueError):
            validate_preparation(self.prepared,self.models,'Gear drive',self.root)

    def setUp(self):
        self.enterContext(patch('codex_blender.visual_validation.review_prepared_shot',
            side_effect=lambda pid,draft,root,plan,brief,design,*args: (design, [])))
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        for name in ('gear','core-cube','sofa'):write_glb(self.root/(name+'.glb'))
        self.models=model_inventory(catalog(self.root),self.root)
        self.prepared=AssetPreparation(requirements=[{'id':'drive','label':'Drive','source':'Gear drive','role':'prop',
            'reason':'Gear meshes and core blocks assemble a gearbox',
            'objects':[{'name':'gear','kind':'model','asset':'gear.glb'},
                       {'name':'housing','kind':'model','asset':'core-cube.glb','repeat':{'count':2,'offset':[1,0,0]}}]}])
        self.plan=VideoPlan(title='Drive',duration=2,style='Library',shots=[{'title':'Drive','start':0,'end':2,
            'setting':'Gear drive','actions':['Rotate gear'],
            'elements':[{'id':'drive','label':'Drive','source':'Gear drive','role':'prop','appearance':'Gear drive',
                'construction':'asset','requirement_id':'drive','asset_paths':['gear.glb','core-cube.glb']}]}])
        self.design=ShotDesign(ground=False,objects=[{'name':'gear','kind':'model','asset':'gear.glb','keyframes':[{'time':2,'rotation':[0,360,0]}]},
            {'name':'housing','kind':'model','asset':'core-cube.glb','repeat':{'count':2,'offset':[1,0,0]}}],
            element_bindings=[{'element_id':'drive','objects':['gear','housing']}])

    def test_existing_core_blocks_can_assemble_a_missing_finished_object(self):
        validate_preparation(self.prepared,self.models,'Gear drive',self.root)
        check_plan_assets(self.plan,self.prepared)
        check_design_assets(self.plan.shots[0],self.design,self.prepared,self.root)

    def test_carried_object_keeps_separate_asset_ownership_under_vehicle_parent(self):
        from codex_blender.planning import check_elements
        cargo=type(self.prepared.requirements[0])(
            id='cargo',label='Cargo',source='Gear drive',role='prop',reason='Carried load',
            objects=[Object(name='cargo',kind='model',asset='sofa.glb')])
        self.prepared.requirements.append(cargo)
        element=self.plan.shots[0].elements[0].model_copy(deep=True)
        element.id='cargo';element.requirement_id='cargo';element.asset_paths=['sofa.glb']
        self.plan.shots[0].elements.append(element)
        self.design.objects.append(Object(name='vehicle',kind='empty'))
        for obj in self.design.objects:
            if obj.name!='vehicle':obj.parent='vehicle'
        self.design.objects.append(Object(name='load',kind='model',asset='sofa.glb',parent='vehicle'))
        self.design.element_bindings[0].objects=['vehicle']
        from codex_blender.models import ElementBinding
        self.design.element_bindings.append(ElementBinding(element_id='cargo',objects=['load']))
        check_elements(self.plan.shots[0],self.design)
        check_design_assets(self.plan.shots[0],self.design,self.prepared,self.root)
        # A load binding cannot be used to disguise a genuinely absent vehicle part.
        self.design.objects=[obj for obj in self.design.objects if obj.name!='housing']
        with self.assertRaisesRegex(ValueError,'liên kết asset'):
            check_design_assets(self.plan.shots[0],self.design,self.prepared,self.root)

    def test_preflight_checks_all_shots_and_rejects_missing_or_broken_models(self):
        from codex_blender.asset_preparation import preflight_assets
        report=preflight_assets(self.prepared,self.models,'Gear drive',self.root,self.plan)
        self.assertTrue(report['ready'])
        self.assertEqual(report['shots'][0]['requirements'],['drive'])
        self.assertEqual(report['requirements'][0]['model_instances']['core-cube.glb'],2)
        (self.root/'gear.glb').write_bytes(b'broken')
        with self.assertRaises(ValueError):
            preflight_assets(self.prepared,self.models,'Gear drive',self.root,self.plan)
        self.prepared.requirements[0].objects=[]
        self.prepared.requirements[0].missing='Needs a wheel'
        with self.assertRaisesRegex(ValueError,'chưa hoàn tất'):
            preflight_assets(self.prepared,self.models,'Gear drive',self.root,self.plan)

    def test_explicitly_binding_same_model_to_two_elements_is_still_rejected(self):
        from codex_blender.geometry import element_ownership
        from codex_blender.models import ElementBinding
        bindings=[ElementBinding(element_id='one',objects=['gear']),
                  ElementBinding(element_id='two',objects=['gear'])]
        with self.assertRaisesRegex(ValueError,'multiple elements'):
            element_ownership([o.model_dump(mode='json') for o in self.design.objects],bindings)

    def test_compact_screenplay_resolves_paths_locally_and_rejects_unknown_ids(self):
        data=self.plan.model_dump(mode='json')
        for shot in data['shots']:
            for element in shot['elements']:
                element.pop('asset_paths');element.pop('rigged')
        compact=director.ScreenplayPlan.model_validate(data)
        self.assertNotIn('asset_paths',director.ScreenplayElement.model_fields)
        resolved=director.complete_screenplay(compact,self.prepared)
        check_plan_assets(resolved,self.prepared)
        self.assertEqual(set(resolved.shots[0].elements[0].asset_paths),{'gear.glb','core-cube.glb'})
        compact.shots[0].elements[0].requirement_id='unknown'
        with self.assertRaisesRegex(ValueError,'Unknown prepared'):
            director.complete_screenplay(compact,self.prepared)

    def test_saved_assets_survive_library_growth_but_are_revalidated(self):
        data={**self.prepared.model_dump(mode='json'),'source_signature':'same',
              'policy':director.POLICY_VERSION,'ready':True,'library_fingerprint':'old'}
        (self.root/'asset-preparation.json').write_text(json.dumps(data),encoding='utf-8')
        load=lambda key: director.saved_preparation(self.root,key,self.models,'Gear drive',self.root)
        self.assertEqual(load('same'),self.prepared)
        self.assertIsNone(load('changed-prompt'))
        (self.root/'gear.glb').write_bytes(b'broken')
        self.assertIsNone(load('same'))

    def test_partial_preparation_reuses_completed_requirements(self):
        partial=self.prepared.model_copy(deep=True)
        partial.requirements.append(type(partial.requirements[0])(
            id='missing',label='Missing',source='Gear drive',role='prop',
            reason='Needs articulation',missing='Needs a moving part'))
        data={**partial.model_dump(mode='json'),'source_signature':'same',
              'policy':director.POLICY_VERSION,'ready':False}
        (self.root/'asset-preparation.json').write_text(json.dumps(data),encoding='utf-8')
        self.assertIsNone(director.saved_preparation(self.root,'same',self.models,'Gear drive',self.root))
        loaded=director.saved_preparation(self.root,'same',self.models,'Gear drive',self.root,allow_partial=True)
        self.assertEqual(loaded,partial)
        self.assertFalse(loaded.requirements[0].missing)

    def test_every_library_model_is_available_beyond_old_200_limit(self):
        assets=[{'path':'gear.glb','kind':'model','name':f'Asset {i}','tags':[]} for i in range(260)]
        assets.append({'path':'sofa.glb','kind':'image','name':'Not a model'})
        inventory=model_inventory(assets,self.root)
        self.assertEqual(len(inventory),260);self.assertEqual(inventory[-1]['name'],'Asset 259')
        changed=copy.deepcopy(inventory);changed[-1]['modified']=123
        self.assertNotEqual(fingerprint(inventory),fingerprint(changed))

    def test_new_library_asset_is_discovered_without_rebuilding_or_restart(self):
        from codex_blender.asset_context import select_models
        before=model_inventory(catalog(self.root),self.root)
        self.assertNotIn('new-telescope.glb',{m['path'] for m in before})
        write_glb(self.root/'new-telescope.glb')
        (self.root/'new-telescope.asset.json').write_text(json.dumps({
            'name':'New telescope','tags':['astronomy'],'description':'New reusable telescope'}),encoding='utf-8')
        after=model_inventory(catalog(self.root),self.root)
        selected=select_models(after,'astronomy telescope',limit=1)
        self.assertIn('new-telescope.glb',{m['path'] for m in selected})
        self.assertNotEqual(fingerprint(before),fingerprint(after))

    def test_unprepared_unrelated_asset_is_rejected_in_shot(self):
        self.design.objects[0].asset='sofa.glb'
        with self.assertRaisesRegex(ValueError,'chưa được chuẩn bị'):check_design_assets(self.plan.shots[0],self.design,self.prepared,self.root)

    def test_unprepared_setting_and_silently_dropped_requirement_are_rejected(self):
        self.plan.shots[0].elements[0].requirement_id='unknown'
        with self.assertRaisesRegex(ValueError,'chuẩn bị'):check_plan_assets(self.plan,self.prepared)
        self.plan.shots[0].elements=[]
        with self.assertRaisesRegex(ValueError,'bỏ sót'):check_plan_assets(self.plan,self.prepared)

    def test_preparation_rejects_new_primitives_and_broken_files(self):
        self.prepared.requirements[0].objects[0].kind='cube'
        with self.assertRaisesRegex(ValueError,'không tự sinh'):validate_preparation(self.prepared,self.models,'Gear drive',self.root)
        self.prepared.requirements[0].objects[0].kind='model'
        (self.root/'gear.glb').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'GLB không hợp lệ'):validate_preparation(self.prepared,self.models,'Gear drive',self.root)

    def test_shot_cannot_drop_prepared_component_counts(self):
        self.design.objects[1].repeat=None
        with self.assertRaisesRegex(ValueError,'thiếu số lượng'):check_design_assets(self.plan.shots[0],self.design,self.prepared,self.root)

    def test_final_render_guard_rejects_native_geometry_and_missing_asset(self):
        with self.assertRaisesRegex(ValueError,'không tự sinh'):check_scene_assets(SceneSpec(ground=False,objects=[{'name':'fake','kind':'cube'}]),self.root)
        scene=SceneSpec(ground=False,objects=[{'name':'real','kind':'model','asset':'gear.glb'}])
        check_scene_assets(scene,self.root)
        (self.root/'gear.glb').unlink()
        with self.assertRaises(ValueError):check_scene_assets(scene,self.root)

    def test_assembly_uses_group_repetitions_and_keeps_scale(self):
        req=self.prepared.requirements[0];req.count=3
        req.objects=[Object(name='Group',kind='empty',repeat={'count':3,'offset':[1,0,0]}),
                     Object(name='Gear',kind='model',asset='gear.glb',parent='Group')]
        validate_preparation(self.prepared,self.models,'Gear drive',self.root)
        self.prepared.requirements[0].objects[0].scale=(1,2,1)
        validate_preparation(self.prepared,self.models,'Gear drive',self.root)
        self.prepared.requirements[0].objects[0].scale=(-1,2,1)
        with self.assertRaisesRegex(ValueError,'tỷ lệ'):validate_preparation(self.prepared,self.models,'Gear drive',self.root)

    def test_missing_asset_triggers_generation_before_screenplay_and_reports_export_failure(self):
        data=self.root/'data';pid='a'*32;path=data/'projects'/pid;path.mkdir(parents=True)
        draft=studio.Draft(prompt='A dragon')
        (path/'project.json').write_text(json.dumps({'id':pid,'draft':draft.model_dump(mode='json'),'state':'planning'}))
        missing=AssetPreparation(requirements=[{'id':'dragon','label':'Dragon','source':'A dragon','role':'prop',
            'reason':'Cannot assemble the required detailed skin','missing':'Chưa có bộ phận phù hợp'}])
        def fake_planner(pid,draft,root,model,task,instructions,stage,validate,**kwargs):
            self.assertIn(stage,('assets','assets-audit'));self.assertEqual(len(task['models']),3)
            value=missing if stage=='assets' else model()
            return planner_result(value,validate,kwargs)
        with patch.object(studio,'DATA',data),patch.object(director,'call_planner',side_effect=fake_planner) as planner, \
             patch('codex_blender.fonts.ensure_font',return_value='font.ttf'),patch.object(studio,'render_project') as render, \
             patch('codex_blender.asset_generation.generate_missing',side_effect=RuntimeError('Export failed')) as generate:
            studio.plan_scene(pid,draft,self.root,auto_render=True)
        saved=json.loads((path/'project.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['state'],'error');self.assertFalse(saved['asset_preparation']['ready'])
        self.assertIn('Dragon',saved['error']);self.assertFalse((path/'screenplay.json').exists())
        self.assertEqual(planner.call_count,2);render.assert_not_called()
        generate.assert_called_once()
        self.assertEqual(saved['asset_preparation']['generation_state'],'failed')

    def test_style_and_manual_preferences_do_not_restrict_future_selection(self):
        from codex_blender.planning import signature
        first=studio.Draft(prompt='Gear drive',style='Old clay preset',selected_assets=['sofa.glb'])
        second=studio.Draft(prompt='Gear drive')
        self.assertEqual(signature(first),signature(second))

    def test_exhausted_asset_does_not_discard_other_completed_assets(self):
        from codex_blender.asset_recovery import AssetRepairExhausted
        draft=studio.Draft(prompt='A dragon and grass')
        with patch.object(studio,'DATA',self.root/'data'):
            project=studio.create_project(draft)
            pending=AssetPreparation(requirements=[
                {'id':name,'label':name,'source':name,'role':'prop','reason':'Missing part',
                 'missing':'Build missing geometry'} for name in ('dragon','grass')])
            def planner(pid,draft,root,model,task,instructions,stage,validate,**kwargs):
                self.assertIn(stage,('assets','assets-audit'))
                value=pending if stage=='assets' else model()
                return planner_result(value,validate,kwargs)
            seen=[]
            def generate(pid,draft,root,requirement,*args):
                seen.append(requirement.id)
                if requirement.id=='dragon':raise AssetRepairExhausted('Dragon failed after repairs')
                requirement.objects=[Object(name='grass',kind='model',asset='gear.glb')]
                requirement.missing=''
            with patch.object(director,'call_planner',side_effect=planner), \
                 patch('codex_blender.fonts.ensure_font',return_value='font.ttf'), \
                 patch('codex_blender.asset_generation.generate_missing',side_effect=generate):
                studio.plan_scene(project['id'],draft,self.root)
            saved=studio.read_project(project['id'])
            self.assertEqual(seen,['dragon','grass'])
            self.assertEqual(saved['state'],'error')
            self.assertFalse(saved['asset_preparation']['ready'])
            self.assertEqual(saved['asset_preparation']['requirements'][1]['missing'],'')
            self.assertEqual(saved['asset_preparation']['requirements'][1]['objects'][0]['asset'],'gear.glb')
            self.assertIn('Dragon failed',saved['error'])
            self.assertFalse((studio.project_path(project['id'])/'screenplay.json').exists())

    def test_direct_auto_workflow_cannot_bypass_asset_preparation(self):
        draft=studio.Draft(prompt='Gear drive',generation_workflow='direct')
        with patch.object(director,'plan_project') as prepared, \
             patch.object(director,'plan_direct_project') as direct:
            studio.plan_scene('d'*32,draft,self.root,auto_render=True)
        prepared.assert_called_once_with('d'*32,draft,self.root,True,'video')
        direct.assert_not_called()

    def test_audit_finds_omitted_asset_and_blocks_screenplay_until_generated(self):
        data=self.root/'data';pid='e'*32;path=data/'projects'/pid;path.mkdir(parents=True)
        draft=studio.Draft(prompt='Gear drive and grass')
        (path/'project.json').write_text(json.dumps({'id':pid,'draft':draft.model_dump(mode='json'),'state':'planning'}))
        stages=[]
        def planner(pid,draft,root,model,task,instructions,stage,validate,**kwargs):
            stages.append(stage)
            value=self.prepared.model_copy(deep=True)
            if stage=='assets-audit':
                self.assertEqual([row['id'] for row in task['retained_requirements']],['drive'])
                value=model(additions=[type(value.requirements[0])(
                    id='grass',label='Grass',source='grass',role='setting',
                    reason='Required ground cover',missing='Prepare missing grass')])
            elif stage=='assets-expanded':
                unresolved=task['unresolved_requirements']
                self.assertEqual([row['requirement']['id'] for row in unresolved],['grass'])
                value=model(fixes=[{'token':row['token'],'requirement':row['requirement']}
                                   for row in unresolved])
            return planner_result(value,validate,kwargs)
        with patch.object(studio,'DATA',data),patch.object(director,'call_planner',side_effect=planner), \
             patch('codex_blender.fonts.ensure_font',return_value='font.ttf'), \
             patch('codex_blender.asset_generation.generate_missing') as generate, \
             patch.object(studio,'render_project') as render:
            studio.plan_scene(pid,draft,self.root,auto_render=True)
        self.assertEqual(stages,['assets','assets-audit','assets-expanded'])
        generate.assert_called_once()
        render.assert_not_called()
        saved=json.loads((path/'project.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['state'],'error')
        self.assertFalse(saved['asset_preparation']['ready'])
        self.assertFalse((path/'screenplay.json').exists())

    def test_missing_candidates_expand_search_before_generation(self):
        data=self.root/'data';pid='c'*32;path=data/'projects'/pid;path.mkdir(parents=True)
        draft=studio.Draft(prompt='Gear drive')
        (path/'project.json').write_text(json.dumps({'id':pid,'draft':draft.model_dump(mode='json'),'state':'planning'}))
        missing=AssetPreparation(requirements=[{'id':'drive','label':'Drive','source':'Gear drive',
            'role':'prop','reason':'Needs articulation','missing':'Moving part'}])
        stages=[]
        def planner(pid,draft,root,model,task,instructions,stage,validate,**kwargs):
            stages.append(stage)
            self.assertEqual(len(task['models']),1 if stage=='assets' else 3)
            value=missing if stage=='assets' else model()
            if stage=='assets-expanded':
                unresolved=task['unresolved_requirements']
                self.assertEqual(len(unresolved),1)
                self.assertEqual(type(missing.requirements[0]).model_validate(unresolved[0]['requirement']),
                                 missing.requirements[0])
                value=model(fixes=[{'token':unresolved[0]['token'],'requirement':unresolved[0]['requirement']}])
            return planner_result(value,validate,kwargs)
        def generate(*args):
            self.assertEqual(stages,['assets','assets-expanded','assets-audit'])
            raise RuntimeError('Stop before Blender')
        with patch.object(studio,'DATA',data),patch.object(director,'call_planner',side_effect=planner), \
             patch('codex_blender.inventory_planning.select_models',return_value=[self.models[0]]), \
             patch('codex_blender.fonts.ensure_font',return_value='font.ttf'), \
             patch('codex_blender.asset_generation.generate_missing',side_effect=generate):
            studio.plan_scene(pid,draft,self.root)
        self.assertEqual(stages,['assets','assets-expanded','assets-audit'])
        saved=json.loads((path/'asset-preparation.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['generation_state'],'failed')

    def test_generation_is_completed_before_screenplay_and_prepared_components_are_used(self):
        data=self.root/'data';pid='b'*32;path=data/'projects'/pid;path.mkdir(parents=True)
        draft=studio.Draft(prompt='Gear drive')
        (self.root/'font.ttf').write_bytes(b'test font')
        (path/'project.json').write_text(json.dumps({'id':pid,'draft':draft.model_dump(mode='json'),'state':'planning'}))
        pending=AssetPreparation(requirements=[{'id':'drive','label':'Drive','source':'Gear drive','role':'prop',
            'reason':'Need a custom housing variant','missing':'Generate housing and gear'}])
        stages=[]
        def planner(pid,draft,root,model,task,instructions,stage,validate,**kwargs):
            stages.append(stage)
            if stage.startswith('screenplay'):
                from tests.screenplay_fixtures import screenplay_result
                return screenplay_result(self.plan,draft,task,stage,validate,kwargs)
            value=pending if stage=='assets' else model() if stage=='assets-audit' else self.design
            if stage=='shot-01':
                preflight=json.loads((path/'asset-preflight.json').read_text(encoding='utf-8'))
                self.assertEqual(preflight['stage'],'all_shots')
                self.assertTrue(preflight['ready'])
                self.assertEqual(len(preflight['shots']),1)
            return planner_result(value,validate,kwargs)
        def generate(pid,draft,root,requirement,models,planner):
            stages.append('generate')
            requirement.objects=self.prepared.requirements[0].objects
            requirement.missing=''
        with patch.object(studio,'DATA',data),patch.object(director,'call_planner',side_effect=planner), \
             patch('codex_blender.fonts.ensure_font',return_value='font.ttf'),patch('codex_blender.fonts.supports_vietnamese',return_value=True), \
             patch('codex_blender.director.validate_assets'),patch('codex_blender.asset_generation.generate_missing',side_effect=generate):
            self.design.bindings=[{'action_index':0,'objects':['gear'],'start':0,'end':2,'elements':['drive']}]
            self.design=ShotDesign.model_validate(self.design.model_dump())
            studio.plan_scene(pid,draft,self.root)
        saved=json.loads((path/'project.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['state'],'ready',saved.get('error'))
        self.assertEqual(stages,['assets','assets-audit','generate','screenplay-outline','screenplay-scenes-scene_01','shot-01'])
        self.assertTrue(saved['asset_preparation']['ready'])

    def test_generated_materials_and_native_details_are_authorized_with_library_references(self):
        from codex_blender.asset_generation import GeneratedAssembly,validate_generated
        design=GeneratedAssembly(reference_assets=['core-cube.glb'],description='Cyan ice and extra snow cap',ground=False,
            objects=[{'name':'Ice','kind':'model','asset':'core-cube.glb','recolor':'#55CCFF','transmission':.95,'scale':[1,2,1]},
                     {'name':'Snow','kind':'cone','color':'#FFFFFF'}])
        validate_generated(design,self.models,self.root)
        design.reference_assets=['invented.glb']
        with self.assertRaisesRegex(ValueError,'thực sự có'):validate_generated(design,self.models,self.root)

    def test_nonvisual_rules_are_not_reported_as_missing_physical_assets(self):
        value=AssetPreparation(requirements=[{'id':'camera','label':'Camera hold','source':'Camera fixed',
            'role':'graphic','reason':'Camera constraint'}])
        with self.assertRaisesRegex(ValueError,'constraints'):validate_preparation(value,self.models,'Camera fixed',self.root)

    def test_recipe_components_are_inferred_from_catalog_not_reference_list(self):
        from codex_blender.asset_generation import GeneratedAssembly,validate_generated
        design=GeneratedAssembly(reference_assets=['core-cube.glb'],description='Reuse catalog component',ground=False,
            objects=[{'name':'Gear','kind':'model','asset':'gear.glb'}])
        validate_generated(design,self.models,self.root)
        self.assertEqual(design.reference_assets,['core-cube.glb','gear.glb'])
        validate_generated(design,self.models,self.root)
        self.assertEqual(len(design.reference_assets),2)
        design.objects[0].asset='invented.glb'
        with self.assertRaisesRegex(ValueError,'invented.glb'):
            validate_generated(design,self.models,self.root)

    def test_large_recipe_can_list_more_than_forty_components(self):
        from codex_blender.asset_generation import GeneratedAssembly
        value=GeneratedAssembly(reference_assets=[f'part-{i}.glb' for i in range(65)],description='Large recipe',objects=[{'name':'part','kind':'cube'}])
        self.assertEqual(len(value.reference_assets),65)

    def test_direct_scene_import_does_not_bypass_asset_preparation(self):
        scene=SceneSpec(prompt='Gear drive',ground=False,objects=[{'name':'Gear','kind':'model','asset':'gear.glb'}])
        with patch.object(studio,'DATA',self.root/'data'):
            project=studio.create_project(studio.Draft(prompt='Gear drive',scene=scene))
            with patch.object(studio,'start_plan',return_value={'state':'planning'}) as prepare,patch.object(studio,'submit') as submit:
                result=studio.render_project(project['id'],'preview')
            prepare.assert_called_once_with(project['id'],auto_render=True,render_mode='preview')
            submit.assert_not_called();self.assertEqual(result['state'],'planning')

if __name__=='__main__':unittest.main()
