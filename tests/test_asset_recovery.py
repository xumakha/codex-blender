import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from codex_blender import asset_recovery as recovery, studio
from codex_blender.asset_generation import GeneratedAssembly, generate_missing
from codex_blender.asset_preparation import PreparedRequirement
from codex_blender.asset_manager import AssetManager
from codex_blender.asset_context import select_models
from codex_blender.asset_preparation import model_inventory
from codex_blender.library import catalog
from codex_blender.models import Object
from codex_blender.process_control import ProcessPaused, ProjectDeleted


def glb(path):
    data = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}]}).encode()
    data += b' '*(-len(data) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(data), len(data), b'JSON')+data)


class AssetRecoveryTests(unittest.TestCase):
    def test_generated_asset_is_named_and_registered_with_all_previews(self):
        self.requirement.label = '  Bình   nước rỗng  '
        before = (self.root/'reference.glb').read_bytes()

        def export(options, *args, **kwargs):
            self.exported(options)
            folder = Path(options['folder'])
            for name in ('preview-side.png', 'preview-top.png'):
                (folder/name).write_bytes((folder/'preview.png').read_bytes())
            (folder/'assembly.asset.json').write_text(json.dumps({
                'name': options['name'], 'description': 'Bình có miệng mở',
                'dimensions': [1, 1, 2], 'tags': ['auto-prepared', 'assembly']}), encoding='utf-8')

        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(Mock(return_value=self.original))
        output = self.state()['output']
        self.assertTrue(output.startswith('generated/auto-prepared/binh-nuoc-rong-'))
        entry = next(item for item in AssetManager(self.root).search('binh nuoc rong')
                     if item['source_file'] == output+'/assembly.glb')
        self.assertEqual(entry['name'], 'Bình nước rỗng')
        self.assertEqual(entry['category'], 'Prop')
        self.assertEqual(entry['role'], 'prop')
        self.assertEqual(entry['dimensions'], [1, 1, 2])
        self.assertIn('reusable', entry['tags'])
        self.assertEqual(len(entry['preview_images']), 3)
        self.assertTrue((self.root/entry['assembly_recipe']).is_file())
        self.assertEqual((self.root/'reference.glb').read_bytes(), before)
        visible = [item for item in catalog(self.root) if not item['internal']]
        self.assertFalse(any(item['kind'] == 'image' for item in visible))

    def test_other_video_can_select_saved_asset_without_another_blender_export(self):
        with patch.object(recovery, '_run_export', side_effect=self.exported):
            self.run_asset(Mock(return_value=self.original))
        source = self.state()['output']+'/assembly.glb'
        files = {path.relative_to(self.root): path.read_bytes()
                 for path in self.root.rglob('*') if path.is_file()}
        self.models = model_inventory(catalog(self.root), self.root)
        self.draft = self.draft.model_copy(update={'prompt':'Another story featuring a quill'})
        self.pid = studio.create_project(self.draft)['id']
        self.requirement = PreparedRequirement(id='pen', label='Bút lông trong câu chuyện mới',
            source=self.draft.prompt, role='prop', reason='Use the saved quill', missing='Find a suitable quill')
        chosen = GeneratedAssembly(description='Reuse the completed quill',
            objects=[Object(name='pen', kind='model', asset=source)])
        planner = Mock(return_value=chosen)
        with patch.object(recovery, '_run_export') as worker:
            self.run_asset(planner)
        worker.assert_not_called()
        planner.assert_called_once()
        self.assertEqual(self.requirement.missing, '')
        self.assertEqual(self.requirement.objects[0].asset, source)
        self.assertEqual(self.state()['library_sources'], [source])
        self.assertEqual(files, {path.relative_to(self.root): path.read_bytes()
                                for path in self.root.rglob('*') if path.is_file()})

    def test_library_shortcut_keeps_submesh_extraction_and_new_rigs_in_blender(self):
        from codex_blender.models import Rig
        design = GeneratedAssembly(description='New part selection', objects=[
            Object(name='body', kind='model', asset='reference.glb', asset_nodes=['arm'])])
        self.assertFalse(recovery._uses_existing_models(design, self.requirement, self.models, self.root))
        design.objects[0].asset_nodes = []
        design.rigs = [Rig(name='NewRig', root='body', bones=[
            {'name':'bend', 'head':[0,0,0], 'tail':[0,0,1], 'objects':['body']}])]
        self.assertFalse(recovery._uses_existing_models(design, self.requirement, self.models, self.root))

    def test_generation_context_retains_finished_recipes_in_candidate_list(self):
        self.context.stop()
        from codex_blender.asset_generation import generation_context
        recipe = {'objects':[Object(name='body',kind='model',asset='reference.glb').model_dump(mode='json')], 'rigs':[]}
        models = [{'path':'reference.glb', 'name':'Quill', 'assembly_recipe':'recipe.json',
                   'prepared_assembly':recipe}]
        with patch('codex_blender.asset_generation.inspect_reference', return_value={'path':'reference.glb'}):
            compact, _ = generation_context(self.requirement, models, self.root)
        saved = compact[0]['prepared_assembly']
        self.assertEqual([Object.model_validate(obj).model_dump(mode='json') for obj in saved['objects']],
                         recipe['objects'])
        self.assertEqual(saved['rigs'], recipe['rigs'])
        self.assertEqual(compact[0]['assembly_recipe'], 'recipe.json')

    def test_legacy_staged_export_keeps_its_path_and_pending_visual_review(self):
        from codex_blender.visual_validation import VisualReviewPending
        seed = recovery.hashlib.sha256(('asset-gen-v4-reuse'+self.pid+self.requirement.id+
            self.requirement.source+self.requirement.label+self.requirement.missing).encode()).hexdigest()[:16]
        token = 'legacyexport'
        work = studio.project_path(self.pid)/'asset-repairs'/seed
        (work/token).mkdir(parents=True)
        relative = 'generated/auto-prepared/'+seed+'-'+token
        staging = self.root/recovery.STAGING/seed/token
        self.exported({'folder':str(staging/relative)})
        design = GeneratedAssembly(description='Previously exported existing-model assembly',
            objects=[Object(name='body',kind='model',asset='reference.glb')])
        (work/token/'design.json').write_text(design.model_dump_json(),encoding='utf-8')
        (work/'state.json').write_text(json.dumps({
            'state':'exporting','active':token,'cycle_attempt':1}),encoding='utf-8')
        planner = Mock()
        with patch.object(recovery,'_run_export') as worker, \
             patch('codex_blender.visual_validation.inspect_frames',side_effect=VisualReviewPending('Pending')) as review:
            with self.assertRaises(VisualReviewPending):
                self.run_asset(planner)
        review.assert_called_once()
        worker.assert_not_called()
        planner.assert_not_called()
        self.assertTrue(self.requirement.missing)
        self.assertFalse((self.root/relative).exists())
        with patch.object(recovery,'_run_export') as worker:
            self.run_asset(planner)
        worker.assert_not_called()
        planner.assert_not_called()
        self.assertEqual(self.state()['output'],relative)
        self.assertTrue((self.root/relative/'assembly.glb').is_file())

    def test_validation_retry_keeps_visual_failure_and_images_for_next_repair(self):
        empty = GeneratedAssembly(description='Invalid empty retry',objects=[Object(name='empty',kind='empty')])
        planner = Mock(side_effect=[self.original,empty,self.fixed])
        with patch.object(recovery,'_run_export',side_effect=self.exported), \
             patch('codex_blender.visual_validation.inspect_frames',
                   side_effect=[ValueError('Visual review: the vessel needs a real open cavity'),None]):
            self.run_asset(planner)
        second = planner.call_args_list[1].args[4]['repair_feedback']
        third = planner.call_args_list[2].args[4]['repair_feedback']
        self.assertTrue(second['preview_images'])
        self.assertEqual(third['preview_images'],second['preview_images'])
        self.assertIn('real open cavity',third['unresolved_visual_error'])
        self.assertIn('hình học',third['error'])

    def test_partial_reuse_key_tracks_retained_geometry_pivots_rigs_and_links(self):
        from copy import deepcopy
        requirement=self.requirement.model_copy(deep=True)
        requirement.objects=[Object(name='base',kind='empty'),
                             Object(name='part',kind='model',asset='reference.glb',parent='base')]
        key=recovery._reuse_key(self.draft,requirement,self.root)
        for field,value in [('location',(0,0,2)),('asset_pivot',(0,.5,0))]:
            changed=requirement.model_copy(deep=True)
            setattr(changed.objects[1],field,value)
            self.assertNotEqual(recovery._reuse_key(self.draft,changed,self.root),key)
        from codex_blender.asset_preparation import ComponentLink
        changed=deepcopy(requirement)
        changed.required_links=[ComponentLink(child='part',parent='base')]
        self.assertNotEqual(recovery._reuse_key(self.draft,changed,self.root),key)
        from codex_blender.models import Rig
        changed=deepcopy(requirement)
        changed.rigs=[Rig(name='rig',root='base',bones=[{
            'name':'arm','head':[0,0,0],'tail':[0,0,1],'objects':['part']}])]
        self.assertNotEqual(recovery._reuse_key(self.draft,changed,self.root),key)
        with (self.root/'reference.glb').open('ab') as stream:
            stream.write(b'changed geometry')
        self.assertNotEqual(recovery._reuse_key(self.draft,requirement,self.root),key)

    def test_generation_context_keeps_partial_sources_and_named_recipe_dependencies(self):
        self.context.stop()
        from codex_blender.asset_generation import generation_context
        requirement=self.requirement.model_copy(deep=True)
        requirement.objects=[Object(name='old',kind='model',asset='retained.glb')]
        requirement.missing='Reuse recipes/rig.json and add a shaft'
        models=[{'path':name,'name':name} for name in ('retained.glb','part.glb','unrelated.glb')]
        models.append({'path':'rig.glb','name':'Rig','assembly_recipe':'recipes/rig.json',
                       'prepared_assembly':{'objects':[{'asset':'part.glb'}]}})
        with patch('codex_blender.asset_context.select_models',return_value=[models[2]]), \
             patch('codex_blender.asset_generation.inspect_reference',side_effect=lambda name,root:{'path':name}):
            compact,details=generation_context(requirement,models,self.root)
        self.assertTrue({'retained.glb','rig.glb','part.glb'}<={m['path'] for m in compact})
        self.assertTrue({'retained.glb','rig.glb','part.glb'}<={m['path'] for m in details})

    def setUp(self):
        from codex_blender.director import PreviewReview
        # These export/recovery fixtures are dummy PNGs; image gating has its
        # own evidence/repair tests and real Blender acceptance artifacts.
        self.enterContext(patch('codex_blender.visual_validation.inspect_frames',
                               return_value=PreviewReview(issues=[], warnings=[])))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)/'assets'
        self.root.mkdir()
        glb(self.root/'reference.glb')
        self.models = [{'path': 'reference.glb', 'name': 'Reference'}]
        self.data = Path(self.temp.name)/'data'
        self.settings = patch.object(studio, 'DATA', self.data)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.draft = studio.Draft(prompt='A quill', max_repair_attempts=2)
        self.pid = studio.create_project(self.draft)['id']
        studio.save_project(self.pid, state='planning')
        self.requirement = PreparedRequirement(id='quill', label='Quill', source='A quill', role='prop',
            reason='Missing feather', missing='Build feather')
        self.original = GeneratedAssembly(reference_assets=['reference.glb'], description='Original',
            objects=[{'name': 'body', 'kind': 'cube'}])
        self.fixed = self.original.model_copy(deep=True)
        self.fixed.objects[0].kind = 'sphere'
        self.context = patch('codex_blender.asset_generation.generation_context', return_value=(self.models, []))
        self.context.start()
        self.addCleanup(self.context.stop)

    def run_asset(self, planner):
        generate_missing(self.pid, self.draft, self.root, self.requirement, self.models, planner)

    def exported(self, options, *args, **kwargs):
        folder = Path(options['folder'])
        folder.mkdir(parents=True, exist_ok=True)
        glb(folder/'assembly.glb')
        (folder/'assembly.blend').write_bytes(b'BLENDER-v500'+b'\0'*16)
        (folder/'preview.png').write_bytes(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\x00IEND\xaeB`\x82')
        recipe = {'objects': [Object(name='body', kind='model', asset='reference.glb').model_dump(mode='json')], 'rigs': []}
        for name in ('assembly.json', 'result.json'):
            (folder/name).write_text(json.dumps(recipe), encoding='utf-8')

    def state(self):
        return json.loads(next((studio.project_path(self.pid)/'asset-repairs').glob('*/state.json')).read_text(encoding='utf-8'))

    def test_planner_timeout_retains_active_token_and_allows_other_assets(self):
        from codex_blender.director import PlannerTimedOut
        with self.assertRaisesRegex(recovery.AssetRepairExhausted,'deadline'):
            self.run_asset(Mock(side_effect=PlannerTimedOut('deadline')))
        state = self.state()
        self.assertEqual(state['state'],'blocked')
        self.assertTrue(state['active'])
        self.assertEqual(state['history'][-1]['attempt'],state['active'])
        with patch.object(recovery,'_run_export',side_effect=self.exported):
            planner = Mock(return_value=self.original)
            self.run_asset(planner)
        self.assertIn(state['active'],planner.call_args_list[0].args[6])
        self.assertEqual(self.state()['state'],'completed')

    def partial_arrow(self):
        from codex_blender.asset_preparation import ComponentLink
        from codex_blender.models import Rig
        self.requirement.objects = [
            Object(name='arrow', kind='empty', location=(1, 2, 3), rotation=(0, 0, 45)),
            Object(name='arrow_shaft', kind='model', asset='reference.glb', parent='arrow',
                   location=(0, 0, .4), scale=(.05, .05, .4))]
        self.requirement.required_links = [ComponentLink(child='arrow_shaft', parent='arrow')]
        self.requirement.rigs = [Rig(name='ArrowRig', root='arrow', bones=[
            {'name': 'shaft', 'head': [0, 0, 0], 'tail': [0, 0, 1], 'objects': ['arrow_shaft']}])]
        return self.requirement.model_dump(mode='json')

    def export_model_design(self, options, *args, **kwargs):
        self.exported(options)
        recipe = {key: options['design'][key] for key in ('objects', 'rigs')}
        for name in ('assembly.json', 'result.json'):
            (Path(options['folder'])/name).write_text(json.dumps(recipe), encoding='utf-8')

    def export_compiled_design(self, options, *args, **kwargs):
        from codex_blender.component_reuse import primitive_key, reuse_prototype
        self.exported(options)
        recipe={key:options['design'][key] for key in ('rigs','component_repairs')}
        recipe['objects']=[]
        for data in options['design']['objects']:
            key=primitive_key(data)
            if key:
                asset='generated/shared-geometry/'+key+'.glb'
                glb(Path(options['output_root'])/asset)
                data=reuse_prototype(data,asset)
            recipe['objects'].append(data)
        for name in ('assembly.json','result.json'):
            (Path(options['folder'])/name).write_text(json.dumps(recipe),encoding='utf-8')

    def test_failed_partial_repairs_automatically_construct_a_replacement(self):
        self.partial_arrow()
        before=(self.root/'reference.glb').read_bytes()
        replacement=self.requirement.objects[1].model_copy(update={'kind':'cube','asset':None})
        candidate=GeneratedAssembly(description='Replace the unsuitable source',objects=[replacement])
        planner=Mock(side_effect=lambda *args,**kwargs:candidate.model_copy(deep=True))
        with patch.object(recovery,'_run_export',side_effect=self.export_compiled_design) as export:
            self.run_asset(planner)
        self.assertEqual(planner.call_count,4)  # Three ordinary repairs, then reconstruction.
        self.assertIn('reconstruction',planner.call_args.args[4])
        self.assertTrue(self.state()['rebuild_phase'])
        self.assertEqual(self.state()['rebuild_limit'],5)
        self.assertEqual(self.state()['state'],'completed')
        self.assertEqual(self.requirement.missing,'')
        self.assertEqual((self.root/'reference.glb').read_bytes(),before)
        export.assert_called_once()

    def test_reconstruction_budget_survives_resume_after_persistent_interface_failure(self):
        self.partial_arrow()
        invalid=self.requirement.objects[1].model_copy(update={'parent':None})
        candidate=GeneratedAssembly(description='Invalid interface',objects=[invalid])
        planner=Mock(side_effect=lambda *args,**kwargs:candidate.model_copy(deep=True))
        with patch.object(recovery,'_run_export') as export:
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(planner)
            retry=Mock()
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(retry)
        self.assertEqual(planner.call_count,5)
        retry.assert_not_called()
        export.assert_not_called()
        self.assertEqual(self.state()['cycle_attempt'],5)
        self.assertTrue(self.state()['rebuild_phase'])

    def test_complete_staged_replacement_is_recovered_without_another_ai_call_or_export(self):
        self.partial_arrow()
        self.requirement.objects[1].asset_pivot=(0,0,.74)
        replacement=self.requirement.objects[1].model_copy(update={'kind':'cube','asset':None})
        candidate=GeneratedAssembly(description='Native replacement',objects=[replacement],
            component_repairs=[{'name':'arrow_shaft','source':self.requirement.missing}])
        self.draft.auto_repair=False
        with patch.object(recovery,'_run_export',side_effect=self.export_compiled_design), \
                patch.object(recovery,'_compiled_recipe_matches',return_value=False):
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(Mock(return_value=candidate))
        planner=Mock()
        with patch.object(recovery,'_run_export') as export:
            self.run_asset(planner)
        planner.assert_not_called()
        export.assert_not_called()
        self.assertEqual(self.state()['state'],'completed')
        self.assertEqual(len(self.state()['recovered_exports']),1)

    def test_generation_retains_omitted_partial_objects_rig_pivots_and_links(self):
        before = self.partial_arrow()
        addition = GeneratedAssembly(reference_assets=['reference.glb'], description='Missing part only',
            objects=[Object(name='feather', kind='model', asset='reference.glb', parent='arrow')])
        with patch.object(recovery, '_run_export', side_effect=self.export_model_design) as worker:
            self.run_asset(Mock(return_value=addition))
        result = self.requirement.model_dump(mode='json')
        actual = {obj['name']: obj for obj in result['objects']}
        for obj in before['objects']:
            self.assertEqual(actual[obj['name']], obj)
        self.assertEqual(result['rigs'], before['rigs'])
        self.assertEqual(result['required_links'], before['required_links'])
        self.assertIn('feather', actual)
        self.assertEqual(result['missing'], '')
        self.assertEqual(worker.call_count, 1)
        exported = worker.call_args.args[0]['design']
        self.assertEqual(len(exported['objects']), 3)
        self.assertEqual(exported['rigs'], before['rigs'])
        self.requirement = PreparedRequirement.model_validate(before)
        planner = Mock()
        with patch.object(recovery, '_run_export') as worker:
            self.run_asset(planner)
        planner.assert_not_called()
        worker.assert_not_called()
        self.assertEqual(self.requirement.model_dump(mode='json'), result)

    def test_changed_required_parent_is_repaired_before_export(self):
        self.partial_arrow()
        fixed = GeneratedAssembly(reference_assets=['reference.glb'], description='Complete arrow',
                                  objects=self.requirement.objects, rigs=self.requirement.rigs)
        broken = fixed.model_copy(deep=True)
        broken.objects[1].parent = None
        planner = Mock(side_effect=[broken, fixed])
        with patch.object(recovery, '_run_export', side_effect=self.export_model_design) as worker:
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 2)
        self.assertEqual(worker.call_count, 1)
        feedback = planner.call_args.args[4]['repair_feedback']['error']
        self.assertIn('arrow_shaft → arrow', feedback)
        self.assertEqual(self.requirement.objects[1].parent, 'arrow')

    def test_generation_cannot_move_existing_pivot(self):
        before = self.partial_arrow()
        design = GeneratedAssembly(reference_assets=['reference.glb'], description='Moved pivot',
            objects=[obj.model_copy(deep=True) for obj in self.requirement.objects],
            rigs=self.requirement.rigs)
        design.objects[0].location = (0, 0, 0)
        self.draft.auto_repair = False
        with patch.object(recovery, '_run_export') as worker:
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(Mock(return_value=design))
        worker.assert_not_called()
        self.assertEqual(self.requirement.model_dump(mode='json'), before)

    def test_export_that_drops_required_components_is_not_published(self):
        before = self.partial_arrow()
        self.draft.auto_repair = False
        with patch.object(recovery, '_run_export', side_effect=self.exported), \
             patch.object(recovery, '_publish') as publish:
            with self.assertRaisesRegex(recovery.AssetRepairExhausted, 'arrow_shaft → arrow'):
                self.run_asset(Mock(return_value=self.original))
        publish.assert_not_called()
        self.assertEqual(self.requirement.model_dump(mode='json'), before)
        self.assertEqual(self.state()['state'], 'failed')

    def test_cached_export_that_lost_required_links_is_skipped(self):
        with patch.object(recovery, '_run_export', side_effect=self.exported):
            self.run_asset(Mock(return_value=self.original))
        previous = self.state()['output']
        self.requirement.missing = 'Build feather'
        before = self.partial_arrow()
        design = GeneratedAssembly(reference_assets=['reference.glb'], description='Complete arrow',
                                  objects=self.requirement.objects, rigs=self.requirement.rigs)
        planner = Mock(return_value=design)
        with patch.object(recovery, '_reusable_folders', return_value=[previous]), \
             patch.object(recovery, '_run_export', side_effect=self.export_model_design) as worker:
            self.run_asset(planner)
        planner.assert_called_once()
        worker.assert_called_once()
        self.assertEqual(self.requirement.model_dump(mode='json')['objects'], before['objects'])
        self.assertEqual(self.requirement.model_dump(mode='json')['rigs'], before['rigs'])

    def test_blender_failure_is_sent_back_to_codex_then_pipeline_continues(self):
        planner = Mock(side_effect=[self.original, self.fixed])
        failed = recovery.AssetExportError('ValueError: empty mesh', 'Traceback\nValueError: empty mesh')
        calls = []
        def export(options, *args, **kwargs):
            calls.append(options)
            if len(calls) == 1:
                # Incomplete attempts must never become library models.
                glb(Path(options['folder'])/'partial-result.glb')
                raise failed
            self.exported(options)
        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 2)
        feedback = planner.call_args.args[4]['repair_feedback']
        self.assertIn('empty mesh', feedback['blender_log'])
        self.assertEqual(feedback['previous_design']['objects'][0]['kind'], 'cube')
        self.assertEqual(self.requirement.missing, '')
        self.assertEqual(self.state()['state'], 'completed')
        self.assertNotIn('partial-result.glb', ' '.join(a['path'] for a in catalog(self.root)))
        self.assertTrue((self.root/self.state()['output']/'assembly.glb').is_file())

    def test_repeated_bad_design_does_not_render_again_and_stops_at_limit(self):
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=recovery.AssetExportError('bad geometry')) as export:
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(planner)
        self.assertEqual(planner.call_count, 3)  # Initial + two permitted repairs.
        self.assertEqual(export.call_count, 1)
        self.assertEqual(self.state()['state'], 'failed')
        self.assertTrue(self.requirement.missing)
        self.assertFalse((self.root/'generated/auto-prepared').exists())

    def test_no_repairs_when_setting_is_disabled(self):
        self.draft.auto_repair = False
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=recovery.AssetExportError('bad geometry')):
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)

    def test_invalid_export_is_repaired_even_when_blender_returns_success(self):
        planner = Mock(side_effect=[self.original, self.fixed])
        calls = 0
        def export(options, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                Path(options['folder']).mkdir(parents=True)
            else:
                self.exported(options)
        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(planner)
        self.assertEqual(calls, 2)
        self.assertIn('preview', planner.call_args.args[4]['repair_feedback']['error'])

    def test_disk_full_stops_without_wasting_codex_repairs(self):
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=recovery.AssetExportError('disk full', blocked=True)):
            with self.assertRaisesRegex(RuntimeError, 'disk full'):
                self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        self.assertEqual(self.state()['state'], 'blocked')

    def test_gpu_failure_retries_cpu_without_another_planner_request(self):
        planner = Mock(return_value=self.original)
        calls = []
        def export(options, *args, **kwargs):
            calls.append(kwargs['force_cpu'])
            if not kwargs['force_cpu']:
                raise recovery.AssetExportError('GPU allocation failed', 'CUDA error: out of memory')
            self.exported(options)
        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(planner)
        self.assertEqual(calls, [False, True])
        self.assertEqual(planner.call_count, 1)

    def test_pause_after_export_resumes_from_saved_design_and_completed_files(self):
        planner = Mock(return_value=self.original)
        def export(options, *args, **kwargs):
            self.exported(options)
            studio.save_project(self.pid, pause_requested=True)
        with patch.object(recovery, '_run_export', side_effect=export) as worker:
            with self.assertRaises(ProcessPaused):
                self.run_asset(planner)
            studio.save_project(self.pid, pause_requested=False, state='planning')
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        self.assertEqual(worker.call_count, 1)
        self.assertEqual(self.state()['cycle_attempt'], 1)
        self.assertEqual(self.requirement.missing, '')

    def test_completed_asset_is_reused_without_generation_or_export(self):
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=self.exported):
            self.run_asset(planner)
        self.requirement.missing = 'Build feather'
        self.requirement.objects = []
        with patch.object(recovery, '_run_export') as worker:
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        worker.assert_not_called()
        self.assertEqual(self.requirement.missing, '')

    def test_completed_asset_is_saved_and_reused_by_another_video(self):
        requested = self.requirement.model_copy(deep=True)
        recipe = {'objects': [
            Object(name='root', kind='empty').model_dump(mode='json'),
            Object(name='feather', kind='model', asset='reference.glb', parent='root',
                   asset_pivot=(.1, 0, .2)).model_dump(mode='json')],
            'rigs': [{'name': 'FeatherRig', 'root': 'root', 'bones': [
                {'name': 'bend', 'head': [0, 0, 0], 'tail': [0, 0, 1], 'objects': ['feather']}]}]}

        def export(options, *args, **kwargs):
            self.exported(options)
            for name in ('assembly.json', 'result.json'):
                (Path(options['folder'])/name).write_text(json.dumps(recipe), encoding='utf-8')

        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(Mock(return_value=self.original))
        output = self.state()['output']
        registered = next(entry for entry in AssetManager(self.root).read()['assets']
                          if entry['source_file'] == output+'/assembly.glb')
        self.assertEqual(registered['name'], 'Quill')
        self.assertTrue(registered['reuse_key'])
        self.assertTrue(registered['reuse_sources'])
        self.assertEqual(registered['assembly_recipe'], output+'/assembly.json')
        inventory = model_inventory(catalog(self.root), self.root)
        selected = select_models(inventory, 'Quill', limit=1)
        assembly = next(item for item in selected if item['path'] == registered['source_file'])
        self.assertTrue(assembly['rigged'])
        self.assertEqual(assembly['prepared_assembly']['objects'][1]['asset_pivot'], [.1, 0, .2])

        first_pid = self.pid
        self.draft = self.draft.model_copy(update={'title': 'Next video', 'fps': 60, 'width': 1920,
                                                  'height': 1080, 'voice_mode': 'none'})
        self.pid = studio.create_project(self.draft)['id']
        self.assertNotEqual(self.pid, first_pid)
        requested.id = 'another_inventory_id'
        self.requirement = requested
        planner = Mock()
        with patch.object(recovery, '_run_export') as worker:
            self.run_asset(planner)
        planner.assert_not_called()
        worker.assert_not_called()
        self.assertEqual(self.requirement.missing, '')
        self.assertEqual(self.requirement.objects[1].asset_pivot, (.1, 0, .2))
        self.assertEqual(self.requirement.objects[1].parent, 'root')
        self.assertEqual(self.requirement.rigs[0].bones[0].objects, ['feather'])
        self.assertEqual(self.state()['output'], output)
        self.assertEqual(len(list((self.root/'generated/auto-prepared').iterdir())), 1)

    def test_changed_asset_files_are_not_reused_across_videos(self):
        requested = self.requirement.model_copy(deep=True)
        with patch.object(recovery, '_run_export', side_effect=self.exported):
            self.run_asset(Mock(return_value=self.original))
        output = self.state()['output']
        # The replacement is a valid GLB, but is no longer the validated source geometry.
        document = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'name': 'Changed', 'primitives': []}]}).encode()
        document += b' '*(-len(document) % 4)
        (self.root/'reference.glb').write_bytes(
            struct.pack('<4sIII4s', b'glTF', 2, 20+len(document), len(document), b'JSON')+document)
        self.pid = studio.create_project(self.draft)['id']
        self.requirement = requested
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=self.exported) as worker:
            self.run_asset(planner)
        planner.assert_called_once()
        worker.assert_called_once()
        self.assertNotEqual(self.state()['output'], output)
        self.assertTrue((self.root/output/'assembly.glb').is_file())

    def test_missing_or_invalid_completed_exports_are_not_reused_across_videos(self):
        requested = self.requirement.model_copy(deep=True)
        with patch.object(recovery, '_run_export', side_effect=self.exported):
            self.run_asset(Mock(return_value=self.original))
        output = self.state()['output']
        for name in ('assembly.blend', 'preview.png', 'assembly.glb', 'assembly.json', 'result.json'):
            with self.subTest(file=name):
                path = self.root/output/name
                saved = path.read_bytes()
                path.write_bytes(b'invalid')
                self.pid = studio.create_project(self.draft)['id']
                self.requirement = requested.model_copy(deep=True)
                # Stop at the planner to prove the corrupt library result was not accepted.
                with patch.object(recovery, '_run_export') as worker:
                    planner = Mock(side_effect=RuntimeError('Fresh generation required'))
                    with self.assertRaisesRegex(RuntimeError, 'Fresh generation required'):
                        self.run_asset(planner)
                planner.assert_called_once()
                worker.assert_not_called()
                path.write_bytes(saved)

    def test_reuse_signature_preserves_style_references_and_requested_articulation(self):
        key = recovery._reuse_key(self.draft, self.requirement, self.root)
        different_id = self.requirement.model_copy(update={'id': 'new_id', 'reason': 'Another explanation'})
        self.assertEqual(recovery._reuse_key(self.draft, different_id, self.root), key)
        for update in ({'missing': 'Build a rigid feather'}, {'source': 'A quill with moving barbs'}, {'count': 2}):
            with self.subTest(update=update):
                self.assertNotEqual(recovery._reuse_key(self.draft, self.requirement.model_copy(update=update), self.root), key)
        styled = self.draft.model_copy(update={'style': 'Metal sculpture'})
        self.assertNotEqual(recovery._reuse_key(styled, self.requirement, self.root), key)
        reference = self.root/'reference.png'
        reference.write_bytes(b'first image')
        draft = self.draft.model_copy(update={'references': ['reference.png']})
        first = recovery._reuse_key(draft, self.requirement, self.root)
        reference.write_bytes(b'changed image')
        self.assertNotEqual(recovery._reuse_key(draft, self.requirement, self.root), first)

    def test_invalid_rig_in_export_is_not_published(self):
        planner = Mock(return_value=self.original)
        def export(options, *args, **kwargs):
            self.exported(options)
            folder = Path(options['folder'])
            data = json.loads((folder/'result.json').read_text(encoding='utf-8'))
            data['objects'][0]['parent'] = 'missing_parent'
            for name in ('result.json', 'assembly.json'):
                (folder/name).write_text(json.dumps(data), encoding='utf-8')
        self.draft.auto_repair = False
        with patch.object(recovery, '_run_export', side_effect=export):
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(planner)
        self.assertFalse((self.root/'generated/auto-prepared').exists())

    def test_subprocess_feedback_uses_only_current_attempt_log(self):
        work = Path(self.temp.name)/'work'
        work.mkdir()
        (studio.project_path(self.pid)/'asset-generation.log').write_text('OLD OTHER ASSET ERROR', encoding='utf-8')
        options = {'root': str(self.root), 'folder': str(work/'out'), 'requirement': 'quill'}
        def failed(command, **kwargs):
            kwargs['stdout'].write('Traceback\nValueError: CURRENT ASSET ERROR\n')
            kwargs['stdout'].flush()
            raise subprocess.CalledProcessError(1, command)
        with patch.object(recovery, 'blender_command', return_value=['python']), \
             patch.object(recovery.subprocess, 'run', side_effect=failed):
            with self.assertRaises(recovery.AssetExportError) as failure:
                recovery._run_export(options, work, self.pid)
        self.assertIn('CURRENT ASSET ERROR', failure.exception.log)
        self.assertNotIn('OLD OTHER ASSET', failure.exception.log)
        self.assertIn('CURRENT ASSET ERROR', str(failure.exception))

    def test_subprocess_timeout_can_be_sent_to_repair(self):
        work = Path(self.temp.name)/'work'
        work.mkdir()
        options = {'root': str(self.root), 'folder': str(work/'out'), 'requirement': 'quill'}
        with patch.object(recovery, 'blender_command', return_value=['python']), \
             patch.object(recovery.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['python'], 600)):
            with self.assertRaises(recovery.AssetExportError) as failure:
                recovery._run_export(options, work, self.pid)
        self.assertFalse(failure.exception.blocked)

    def test_missing_result_manifest_is_a_repairable_export_error(self):
        def export(options, *args, **kwargs):
            self.exported(options)
            (Path(options['folder'])/'result.json').unlink()
        self.draft.auto_repair = False
        with patch.object(recovery, '_run_export', side_effect=export):
            with self.assertRaises(recovery.AssetRepairExhausted):
                self.run_asset(Mock(return_value=self.original))
        self.assertEqual(self.state()['state'], 'failed')

    def test_completed_export_survives_blender_shutdown_crash(self):
        def export(options, *args, **kwargs):
            self.exported(options)
            raise recovery.AssetExportError('Blender crashed on shutdown')
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        self.assertEqual(self.requirement.missing, '')

    def test_compressed_blend_export_is_accepted_without_regenerating_valid_asset(self):
        def export(options, *args, **kwargs):
            self.exported(options)
            (Path(options['folder'])/'assembly.blend').write_bytes(b'\x28\xb5\x2f\xfd'+b'\0'*32)
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=export):
            self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        self.assertEqual(self.requirement.missing, '')

    def test_deleting_project_during_export_never_starts_another_repair(self):
        planner = Mock(return_value=self.original)
        with patch.object(recovery, '_run_export', side_effect=ProjectDeleted('deleted')):
            with self.assertRaises(ProjectDeleted):
                self.run_asset(planner)
        self.assertEqual(planner.call_count, 1)
        self.assertEqual(self.state()['history'], [])


if __name__ == '__main__':
    unittest.main()
