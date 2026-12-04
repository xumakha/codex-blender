import copy
import unittest

from codex_blender.asset_preparation import PreparedRequirement
from codex_blender.models import ShotDesign, validate_objects, validate_rigs
from codex_blender.prepared_layout import PreparedShotLayout, prepared_base, layout_context, apply_layout


def task():
    row = PreparedRequirement(id='actor', label='Actor', source='An actor waves', role='character',
        reason='Reuse the completed rig', objects=[
            {'name': 'actor_root', 'kind': 'empty', 'location': [0, 0, 0]},
            {'name': 'arm', 'kind': 'model', 'asset': 'actor.glb', 'parent': 'actor_root',
             'asset_nodes': ['arm_mesh'], 'asset_pivot': [0, 0, 1], 'recolor': '#EEAA55'},
            {'name': 'eyes', 'kind': 'model', 'asset': 'actor.glb', 'parent': 'actor_root',
             'asset_nodes': ['sad_eyes'], 'visible': False}],
        rigs=[{'name': 'ActorRig', 'root': 'actor_root', 'bones': [
            {'name': 'arm', 'head': [0, 0, 1], 'tail': [0, 0, 2], 'objects': ['arm']}]}])
    return {'prompt': 'An actor waves', 'prepared_requirements': [row.model_dump(mode='json')],
            'shot': {'elements': [{'id': 'hero', 'requirement_id': 'actor', 'construction': 'asset'}]}}


class PreparedLayoutTests(unittest.TestCase):
    def test_layout_preserves_models_materials_pivots_hidden_parts_and_rest_rig(self):
        context = task()
        original = copy.deepcopy(context)
        base = prepared_base(context)
        layout = PreparedShotLayout(object_edits=[{'name': 'actor_root', 'location': [2, 0, 0]}],
            bone_edits=[{'rig': 'ActorRig', 'bone': 'arm',
                         'keyframes': [{'time': 1, 'rotation': [30, 0, 0]}]}])
        updated = apply_layout(base, layout)
        self.assertEqual(context, original)
        self.assertEqual(updated.objects[1:], base.objects[1:])
        self.assertEqual(updated.objects[0].location, (2, 0, 0))
        self.assertEqual(updated.rigs[0].bones[0].head, (0, 0, 1))
        self.assertEqual(updated.rigs[0].bones[0].objects, ['arm'])
        self.assertFalse(base.rigs[0].bones[0].keyframes)
        validate_objects(updated.objects, updated.camera, 1)
        validate_rigs(updated.rigs, updated.objects, 1)
        compact = layout_context(context, base)
        self.assertNotIn('objects', compact['prepared_requirements'][0])
        self.assertEqual(compact['scene_base']['rigs'][0]['bones'][0]['head'], [0, 0, 1])

    def test_copies_and_instance_material_changes_keep_sources_intact(self):
        base = prepared_base(task())
        updated = apply_layout(base, PreparedShotLayout(
            additions=[{'name': 'pivot'}, {'name': 'prop', 'source': 'arm'}],
            object_edits=[{'name': 'prop', 'parent': 'pivot', 'location': [1, 0, 0],
                           'recolor': '#113355', 'roughness': .8,
                           'repeat': {'count': 3, 'offset': [1, 0, 0]}}]))
        self.assertEqual(updated.objects[-2].location, (0, 0, 0))
        self.assertEqual(updated.objects[-1].asset_nodes, ['arm_mesh'])
        self.assertEqual(updated.objects[-1].asset_pivot, (0, 0, 1))
        self.assertEqual(updated.objects[-1].recolor, '#113355')
        self.assertEqual(base.objects[1].recolor, '#EEAA55')
        self.assertEqual(len(base.objects), 3)
        validate_objects(updated.objects, updated.camera, 1)
        validate_rigs(updated.rigs, updated.objects, 1)

    def test_bad_references_and_duplicate_names_fail_without_changing_base(self):
        base = prepared_base(task())
        before = base.model_dump()
        for data in [dict(additions=[{'name': 'arm', 'source': 'arm'}]),
                     dict(additions=[{'name': 'new', 'source': 'unknown'}]),
                     dict(object_edits=[{'name': 'absent'}]),
                     dict(bone_edits=[{'rig': 'ActorRig', 'bone': 'absent'}]),
                     dict(object_edits=[{'name': 'arm', 'clear_repeat': True, 'repeat': {'count': 2}}])]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                apply_layout(base, PreparedShotLayout(**data))
            self.assertEqual(base.model_dump(), before)

    def test_ambiguous_or_incomplete_recipes_retain_legacy_planner(self):
        context = task()
        context['shot']['elements'].append(copy.deepcopy(context['shot']['elements'][0]))
        self.assertIsNone(prepared_base(context))
        context['shot']['elements'][-1]['requirement_id'] = 'unknown'
        self.assertIsNone(prepared_base(context))
        self.assertIsNone(prepared_base({}))

    def test_static_geometry_does_not_grow_the_planner_response(self):
        base = prepared_base(task())
        for i in range(100):
            base.objects.append(base.objects[-1].model_copy(deep=True, update={'name': f'part_{i}'}))
        layout = PreparedShotLayout(object_edits=[{'name': 'actor_root', 'location': [1, 0, 0]}])
        updated = apply_layout(base, layout)
        self.assertIsInstance(ShotDesign.model_validate_json(updated.model_dump_json()), ShotDesign)
        self.assertLess(len(layout.model_dump_json()), len(updated.model_dump_json()) * .05)
        definitions = PreparedShotLayout.model_json_schema()['$defs']
        self.assertNotIn('Object', definitions)
        self.assertNotIn('Rig', definitions)
        self.assertNotIn('MeshGeometry', definitions)

    def test_large_prepared_assembly_uses_roots_and_does_not_duplicate_repair_context(self):
        context = task()
        row = context['prepared_requirements'][0]
        row['objects'].extend({'name': f'prop_{i}', 'kind': 'model', 'asset': 'actor.glb',
                               'parent': 'actor_root'} for i in range(120))
        base = prepared_base(context)
        self.assertEqual(len(base.objects), 123)
        self.assertEqual(base.element_bindings[0].objects, ['actor_root'])
        context['repair_feedback'] = {'error': 'Contact is wrong', 'previous_design': {'large': 'duplicate'}}
        compact = layout_context(context, base)
        self.assertEqual(compact['repair_feedback'], {'error': 'Contact is wrong'})
        self.assertIn('previous_design', context['repair_feedback'])


if __name__ == '__main__':
    unittest.main()
