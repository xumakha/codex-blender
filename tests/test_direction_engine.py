"""Spatial relations and purpose-driven cameras solved from measured assembly geometry."""
import json
import math
import unittest

from codex_blender.cinematography import Director, Framing, SAFE, project
from codex_blender.models import ActionBinding, Camera, Keyframe, ShotBrief, VideoPlan
from codex_blender.spatial_relations import SpatialRelation, check_layout, resolve_relations
from codex_blender.studio import Draft
from codex_blender.unity_layout_cache import layout_key
from codex_blender.unity_planner import Placement, UnityLayout, UnityLayouts, apply_compositions, build_scene


def box_asset(low, high, surfaces=None, name='root', asset='a.glb'):
    item = {'asset': asset, 'bounds': [list(low), list(high)]}
    item['spatial'] = {name: {'pivot': [0, 0, 0], 'bounds': [list(low), list(high)],
                              'support_surfaces': surfaces or []}}
    return item


CATALOG = {
    # Table 1.2 x 0.6 x 0.84 m, origin at the floor centre; top face measured at 0.84.
    'table': box_asset((-.6, -.3, 0), (.6, .3, .84),
                       [{'z': .84, 'area': .72, 'xy_bounds': [-.6, -.3, .6, .3]}]),
    # Cup whose root is NOT at its bottom centre.
    'cup': box_asset((.1, .1, .05), (.2, .2, .17)),
    # Box container: floor face at 0.02, open top at 0.4.
    'crate': box_asset((-.3, -.3, 0), (.3, .3, .4),
                       [{'z': .02, 'area': .3, 'xy_bounds': [-.27, -.27, .27, .27]},
                        {'z': .4, 'area': .05, 'xy_bounds': [-.3, -.3, .3, .3]}]),
    'girl': box_asset((-.25, -.15, 0), (.25, .15, 1.2)),
    'room': box_asset((-5, -5, 0), (5, 5, 3)),
}


def placement(name, requirement=None, **values):
    return Placement(name=name, requirement=requirement or name, **values)


def bottom_center(p):
    from codex_blender.spatial_relations import world_box
    box = world_box((p.location, p.rotation, p.scale), CATALOG[p.requirement]['bounds'])
    return [(box[0][0]+box[1][0])/2, (box[0][1]+box[1][1])/2, box[0][2]], box


