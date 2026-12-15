"""Inventory recovery keeps independent, validated assemblies durable."""
import copy
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import director, studio
from codex_blender.asset_preparation import AssetPreparation, POLICY_VERSION, model_inventory
from codex_blender.library import catalog
from codex_blender.planning import signature


def write_glb(path):
    document = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}]}).encode()
    document += b' ' * (-len(document) % 4)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20 + len(document), len(document), b'JSON') + document)


class FakePlanner:
    """Match call_planner's raw-response hook, including schema failures."""

    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def __call__(self, pid, draft, root, model, task, instructions, stage,
                 validate=None, *, on_response=None, **kwargs):
        self.calls.append({'stage': stage, 'schema': model.__name__, 'task': copy.deepcopy(task)})
        response = self.responder(stage, model, task)
        raw = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
        if on_response is not None:
            on_response(raw)
        value = model.model_validate_json(raw)
        if validate is not None:
            validate(value)
        return value


class InventoryPlanningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.root = self.folder / 'assets'
        self.root.mkdir()
        for name in ('gear', 'core-cube', 'sofa'):
            write_glb(self.root / (name + '.glb'))
        self.models = model_inventory(catalog(self.root), self.root)
        self.draft = studio.Draft(prompt='A gear drive, a left block, a right block and a telescope')
        self.data = self.folder / 'data'
        self.pid = 'a' * 32
        self.path = self.data / 'projects' / self.pid
        self.path.mkdir(parents=True)
        (self.path / 'project.json').write_text(json.dumps({
            'id': self.pid, 'draft': self.draft.model_dump(mode='json'), 'state': 'planning',
        }), encoding='utf-8')
        self.addCleanup(patch.stopall)
        patch.object(studio, 'DATA', self.data).start()

        self.good = self.requirement('drive', 'gear drive', 'gear.glb')
        self.good['objects'] = [
            {'name': 'drive_root', 'kind': 'empty', 'location': [0, 0, 0]},
            {'name': 'gear', 'kind': 'model', 'asset': 'gear.glb', 'parent': 'drive_root',
             'location': [0.25, 0, 0.5], 'rotation': [0, 0, 90]},
        ]
        self.good['rigs'] = [{'name': 'DriveRig', 'root': 'drive_root', 'bones': [
            {'name': 'shaft', 'head': [0, 0, 0], 'tail': [0, 0, 1], 'objects': ['gear']},
        ]}]
        self.good = AssetPreparation(requirements=[self.good]).model_dump(mode='json')['requirements'][0]

    def requirement(self, identifier, source, asset='core-cube.glb', *, missing=''):
        row = {'id': identifier, 'label': identifier.title(), 'source': source, 'role': 'prop',
               'reason': 'Reuse an existing compatible library assembly.'}
        if missing:
            row.update(objects=[], missing=missing)
        else:
            row['objects'] = [{'name': identifier + '_part', 'kind': 'model', 'asset': asset}]
        return row

    def prepare(self, planner, models=None):
        from codex_blender.inventory_planning import prepare_inventory
        return prepare_inventory(self.pid, self.draft, self.root,
                                 self.models if models is None else models, signature(self.draft), planner)

    def empty_audit(self):
        return {'additions': [], 'issues': [], 'constraints': []}

    def assert_compact_retained(self, task, expected):
        retained = task['retained_requirements']
        self.assertEqual({row['id'] for row in retained}, set(expected))
        for row in retained:
            self.assertNotIn('objects', row)
            for rig in row.get('rigs', []):
                self.assertTrue(all(isinstance(bone, str) for bone in rig.get('bones', [])))
                self.assertNotIn('keyframes', rig)
        self.assertNotIn('prepared_requirements', task)

    def test_schema_invalid_initial_row_repairs_only_that_row_and_retains_rig(self):
        invalid = self.requirement('left', 'left block')
        invalid['count'] = 0
        fixed = self.requirement('left', 'left block')

        def respond(stage, model, task):
            if stage == 'assets':
                self.assertIs(model, AssetPreparation)
                return {'requirements': [copy.deepcopy(self.good), invalid], 'constraints': []}
            if stage == 'assets-audit':
                self.assertEqual(model.__name__, 'InventoryAudit')
                return self.empty_audit()
            self.assertEqual(model.__name__, 'InventoryPatch')
            self.assert_compact_retained(task, {'drive'})
            rejected = task['invalid_requirements']
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0]['requirement'], invalid)
            self.assertTrue(rejected[0]['error'])
            return {'fixes': [{'token': rejected[0]['token'], 'requirement': fixed, 'constraint': ''}]}

        planner = FakePlanner(respond)
        result = self.prepare(planner)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
        self.assertEqual([row.id for row in result.requirements], ['drive', 'left'])
        self.assertEqual(sum(call['stage'] == 'assets' for call in planner.calls), 1)
        self.assertTrue((self.path / 'inventory-state.json').is_file())

    def test_missing_repair_merges_valid_partial_rig_and_links_instead_of_deadlocking(self):
        partial=copy.deepcopy(self.good)
        partial['missing']='Add a shaft without replacing the valid drive.'
        partial['required_links']=[{'child':'gear','parent':'drive_root'}]
        for retain_root in (False, True):
            with self.subTest(retain_root=retain_root):
                (self.path/'inventory-state.json').unlink(missing_ok=True)
                calls=[]
                def respond(stage,model,task):
                    calls.append(stage)
                    if stage=='assets':
                        return {'requirements':[partial],'constraints':[]}
                    if stage=='assets-audit':
                        return self.empty_audit()
                    # Legacy responses omit all or some existing components.
                    fixed=copy.deepcopy(partial)
                    fixed.update(objects=partial['objects'][:1] if retain_root else [],
                                 rigs=[],required_links=[])
                    return {'fixes':[{'token':'r0001','requirement':fixed}]}
                result=self.prepare(FakePlanner(respond),models=self.models*2)
                self.assertEqual(result.requirements[0].model_dump(mode='json'),partial)
                self.assertNotIn('assets-repair',calls)
                self.assertEqual(calls.count('assets-expanded'),1)
                # Pause/reopen keeps partial recipes without replaying planner work.
                def no_planner(*args,**kwargs):
                    self.fail('Validated inventory must survive resume')
                resumed=self.prepare(no_planner,models=self.models*2)
                self.assertEqual(resumed.model_dump(),result.model_dump())


    def test_partial_fixes_survive_interruption_and_resume_without_initial_or_audit_replay(self):
        left = self.requirement('left', 'left block')
        right = self.requirement('right', 'right block')
        fixed_left = copy.deepcopy(left)
        fixed_left['objects'][0]['location'] = [3, 0, 1]
        repair_calls = 0

        def interrupted(stage, model, task):
            nonlocal repair_calls
            if stage == 'assets':
                return {'requirements': [self.good, left, right], 'constraints': []}
            if stage == 'assets-audit':
                return {'additions': [], 'issues': [
                    {'id': 'left', 'reason': 'Left block needs its specified position.'},
                    {'id': 'right', 'reason': 'Right block needs its specified position.'},
                ], 'constraints': []}
            repair_calls += 1
            if repair_calls > 1:
                raise director.PlannerInterrupted('Simulated interruption after one durable fix')
            rejected = task['invalid_requirements']
            target = next(row for row in rejected if row['requirement']['id'] == 'left')
            return {'fixes': [{'token': target['token'], 'requirement': fixed_left, 'constraint': ''}]}

        with self.assertRaisesRegex(director.PlannerInterrupted, 'Simulated interruption'):
            self.prepare(FakePlanner(interrupted))
        self.assertTrue((self.path / 'inventory-state.json').is_file())

        def resumed(stage, model, task):
            self.assertNotIn(stage, ('assets', 'assets-audit'))
            self.assertEqual(model.__name__, 'InventoryPatch')
            self.assert_compact_retained(task, {'drive', 'left'})
            rejected = task['invalid_requirements']
            self.assertEqual([row['requirement']['id'] for row in rejected], ['right'])
            return {'fixes': [{'token': rejected[0]['token'], 'requirement': right, 'constraint': ''}]}

        planner = FakePlanner(resumed)
        result = self.prepare(planner)
        by_id = {row.id: row for row in result.requirements}
        self.assertEqual(by_id['drive'].model_dump(mode='json'), self.good)
        self.assertEqual(tuple(by_id['left'].objects[0].location), (3, 0, 1))
        self.assertEqual(len(planner.calls), 1)

    def test_semantic_fix_of_complete_character_is_merged_as_a_delta(self):
        # Benchmark regression: "add pupils" returned only the eyes and replaced the whole girl.
        girl = {'id': 'girl', 'label': 'Girl', 'source': 'telescope', 'role': 'character',
                'reason': 'Reuse a complete character.', 'objects': [
                    {'name': 'inventor', 'kind': 'empty', 'location': [0, 0, 0]}] + [
                    {'name': part, 'kind': 'model', 'asset': 'core-cube.glb', 'parent': 'inventor',
                     'location': [0, 0, z]} for part, z in (('legs', .3), ('torso', .8), ('arms', .9), ('head', 1.3))]}
        eyes = [{'name': 'eye_' + side, 'kind': 'model', 'asset': 'gear.glb', 'parent': 'inventor',
                 'location': [x, -.2, 1.35], 'scale': [.03, .01, .03]} for side, x in (('L', .08), ('R', -.08))]

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good, girl], 'constraints': []}
            if stage == 'assets-audit':
                return {'additions': [], 'issues': [{'id': 'girl', 'reason': 'Pupils must look at the cup.'}],
                        'constraints': []}
            target = task['invalid_requirements'][0]
            # The planner restates the root empty, so the eyes alone pass validation.
            fixed = {**girl, 'objects': [copy.deepcopy(girl['objects'][0])] + copy.deepcopy(eyes)}
            return {'fixes': [{'token': target['token'], 'requirement': fixed, 'constraint': ''}]}

        result = self.prepare(FakePlanner(respond))
        girl_row = next(row for row in result.requirements if row.id == 'girl')
        self.assertEqual({obj.name for obj in girl_row.objects},
                         {'inventor', 'legs', 'torso', 'arms', 'head', 'eye_L', 'eye_R'})

    def test_count_repair_keeping_links_on_omitted_parts_is_merged_as_a_delta(self):
        # Ship-lock regression: one tree group (2 trees) needed 6. The fix restated the root,
        # added two groups and kept trunk -> tree, but omitted the unchanged trunk itself.
        trees = {'id': 'trees', 'label': 'Trees', 'source': 'telescope', 'role': 'setting', 'count': 6,
                 'reason': 'Shared trunks.', 'objects': [
                     {'name': 'tree', 'kind': 'empty', 'repeat': {'count': 2, 'offset': [3, 0, 0]}},
                     {'name': 'trunk', 'kind': 'model', 'asset': 'core-cube.glb', 'parent': 'tree',
                      'location': [0, 0, .8]}],
                 'required_links': [{'child': 'trunk', 'parent': 'tree'}]}
        added = [{'name': 'tree', 'kind': 'empty', 'repeat': {'count': 2, 'offset': [3, 0, 0]}}]
        for group in ('east', 'west'):
            added += [{'name': group, 'kind': 'empty', 'location': [0, 9 if group == 'east' else -9, 0],
                       'repeat': {'count': 2, 'offset': [3, 0, 0]}},
                      {'name': group + '_trunk', 'kind': 'model', 'asset': 'core-cube.glb', 'parent': group,
                       'location': [0, 0, .8]}]

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good, trees], 'constraints': []}
            if stage == 'assets-audit':
                return self.empty_audit()
            target = task['invalid_requirements'][0]
            fixed = {**trees, 'objects': copy.deepcopy(added), 'required_links': trees['required_links'] + [
                {'child': g + '_trunk', 'parent': g} for g in ('east', 'west')]}
            return {'fixes': [{'token': target['token'], 'requirement': fixed, 'constraint': ''}]}

        result = self.prepare(FakePlanner(respond))
        row = next(r for r in result.requirements if r.id == 'trees')
        self.assertEqual({o.name: o.parent for o in row.objects},
                         {'tree': None, 'trunk': 'tree', 'east': None, 'east_trunk': 'east',
                          'west': None, 'west_trunk': 'west'})

    def test_repair_may_reparent_the_child_of_a_broken_required_link(self):
        # Benchmark case 4 (both arms): the door was declared hinged but left unparented; a full
        # fix was refused for changing 'parent', and door-only deltas then had no hinge.
        door = {'id': 'door', 'label': 'Door', 'source': 'telescope', 'role': 'prop',
                'reason': 'Hinged door.', 'missing': 'Add a pulley for the cable.',
                'objects': [{'name': 'cable', 'kind': 'model', 'asset': 'core-cube.glb'},
                            {'name': 'leaf', 'kind': 'model', 'asset': 'core-cube.glb', 'location': [.4, 0, 1]},
                            {'name': 'hinge', 'kind': 'model', 'asset': 'gear.glb', 'location': [0, 0, 1]}],
                'required_links': [{'child': 'leaf', 'parent': 'hinge'}]}
        hinged_leaf = {'name': 'leaf', 'kind': 'model', 'asset': 'core-cube.glb', 'parent': 'hinge',
                       'location': [.4, 0, 0]}
        for label, objects in (('full', [door['objects'][0], hinged_leaf, door['objects'][2]]),
                               ('delta', [hinged_leaf])):
            with self.subTest(label):
                (self.path / 'inventory-state.json').unlink(missing_ok=True)
                (self.path / 'asset-preparation.json').unlink(missing_ok=True)

                def respond(stage, model, task):
                    if stage == 'assets':
                        return {'requirements': [self.good, door], 'constraints': []}
                    if stage == 'assets-audit':
                        return self.empty_audit()
                    target = task['invalid_requirements'][0]
                    fixed = {**door, 'objects': copy.deepcopy(objects)}
                    return {'fixes': [{'token': target['token'], 'requirement': fixed, 'constraint': ''}]}

                result = self.prepare(FakePlanner(respond))
                row = next(r for r in result.requirements if r.id == 'door')
                self.assertEqual({o.name: o.parent for o in row.objects},
                                 {'cable': None, 'leaf': 'hinge', 'hinge': None})

    def test_legacy_saved_preparation_salvages_good_rows_when_one_row_is_broken(self):
        invalid = self.requirement('left', 'left block')
        invalid['objects'][0]['asset'] = 'no-longer-present.glb'
        legacy = {'policy': POLICY_VERSION, 'source_signature': signature(self.draft),
                  'library_fingerprint': 'previous-library', 'ready': True,
                  'requirements': [self.good, invalid], 'constraints': ['Keep the camera still.']}
        (self.path / 'asset-preparation.json').write_text(json.dumps(legacy), encoding='utf-8')

        def respond(stage, model, task):
            self.assertNotEqual(stage, 'assets')
            if stage == 'assets-audit':
                return self.empty_audit()
            self.assertEqual(model.__name__, 'InventoryPatch')
            self.assert_compact_retained(task, {'drive'})
            rejected = task['invalid_requirements']
            self.assertEqual([row['requirement']['id'] for row in rejected], ['left'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': self.requirement('left', 'left block'), 'constraint': ''}]}

        result = self.prepare(FakePlanner(respond))
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
        self.assertIn('Keep the camera still.', result.constraints)

    def test_audit_additions_extend_inventory_without_rewriting_completed_assembly(self):
        addition = self.requirement('left', 'left block')

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good], 'constraints': []}
            self.assertEqual(stage, 'assets-audit')
            self.assertEqual(model.__name__, 'InventoryAudit')
            self.assert_compact_retained(task, {'drive'})
            return {'additions': [addition], 'issues': [], 'constraints': ['Keep the camera still.']}

        planner = FakePlanner(respond)
        result = self.prepare(planner)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
        self.assertEqual([row.id for row in result.requirements], ['drive', 'left'])
        self.assertIn('Keep the camera still.', result.constraints)

        resumed = FakePlanner(lambda *args: self.fail('A completed inventory and audit must be reused.'))
        self.assertEqual(self.prepare(resumed), result)
        self.assertEqual(resumed.calls, [])

    def test_library_growth_refreshes_lookup_only_for_unresolved_requirement(self):
        missing = self.requirement('telescope', 'telescope', missing='Need a telescope model.')

        def initial(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good, missing], 'constraints': []}
            if stage == 'assets-audit':
                return self.empty_audit()
            self.assertEqual(stage, 'assets-expanded')
            rejected = task['unresolved_requirements']
            return {'fixes': [{'token': row['token'], 'requirement': row['requirement'], 'constraint': ''}
                              for row in rejected]}

        self.prepare(FakePlanner(initial))
        write_glb(self.root / 'new-telescope.glb')
        (self.root / 'new-telescope.asset.json').write_text(json.dumps({
            'name': 'New telescope', 'tags': ['telescope'], 'description': 'A new reusable telescope',
        }), encoding='utf-8')
        grown = model_inventory(catalog(self.root), self.root)

        def expanded(stage, model, task):
            self.assertEqual(stage, 'assets-expanded')
            self.assertEqual(model.__name__, 'InventoryPatch')
            self.assert_compact_retained(task, {'drive'})
            rejected = task['unresolved_requirements']
            self.assertEqual([row['requirement']['id'] for row in rejected], ['telescope'])
            self.assertIn('new-telescope.glb', {row['path'] for row in task['models']})
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': self.requirement('telescope', 'telescope', 'new-telescope.glb'),
                               'constraint': ''}]}

        planner = FakePlanner(expanded)
        result = self.prepare(planner, grown)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
        self.assertEqual(result.requirements[1].objects[0].asset, 'new-telescope.glb')
        self.assertEqual(len(planner.calls), 1)

    def test_expanded_lookup_retries_only_omitted_unresolved_rows(self):
        missing=[self.requirement('left','left block',missing='Need a left block.'),
                 self.requirement('telescope','telescope',missing='Need a telescope.')]
        searched=[]
        def respond(stage, model, task):
            if stage=='assets':
                return {'requirements':[self.good,*missing],'constraints':[]}
            if stage=='assets-audit':
                return self.empty_audit()
            self.assertEqual(stage,'assets-expanded')
            pending=task['unresolved_requirements']
            searched.append([item['requirement']['id'] for item in pending])
            supplied=pending[:1] if len(searched)==1 else pending
            return {'fixes':[{'token':item['token'],'requirement':item['requirement'],
                              'constraint':''} for item in supplied],'constraints':[]}
        with patch('codex_blender.inventory_planning.select_models',return_value=[self.models[0]]):
            result=self.prepare(FakePlanner(respond))
        self.assertEqual(searched,[['left','telescope'],['telescope']])
        self.assertEqual(result.requirements[0].model_dump(mode='json'),self.good)

    def test_patch_cannot_replace_a_retained_requirement_by_using_its_token(self):
        invalid = self.requirement('left', 'left block')
        invalid['count'] = 0
        repairs = 0

        def respond(stage, model, task):
            nonlocal repairs
            if stage == 'assets':
                return {'requirements': [self.good, invalid], 'constraints': []}
            if stage == 'assets-audit':
                return self.empty_audit()
            repairs += 1
            self.assert_compact_retained(task, {'drive'})
            if repairs == 1:
                saved = json.loads((self.path / 'inventory-state.json').read_text(encoding='utf-8'))
                retained_token = next(entry['token'] for entry in saved['entries']
                                      if entry['value']['id'] == 'drive')
                replacement = copy.deepcopy(self.good)
                replacement['objects'][1]['asset'] = 'sofa.glb'
                return {'fixes': [{'token': retained_token, 'requirement': replacement, 'constraint': ''}]}
            rejected = task['invalid_requirements']
            self.assertEqual([row['requirement']['id'] for row in rejected], ['left'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': self.requirement('left', 'left block'), 'constraint': ''}]}

        result = self.prepare(FakePlanner(respond))
        self.assertEqual(repairs, 2)
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)

    def test_repair_of_bad_asset_preserves_otherwise_valid_identity_fields(self):
        for field, replacement in (('id', 'renamed'), ('label', 'Renamed block'), ('source', 'right block')):
            with self.subTest(field=field):
                (self.path / 'inventory-state.json').unlink(missing_ok=True)
                invalid = self.requirement('left', 'left block', 'no-longer-present.glb')
                fixed = self.requirement('left', 'left block')
                renamed = copy.deepcopy(fixed)
                renamed[field] = replacement
                repairs = 0

                def respond(stage, model, task):
                    nonlocal repairs
                    if stage == 'assets':
                        return {'requirements': [self.good, invalid], 'constraints': []}
                    if stage == 'assets-audit':
                        return self.empty_audit()
                    repairs += 1
                    rejected = task['invalid_requirements']
                    self.assertEqual([row['requirement']['id'] for row in rejected], ['left'])
                    self.assertEqual(rejected[0]['requirement'][field], invalid[field])
                    return {'fixes': [{'token': rejected[0]['token'],
                                       'requirement': renamed if repairs == 1 else fixed, 'constraint': ''}]}

                result = self.prepare(FakePlanner(respond))
                self.assertEqual(repairs, 2)
                repaired = result.requirements[1].model_dump(mode='json')
                self.assertEqual({key: repaired[key] for key in ('id', 'label', 'source')},
                                 {key: invalid[key] for key in ('id', 'label', 'source')})
                self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)

    def test_count_repair_preserves_valid_rig_models_and_moving_pivots(self):
        for damage in ('drop_rig', 'replace_model'):
            with self.subTest(damage=damage):
                (self.path / 'inventory-state.json').unlink(missing_ok=True)
                invalid = copy.deepcopy(self.good)
                invalid.update(id='left', label='Left', source='left block', count=0)
                invalid['objects'][0]['location'] = [-0.3, 0.4, 0]
                invalid['objects'][1]['location'] = [0.15, 0, 0.8]
                invalid['rigs'][0]['bones'][0].update(head=[0, 0, 0.3], tail=[0, 0, 1.2])
                fixed = copy.deepcopy(invalid)
                fixed['count'] = 1
                destructive = copy.deepcopy(fixed)
                if damage == 'drop_rig':
                    destructive['rigs'] = []
                else:
                    destructive['objects'][1]['asset'] = 'sofa.glb'
                repairs = 0

                def respond(stage, model, task):
                    nonlocal repairs
                    if stage == 'assets':
                        return {'requirements': [self.good, invalid], 'constraints': []}
                    if stage == 'assets-audit':
                        return self.empty_audit()
                    repairs += 1
                    self.assertEqual(model.__name__, 'InventoryPatch')
                    self.assert_compact_retained(task, {'drive'})
                    rejected = task['invalid_requirements']
                    self.assertEqual([row['requirement']['id'] for row in rejected], ['left'])
                    self.assertEqual(rejected[0]['requirement'], invalid)
                    return {'fixes': [{'token': rejected[0]['token'],
                                       'requirement': destructive if repairs == 1 else fixed, 'constraint': ''}]}

                planner = FakePlanner(respond)
                result = self.prepare(planner)
                self.assertEqual(repairs, 2)
                self.assertEqual(sum(call['stage'] == 'assets' for call in planner.calls), 1)
                self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
                self.assertEqual(result.requirements[1].model_dump(mode='json'), fixed)

    def test_disabled_auto_repair_keeps_good_rows_without_requesting_a_patch(self):
        self.draft.auto_repair = False
        invalid = self.requirement('left', 'left block')
        invalid['count'] = 0

        def initial(stage, model, task):
            self.assertEqual(stage, 'assets')
            return {'requirements': [self.good, invalid], 'constraints': []}

        planner = FakePlanner(initial)
        with self.assertRaises(ValueError):
            self.prepare(planner)
        self.assertEqual([call['stage'] for call in planner.calls], ['assets'])
        self.assertTrue((self.path / 'inventory-state.json').is_file())

        self.draft.auto_repair = True

        def resumed(stage, model, task):
            self.assertNotEqual(stage, 'assets')
            if stage == 'assets-audit':
                return self.empty_audit()
            self.assert_compact_retained(task, {'drive'})
            rejected = task['invalid_requirements']
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': self.requirement('left', 'left block'), 'constraint': ''}]}

        result = self.prepare(FakePlanner(resumed))
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)

    def test_truncated_initial_capture_does_not_replace_existing_durable_inventory(self):
        from codex_blender.inventory_planning import InventorySession

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good], 'constraints': []}
            self.assertEqual(stage, 'assets-audit')
            return self.empty_audit()

        original = self.prepare(FakePlanner(respond))
        saved = (self.path / 'inventory-state.json').read_text(encoding='utf-8')
        unused = FakePlanner(lambda *args: self.fail('A durable inventory must not be planned again.'))
        session = InventorySession(self.pid, self.draft, self.root, self.models, signature(self.draft), unused)
        with self.assertRaises(ValueError):
            session.capture_full('{"requirements": [{"id": "replacement", "objects": [')
        self.assertEqual((self.path / 'inventory-state.json').read_text(encoding='utf-8'), saved)
        self.assertEqual(session.preparation(), original)
        self.assertEqual(self.prepare(unused), original)
        self.assertEqual(unused.calls, [])

    def test_invalid_audit_addition_does_not_discard_valid_added_sibling(self):
        left = self.requirement('left', 'left block')
        invalid = self.requirement('right', 'right block')
        invalid['count'] = 0

        def respond(stage, model, task):
            if stage == 'assets':
                return {'requirements': [self.good], 'constraints': []}
            if stage == 'assets-audit':
                return {'additions': [left, invalid], 'issues': [], 'constraints': []}
            self.assertEqual(model.__name__, 'InventoryPatch')
            self.assert_compact_retained(task, {'drive', 'left'})
            rejected = task['invalid_requirements']
            self.assertEqual([row['requirement']['id'] for row in rejected], ['right'])
            return {'fixes': [{'token': rejected[0]['token'],
                               'requirement': self.requirement('right', 'right block'), 'constraint': ''}]}

        planner = FakePlanner(respond)
        result = self.prepare(planner)
        self.assertEqual([row.id for row in result.requirements], ['drive', 'left', 'right'])
        self.assertEqual(result.requirements[0].model_dump(mode='json'), self.good)
        self.assertEqual(sum(call['stage'] == 'assets-audit' for call in planner.calls), 1)


if __name__ == '__main__':
    unittest.main()
