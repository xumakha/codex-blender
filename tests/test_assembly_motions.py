import copy
import unittest
from pydantic import ValidationError
from codex_blender.assembly_motions import compile_motions
from codex_blender.models import Object,SceneSpec,ShotDesign,Shot


def assembly(count=3):
    return [Object(name='root',kind='empty',location=(0,0,0)).model_dump(mode='json')]+[
        Object(name=f'part{i}',kind='model',asset='shared.glb',parent='root',location=(0,0,i)).model_dump(mode='json')
        for i in range(count)]


def action(**extra):
    return dict(mode='explode',root='root',layout='axis',axis=(1,0,0),distance=2,start=0,end=2,**extra)


class AssemblyMotionTests(unittest.TestCase):
    def test_arbitrary_component_counts_share_sources_and_do_not_mutate_input(self):
        for count in (2,7,13):
            source=assembly(count);before=copy.deepcopy(source)
            result=compile_motions(source,[action()])
            self.assertEqual(source,before)
            self.assertEqual(len(result),len(source))
            for i,obj in enumerate(result[1:]):
                self.assertEqual(obj['asset'],'shared.glb')
                self.assertEqual(obj['parent'],'root')
                self.assertAlmostEqual(obj['keyframes'][-1]['location'][0],2*(i-(count-1)/2))

    def test_groups_keep_local_child_pivots_materials_and_repeats(self):
        source=assembly(2)
        source[1]['kind']='empty';source[1]['asset']=None
        child=Object(name='hinge',kind='model',asset='same.glb',parent='part0',location=(.2,0,0),
                     asset_pivot=(.1,0,0),recolor='#FFAA00',repeat={'count':3,'offset':[0,0,.3]})
        source.append(child.model_dump(mode='json'))
        result=compile_motions(source,[action()])
        self.assertEqual(result[-1],source[-1])
        self.assertEqual(result[1]['parent'],'root')

    def test_nested_rotation_and_scale_convert_root_axis_to_parent_coordinates(self):
        source=[Object(name='root',kind='empty',location=(0,0,0)),
            Object(name='group',kind='empty',parent='root',location=(0,0,0),rotation=(0,0,90),scale=(2,3,1)),
            Object(name='a',kind='cube',parent='group',location=(1,0,0)),
            Object(name='b',kind='cube',parent='root',location=(0,-2,0))]
        result=compile_motions([o.model_dump(mode='json') for o in source],[action(parts=['a','b'])])
        a=result[2]['keyframes'][-1]['location']
        self.assertAlmostEqual(a[0],1);self.assertAlmostEqual(a[1],1/3)
        self.assertEqual(result[3]['keyframes'][-1]['location'],[1,-2,0])

    def test_explode_hold_and_reassemble_are_deterministic_after_serialization(self):
        motions=[{**action(),'start':.5,'end':1.5},{**action(),'mode':'assemble','start':2,'end':3}]
        scene=SceneSpec(duration=3,objects=assembly(2),assembly_motions=motions)
        keys=scene.objects[1].keyframes
        self.assertEqual([k.time for k in keys],[.5,1.5,2,3])
        self.assertEqual(keys[1].location,keys[2].location)
        self.assertEqual(keys[-1].location,(0,0,0))
        self.assertEqual(SceneSpec.model_validate_json(scene.model_dump_json()),scene)

    def test_assemble_only_holds_exploded_initial_pose_until_start(self):
        scene=SceneSpec(duration=3,objects=assembly(2),assembly_motions=[{**action(),'mode':'assemble','start':1,'end':3}])
        self.assertEqual(scene.objects[1].location,(-1,0,0))
        self.assertEqual(scene.objects[1].keyframes[0].location,(-1,0,0))

    def test_stagger_has_hold_keys_and_last_part_finishes_at_end(self):
        result=compile_motions(assembly(3),[action(stagger=.5)])
        self.assertEqual([k['time'] for k in result[-1]['keyframes']],[0,1,2])
        self.assertEqual(result[-1]['keyframes'][0]['location'],result[-1]['keyframes'][1]['location'])

    def test_existing_location_animation_conflicts_are_rejected(self):
        source=assembly(2);source[1]['keyframes']=[{'time':1,'location':[5,0,0]}]
        with self.assertRaisesRegex(ValueError,'overlaps'):compile_motions(source,[action()])
        source[1]['keyframes']=[{'time':1,'rotation':[0,0,90]}]
        result=compile_motions(source,[action()])
        self.assertEqual(result[1]['keyframes'][1]['rotation'],[0,0,90])

    def test_invalid_targets_and_double_selection_are_rejected(self):
        for changes in ({'root':'missing'},{'parts':['part0','missing']},{'parts':['part0','part0']},
                        {'axis':[0,0,0]},{'start':2,'end':1}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                compile_motions(assembly(2),[{**action(),**changes}])
        source=assembly(2)+[Object(name='child',kind='cube',parent='part0').model_dump(mode='json')]
        with self.assertRaisesRegex(ValueError,'descendant'):
            compile_motions(source,[action(parts=['part0','child'])])

    def test_rig_bound_mesh_cannot_be_detached_but_whole_rig_can_move(self):
        source=assembly(2)
        source[1]['kind']='empty';source[1]['asset']=None
        source.append(Object(name='arm',kind='cube',parent='part0').model_dump(mode='json'))
        rigs=[{'root':'part0','bones':[{'objects':['arm']}]}]
        compile_motions(source,[action(parts=['part0','part1'])],rigs)
        with self.assertRaisesRegex(ValueError,'complete rig'):
            compile_motions(source,[action(parts=['arm','part1'])],rigs)

    def test_shot_design_compiles_actions_and_scene_enforces_duration(self):
        design=ShotDesign(objects=assembly(2),assembly_motions=[action()])
        self.assertTrue(design.objects[1].keyframes)
        with self.assertRaises(ValidationError):
            SceneSpec(duration=1,objects=assembly(2),assembly_motions=[action()])
        with self.assertRaises(ValidationError):
            SceneSpec(duration=2,objects=assembly(2),assembly_motions=[{**action(),'distance':float('nan')}])

    def test_shot_actions_use_local_time_and_are_ready_for_renderer(self):
        shot=Shot(title='Assembly',start=4,end=6,setting='Studio',actions=['Explode'],
                  objects=assembly(2),assembly_motions=[action()])
        self.assertEqual(shot.objects[1].keyframes[-1].time,2)
        self.assertEqual(shot.assembly_motions,[])
        self.assertEqual(Shot.model_validate_json(shot.model_dump_json()),shot)

    def test_compiled_action_satisfies_actual_animation_guard(self):
        from codex_blender.models import ShotBrief
        from codex_blender.planning import check_animation
        brief=ShotBrief(title='Assembly',start=0,end=2,setting='Studio',actions=['Explode'])
        design=ShotDesign(objects=assembly(2),assembly_motions=[action()],
            bindings=[{'action_index':0,'objects':['part0','part1'],'start':0,'end':2}])
        check_animation(brief,design)


if __name__=='__main__':unittest.main()