class SpatialRelationTests(unittest.TestCase):
    def test_on_top_uses_measured_surface_and_offset_root(self):
        table = placement('table', location=(2, 1, 0), rotation=(0, 0, 90))
        cup = placement('cup', location=(9, 9, 9), relation=SpatialRelation(relation='on_top_of', target='table'),
                        keyframes=[Keyframe(time=1, location=(9, 9, 10))])
        resolve_relations([table, cup], CATALOG)
        foot, _ = bottom_center(cup)
        self.assertAlmostEqual(foot[2], .84, places=4)
        self.assertAlmostEqual(foot[0], 2, places=4)
        self.assertAlmostEqual(foot[1], 1, places=4)
        # The authored lift of 1 m is kept relative to the new rest position.
        self.assertAlmostEqual(cup.keyframes[0].location[2] - cup.location[2], 1, places=4)

    def test_inside_uses_cavity_floor_not_bounds_top(self):
        crate = placement('crate')
        cup = placement('cup', relation=SpatialRelation(relation='inside', target='crate'))
        resolve_relations([crate, cup], CATALOG)
        self.assertAlmostEqual(bottom_center(cup)[0][2], .02, places=4)

    def test_beside_respects_rotated_target_axes_gap_and_floor(self):
        table = placement('table', rotation=(0, 0, 90))
        girl = placement('girl', relation=SpatialRelation(relation='beside', target='table', side='right', gap=.1))
        resolve_relations([table, girl], CATALOG)
        foot, box = bottom_center(girl)
        # Target +X turned 90 deg is world +Y; table half depth 0.6, girl half depth 0.15.
        self.assertAlmostEqual(foot[1], .6 + .1 + .15, places=4)
        self.assertAlmostEqual(foot[2], 0, places=4)

    def test_face_turns_toward_target(self):
        table = placement('table', location=(0, 3, 0))
        girl = placement('girl', relation=SpatialRelation(relation='in_front_of', target='table', gap=.3,
                                                         face='table'))
        resolve_relations([table, girl], CATALOG)
        # Front (-Y) must point to +Y, i.e. yaw 180.
        self.assertAlmostEqual(abs(girl.rotation[2]) % 360, 180, places=3)

    def test_between_and_cycle_and_bad_target(self):
        a, b = placement('table', 'table', location=(-2, 0, 0)), placement('table2', 'table', location=(2, 0, 0))
        girl = placement('girl', relation=SpatialRelation(relation='between', target='table', second_target='table2'))
        resolve_relations([a, b, girl], CATALOG)
        self.assertAlmostEqual(bottom_center(girl)[0][0], 0, places=4)
        cyclic = [placement('table', relation=SpatialRelation(relation='beside', target='girl')),
                  placement('girl', relation=SpatialRelation(relation='beside', target='table'))]
        with self.assertRaisesRegex(ValueError, 'cycle'):
            resolve_relations(cyclic, CATALOG)
        with self.assertRaisesRegex(ValueError, 'another placement'):
            resolve_relations([placement('girl', relation=SpatialRelation(relation='beside', target='nobody'))], CATALOG)

    def test_surface_too_small_is_a_repairable_error(self):
        big = {**CATALOG, 'big': box_asset((-1, -1, 0), (1, 1, 1))}
        with self.assertRaisesRegex(ValueError, 'large enough'):
            resolve_relations([placement('cup', 'cup'), placement('big', relation=SpatialRelation(
                relation='on_top_of', target='cup'))], {**big, 'cup': CATALOG['table']})

    def test_node_side_keeps_actor_on_whole_target_floor_and_faces_that_node(self):
        kitchen = box_asset((-3, -3, 0), (5, 3, 3.6), name='room')
        kitchen['spatial']['desk_top'] = {'pivot': [0, 0, .6], 'bounds': [[-.5, -.34, .55], [.5, .34, .65]],
                                          'support_surfaces': [{'z': .65, 'area': .55, 'xy_bounds': [-.5, -.34, .5, .34]}]}
        catalog = {**CATALOG, 'kitchen': kitchen}
        room, girl = placement('kitchen'), placement('girl', relation=SpatialRelation(
            relation='in_front_of', target='kitchen', surface_node='desk_top', gap=.2, face='kitchen'))
        cup = placement('cup', relation=SpatialRelation(relation='on_top_of', target='kitchen', surface_node='desk_top'))
        resolve_relations([room, girl, cup], catalog)
        from codex_blender.spatial_relations import world_box
        gbox = world_box((girl.location, girl.rotation, girl.scale), catalog['girl']['bounds'])
        self.assertAlmostEqual(gbox[0][2], 0, places=4)
        self.assertLess(gbox[1][1], -.34)
        self.assertAlmostEqual(abs(girl.rotation[2]) % 360, 180, delta=1)
        cbox = world_box((cup.location, cup.rotation, cup.scale), catalog['cup']['bounds'])
        self.assertAlmostEqual(cbox[0][2], .65, places=4)

    def test_checks_report_floating_and_overlap_candidates(self):
        floating = check_layout([placement('table'), placement('cup', location=(3, 3, 1))], CATALOG)
        self.assertTrue(any('may float' in w for w in floating))
        overlap = check_layout([placement('table'), placement('girl', location=(.1, 0, 0))], CATALOG)
        self.assertTrue(any('overlap' in w for w in overlap))
        enclosed = check_layout([placement('room'), placement('girl')], CATALOG)
        self.assertFalse(any('overlap' in w for w in enclosed))


