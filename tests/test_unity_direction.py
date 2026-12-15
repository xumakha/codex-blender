import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from codex_blender import mixamo, runtime_skills, standard_sets
from codex_blender.studio import Draft
from codex_blender.unity_direction import direction_issues, plain_upper_band
from codex_blender.unity_planner import Placement, UnityLayout


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.actor = dict(name='A', kind='model')
        self.shot = dict(camera=dict(subjects=['A']), objects=[self.actor],
                         prepared_placements={'A': 'person'})
        self.obj = dict(name='A', screen_rect=[.2, .25, .65, .75], position=[0, 0, 0])
        self.sample = dict(time=.5, objects=[self.obj])

    def issues(self):
        return ' '.join(direction_issues(self.shot, [self.sample]))

    def humanoid(self):
        bones = {name: {} for name in mixamo.PROCEDURAL.values()}
        feet = {name: dict(bounds=[[-.1, -.1, -.2], [.1, .1, 0]]) for name in ('foot_L', 'foot_R')}
        self.actor['assembly_metadata'] = dict(rigs={'r': list(bones)}, rig_geometry={'r': bones},
                                               spatial=feet, bounds=[[-.3,-.2,-.2],[.3,.2,1.6]])
        self.shot['animation_clips'] = [dict(object='A', start=0, end=1, rig='r')]

    def test_size_by_framing_includes_width_and_clips_to_viewport(self):
        for kind, minimum in [('wide', .20), ('medium', .35), ('close_up', .55)]:
            self.shot['camera']['framing_kind'] = kind
            self.obj['screen_rect'] = [.1, .2, .1 + minimum, .3]
            self.assertFalse(self.issues())
            self.obj['screen_rect'][2] -= .01
            self.assertIn('screen share', self.issues())

    def test_only_important_objects_and_deliberate_crops(self):
        self.shot['objects'].append(dict(name='B', kind='model'))
        self.sample['objects'].append(dict(name='B', screen_rect=[-.02,.2,.4,.6]))
        self.assertFalse(self.issues())
        self.shot['camera']['subjects'].append('B')
        self.assertIn('cut by frame', self.issues())
        self.sample['objects'][1]['screen_rect'][0] = -.005
        self.obj['screen_rect'][1] = -.3
        self.assertIn('cut by frame', self.issues())
        self.shot['camera']['framing_focus'] = 'upper'
        self.assertFalse(self.issues())
        self.obj['screen_rect'][3] = 1.1
        self.assertIn('cut by frame', self.issues())

    def test_gradient_sky_requires_no_set_and_large_clear_region(self):
        image = Image.new('RGB', (90, 160))
        for y in range(60):
            image.paste((80+y, 150+y, 230), (0, y, 90, y+1))
        self.sample['plain_upper_band'] = plain_upper_band(image)
        self.assertIn('plain sky', self.issues())
        self.shot['standard_set'] = 'park'
        self.assertFalse(self.issues())
        self.shot['standard_set'] = 'none'
        image.paste('green', (5, 30, 60, 60))
        self.sample['plain_upper_band'] = plain_upper_band(image)
        self.assertFalse(self.issues())

    def test_compiled_idle_counts_and_visible_gap_fails(self):
        self.humanoid()
        self.assertFalse(self.issues())
        self.shot['animation_clips'][0]['end'] = .4
        self.assertIn('no clip coverage', self.issues())
        self.shot['animation_clips'] = []
        self.assertIn('no clip coverage', self.issues())
        self.obj['screen_rect'] = [1.1, .2, 1.3, .6]
        self.assertNotIn('clip coverage', self.issues())
        self.obj['nearest_depth'] = -1
        self.assertFalse(self.issues())

    def test_foot_bounds_and_explicit_story_exception(self):
        self.humanoid()
        self.shot['standard_set'] = 'workshop'
        self.obj['position'] = [0, .2, 0]
        self.assertIn('walkable Z', self.issues())
        self.shot['direction'] = dict(elevated_support=['person'])
        self.assertFalse(self.issues())
        self.shot['direction'] = dict(elevated_support=['other'])
        self.obj['position'] = [0, -.71, 1.5]
        self.assertFalse(self.issues())
        self.obj['position'][1] += .09
        self.assertIn('walkable Z', self.issues())

    def test_measured_ankles_use_surface_geometry_even_without_foot_lock(self):
        self.humanoid()
        self.shot['standard_set'] = 'workshop'
        self.shot['animation_clips'][0]['ground_feet'] = False
        surface = dict(area=5, z=0, xy_bounds=[-2,-1,2,1])
        spatial = {standard_sets.STAGES['workshop'].surface: dict(support_surfaces=[surface])}
        self.shot['objects'].append(dict(name=standard_sets.ROOT, kind='model',
                                         assembly_metadata=dict(spatial=spatial)))
        self.actor['assembly_metadata']['rig_geometry']['r']['foot_L']['head'] = [0,0,0]
        self.sample['joints'] = [dict(name='foot_L', position=[0,.2,0])]
        self.assertIn('non-walkable', self.issues())
        self.sample['joints'][0]['position'][1] = .6
        self.assertFalse(self.issues())

    def test_worktop_stage_places_actor_beside_props(self):
        self.humanoid()
        layout = UnityLayout(shot_index=0, camera={}, ambient=.5, background='#FFFFFF', lights=[],
            placements=[Placement(name='A', requirement='person'), Placement(name='B', requirement='prop')])
        catalog = dict(person=self.actor['assembly_metadata'], prop=dict(bounds=[[0,0,0],[.1,.1,.1]]))
        standard_sets.stage_layout('workshop', layout, catalog)
        person, prop = layout.placements
        self.assertAlmostEqual(person.location[2]-.2, -.91)
        self.assertLess(person.location[1]+.2, -.815)
        self.assertEqual(prop.location[2], 0)

    def test_unity_phase_selection_survives_sparse_semantic_plan(self):
        use = runtime_skills.SkillUse(skill='visual-validation', phases=['review'], reason='Check outcome')
        planner = Mock(return_value=runtime_skills.RuntimeSkillPlan(selections=[use]))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def context(stage, schema):
                return runtime_skills.context_for('p', Draft(renderer='unity', prompt='Test'),
                    folder, {}, stage, schema, planner, folder)
            for schema in ('UnityLayout', 'UnityShotRepair', 'UnityQualityReview'):
                text = context('unity', schema)
                for skill in ('scene-composition', 'environment-design', 'camera-direction',
                              'character-animation', 'unity-humanoid-animation', 'lighting-mood'):
                    self.assertEqual(text.count(skill+'/SKILL.md'), 1)
            self.assertIn('lighting-mood/SKILL.md', context('screenplay-outline', 'StoryOutline'))
            self.assertIn('object-design/SKILL.md', context('assets', 'AssetPreparation'))
            planner.assert_called_once()