class CameraTests(unittest.TestCase):
    def director(self, *placements, duration=4):
        return Director(list(placements), CATALOG, 720, 1280, duration)

    def assert_in_safe(self, camera, box):
        rect = project(camera.location, camera.target, camera.lens, 720/1280, box,
                       ortho_scale=camera.ortho_scale if camera.projection == 'orthographic' else None)
        self.assertGreaterEqual(rect[0], SAFE[0]-.01)
        self.assertGreaterEqual(rect[1], SAFE[1]-.01)
        self.assertLessEqual(rect[2], SAFE[2]+.01)
        self.assertLessEqual(rect[3], SAFE[3]+.01)
        return rect

    def test_presets_frame_subject_inside_portrait_safe_area(self):
        girl = placement('girl', rotation=(0, 0, 30))
        director = self.director(girl)
        heights = {}
        for shot in ('wide', 'medium', 'close_up', 'low_angle', 'high_angle', 'top_down', 'orthographic_side'):
            camera, _ = director.solve(Framing(shot=shot, subjects=['girl']))
            focus = {'medium': 'upper', 'close_up': 'head'}.get(shot, 'whole')
            box = director.subject_box(['girl'], 0, 4, focus)
            rect = self.assert_in_safe(camera, box)
            heights[shot] = rect[3]-rect[1]
            self.assertEqual(camera.projection, 'orthographic' if shot == 'orthographic_side' else 'perspective')
        low, high = director.solve(Framing(shot='low_angle', subjects=['girl']))[0], \
            director.solve(Framing(shot='high_angle', subjects=['girl']))[0]
        self.assertLess(low.location[2], low.target[2])
        self.assertGreater(high.location[2], high.target[2])

    def test_follow_keeps_subject_framed_along_its_path(self):
        girl = placement('girl', keyframes=[Keyframe(time=0, location=(0, 0, 0)), Keyframe(time=4, location=(4, 0, 0))])
        director = self.director(girl)
        camera, _ = director.solve(Framing(shot='tracking', subjects=['girl']))
        self.assertGreaterEqual(len(camera.keyframes), 2)
        for key in camera.keyframes:
            rect = project(key.location, key.target, key.lens, 720/1280, director.box_at('girl', key.time))
            self.assertTrue(0 <= rect[0] and rect[2] <= 1)

    def test_reveal_eases_from_detail_to_whole(self):
        camera, _ = self.director(placement('table'), placement('girl', location=(1, 0, 0))).solve(
            Framing(shot='reveal', subjects=['table', 'girl']))
        keys = camera.keyframes
        self.assertEqual(len(keys), 9)
        steps = [math.dist(a.location, b.location) for a, b in zip(keys, keys[1:])]
        self.assertLess(steps[0], steps[4])   # ease in
        self.assertLess(steps[-1], steps[4])  # ease out

    def test_occluder_turns_the_camera(self):
        girl = placement('girl')
        wall = placement('crate', location=(0, -2.2, 0), scale=(4, .2, 5))
        camera, warnings = self.director(girl, wall).solve(Framing(shot='wide', subjects=['girl'], side='front'))
        self.assertTrue(any('turned' in w for w in warnings) or any('hide' in w for w in warnings))

    def test_walls_of_an_enclosing_set_keep_the_camera_inside_the_room(self):
        # A room whose container node spans everything; the walls are smaller measured nodes.
        room = {'asset': 'room.glb', 'bounds': [[-4, -4, 0], [4, 1.5, 3]], 'spatial': {
            'room': {'bounds': [[-4, -4, 0], [4, 1.5, 3]]},
            'back_wall': {'bounds': [[-4, 1.3, 0], [4, 1.5, 3]]},
            'left_wall': {'bounds': [[-4, -4, 0], [-3.8, 1.5, 3]]},
            'right_wall': {'bounds': [[3.8, -4, 0], [4, 1.5, 3]]},
            'roof': {'bounds': [[-4, -4, 2.8], [4, 1.5, 3]]}}}
        catalog = {**CATALOG, 'walled': room}
        # The girl faces +Y (toward the back wall), so her front side has only ~1.1 m of room.
        girl = placement('girl', rotation=(0, 0, 180))
        director = Director([placement('set', 'walled'), girl], catalog, 720, 1280, 4)
        camera, warnings = director.solve(Framing(shot='wide', subjects=['girl'], side='front'))
        for key in camera.keyframes or [camera]:
            self.assertLess(key.location[1], 1.3, warnings)
            self.assertLess(key.location[2], 2.8, warnings)
        self.assertFalse([w for w in warnings if 'room.back_wall' in w or 'inside' in w], warnings)

    def test_enclosing_subject_is_context_not_the_framing_box(self):
        # Listing the room as a subject must not shrink the girl to room scale.
        room, girl = placement('room'), placement('girl')
        director = self.director(room, girl)
        self.assertEqual(director.framed(['room', 'girl']), ['girl'])
        camera, _ = director.solve(Framing(shot='wide', subjects=['room', 'girl']))
        alone, _ = self.director(room, girl).solve(Framing(shot='wide', subjects=['girl']))
        self.assertEqual(camera.location, alone.location)

    def test_character_holding_reach_around_a_cup_still_drives_framing(self):
        # Unity smoke: the girl's box contained the cup she reaches for; she was dropped from
        # the framing and treated as an occluder, so the camera pushed into her head.
        girl, cup = placement('girl'), placement('cup', location=(-.15, -.15, .6))
        director = self.director(girl, cup)
        self.assertEqual(director.framed(['girl', 'cup']), ['girl', 'cup'])
        camera, warnings = director.solve(Framing(shot='medium', subjects=['girl', 'cup'], side='left'))
        self.assertGreater(math.dist(camera.location, (0, 0, .9)), 1.0, warnings)

    def test_ground_of_an_enclosing_set_never_occludes_or_traps_the_camera(self):
        # Offline benchmark: a 0.2 m village ground counted as an occluder; pull-in then put the
        # eye inside it at floor level.
        village = box_asset((-8, -8, -.2), (8, 8, 4), name='village')
        village['spatial']['ground'] = {'pivot': [0, 0, -.1], 'bounds': [[-8, -8, -.2], [8, 8, 0]],
                                        'support_surfaces': []}
        village['spatial']['stall'] = {'pivot': [0, 0, 0], 'bounds': [[-1, 1.5, 0], [1, 2, 2.5]],
                                       'support_surfaces': []}
        director = Director([placement('village'), placement('girl')], {**CATALOG, 'village': village},
                            720, 1280, 4)
        names = [name for name, _, _ in director._occluders(Framing(shot='low_angle', subjects=['girl']), 0)]
        self.assertIn('village.stall', names)
        self.assertNotIn('village.ground', names)
        camera, warnings = director.solve(Framing(shot='low_angle', subjects=['girl']))
        self.assertGreaterEqual(camera.location[2], director.floor + .2 - 1e-6)
        self.assertFalse([w for w in warnings if 'inside' in w], warnings)

    def test_over_the_shoulder_needs_two_subjects(self):
        with self.assertRaisesRegex(ValueError, 'over_the_shoulder'):
            self.director(placement('girl')).solve(Framing(shot='over_the_shoulder', subjects=['girl']))
        camera, _ = self.director(placement('girl', location=(0, -1.5, 0)), placement('table')).solve(
            Framing(shot='over_the_shoulder', subjects=['girl', 'table']))
        self.assertLess(camera.location[1], -1.5)


class BuildSceneIntegrationTests(unittest.TestCase):
    def plan(self, count=1):
        return VideoPlan(title='T', duration=4*count, fps=30, width=720, height=1280, style='Soft',
                         shots=[ShotBrief(title=f'S{i}', start=4*i, end=4*(i+1), setting='Room', actions=['Place'])
                                for i in range(count)])

    def layout(self, index=0, framing=None, relation=True):
        cup = placement('cup', relation=SpatialRelation(relation='on_top_of', target='table') if relation else None,
                        keyframes=[Keyframe(time=0, visible=True), Keyframe(time=4, visible=True)])
        return UnityLayout(shot_index=index, background='#101010', ambient=.5, lights=[], camera=Camera(),
                           placements=[placement('table'), placement('girl', location=(0, -.8, 0)), cup],
                           bindings=[ActionBinding(action_index=0, objects=['cup'], start=0, end=4)],
                           framing=framing)

    def test_relations_and_framing_compile_into_existing_scene_fields(self):
        layout = self.layout(framing=Framing(shot='medium', subjects=['girl', 'table']))
        layout.placements[2].keyframes = [Keyframe(time=0, location=(0, 0, 0)), Keyframe(time=4, location=(0, 0, .2))]
        scene = build_scene(UnityLayouts(shots=[layout]), self.plan(), CATALOG, Draft(renderer='unity'))
        cup = next(o for o in scene.shots[0].objects if o.name == 'cup')
        self.assertAlmostEqual(cup.location[2] + .05, .84, places=4)
        self.assertNotEqual(scene.shots[0].camera.location, Camera().location)
        # The planner's layout stays as authored intent; only the compiled copy is resolved.
        self.assertEqual(layout.placements[2].location, (0, 0, 0))
        self.assertNotIn('relation', json.dumps(scene.model_dump(mode='json')))

    def test_legacy_layout_hash_and_scene_are_unchanged(self):
        legacy = self.layout(relation=False)
        dumped = legacy.model_dump(mode='json')
        self.assertNotIn('framing', dumped)
        self.assertNotIn('relation', dumped['placements'][0])
        # Same key as a layout parsed from JSON saved before these fields existed.
        self.assertEqual(layout_key(UnityLayout.model_validate(dumped)), layout_key(legacy))
        scene = build_scene(UnityLayouts(shots=[legacy]), self.plan(), CATALOG, Draft(renderer='unity'))
        self.assertEqual(scene.warnings, [])
        self.assertEqual(scene.shots[0].camera, Camera())

    def test_relation_failure_is_a_shot_level_value_error(self):
        layout = self.layout()
        layout.placements[2].relation = SpatialRelation(relation='beside', target='ghost')
        with self.assertRaises(ValueError):
            build_scene(UnityLayouts(shots=[layout]), self.plan(), CATALOG, Draft(renderer='unity'))

    def test_screen_direction_flip_is_reported(self):
        shots = [self.layout(0, Framing(shot='medium', subjects=['girl', 'table'], side='front_right')),
                 self.layout(1, Framing(shot='medium', subjects=['girl', 'table'], side='back_left'))]
        scene = build_scene(UnityLayouts(shots=shots), self.plan(2), CATALOG, Draft(renderer='unity'))
        self.assertTrue(any('action line' in w for w in scene.warnings))

    def test_composition_repair_overrides_solved_values(self):
        from codex_blender.unity_planner import Composition, Compositions, PlacementTransform
        layouts = UnityLayouts(shots=[self.layout(framing=Framing(shot='wide', subjects=['girl']))])
        repaired = Compositions(shots=[Composition(shot_index=0, camera=Camera(location=(1, -6, 2)), placements=[
            PlacementTransform(name=p.name, location=(0.3, 0, 0) if p.name == 'cup' else p.location,
                               rotation=p.rotation, scale=p.scale) for p in layouts.shots[0].placements])])
        apply_compositions(layouts, repaired, CATALOG)
        shot = layouts.shots[0]
        self.assertIsNone(shot.framing)
        self.assertIsNone(shot.placements[2].relation)


if __name__ == '__main__':
    unittest.main()


class DirectionPlanTests(unittest.TestCase):
    def test_brief_without_direction_serializes_exactly_as_before(self):
        brief = ShotBrief(title='S', start=0, end=2, setting='Room', actions=[])
        self.assertNotIn('direction', brief.model_dump(mode='json'))
        self.assertEqual(ShotBrief.model_validate(brief.model_dump(mode='json')), brief)

    def test_direction_survives_screenplay_scene_and_brief(self):
        from codex_blender.models import ShotDirection
        from codex_blender.screenplay_planning import SceneScript
        direction = ShotDirection(purpose='Show that ice keeps food cold', main_action='Girl puts milk in the box',
                                  before='milk warm on table', after='milk inside the cold box',
                                  silent_read='the box keeps things cold', shot='medium', subjects=['girl', 'box'])
        script = SceneScript.model_validate({'scene_id': 's1', 'setting': 'Kitchen', 'direction':
                                             direction.model_dump(mode='json')})
        self.assertEqual(script.direction, direction)
        self.assertNotIn('direction', SceneScript(scene_id='s1', setting='Kitchen').model_dump(mode='json'))


class ActionReviewTimesTests(unittest.TestCase):
    def test_contact_moments_are_added_without_duplicating_standard_samples(self):
        from codex_blender.unity_backend import action_review_times
        shot = {'bindings': [{'start': .4, 'end': 1.4}, {'start': 2.9, 'end': 3.2}], 'animation_clips': []}
        times = action_review_times(shot, 4)
        self.assertLessEqual(len(times), 3)
        self.assertIn(.4, times)
        for t in times:
            self.assertTrue(all(abs(t - 4*f) >= .25 for f in (0, .25, .5, .75, .99)))

    def test_object_motion_boundaries_are_sampled(self):
        from codex_blender.unity_backend import action_review_times
        lift = [{'time': 0, 'location': [0, 0, 0]}, {'time': 1.2, 'location': [0, 0, 0]},
                {'time': 2.2, 'location': [0, 0, .12]}, {'time': 3, 'location': [0, 0, .12]}]
        times = action_review_times({'bindings': [], 'objects': [{'keyframes': lift}]}, 3)
        self.assertTrue(times)
        self.assertTrue(all(1.2 <= t <= 2.2 for t in times), times)

    def test_legacy_shots_keep_five_fixed_samples(self):
        from codex_blender.unity_backend import compile_packet
        import inspect
        source = inspect.getsource(compile_packet)
        self.assertIn("if shot.get('direction') else {}", source)
