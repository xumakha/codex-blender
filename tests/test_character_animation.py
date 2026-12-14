"""Clip retiming for planted feet, crossfades and hand-reach IK requests (Python contract side)."""
import unittest

from codex_blender import mixamo
from codex_blender.models import AnimationClipUse, ReachUse, Shot
from codex_blender.unity_backend import travel_speed, validate_reaches


def mover(keys):
    return {'name': 'hero', 'kind': 'model', 'location': [0, 0, 0], 'keyframes': keys, 'assembly_metadata': {}}


class ClipOptionTests(unittest.TestCase):
    def test_new_clip_options_are_omitted_when_unset(self):
        use = AnimationClipUse(object='hero', clip='a'*24, end=2)
        dumped = use.model_dump(mode='json')
        self.assertNotIn('blend_in', dumped)
        self.assertNotIn('match_travel', dumped)
        tuned = AnimationClipUse(object='hero', clip='a'*24, end=2, blend_in=.3, match_travel=True)
        self.assertEqual(tuned.model_dump(mode='json')['blend_in'], .3)

    def test_travel_speed_follows_location_keys_horizontally(self):
        hero = mover([{'time': 0, 'location': [0, 0, 0]}, {'time': 2, 'location': [3, 4, 0]},
                      {'time': 4, 'location': [3, 4, 2]}])
        self.assertAlmostEqual(travel_speed(hero, 0, 2), 2.5, places=3)
        self.assertAlmostEqual(travel_speed(hero, 2, 4), 0, places=3)  # vertical only
        self.assertAlmostEqual(travel_speed(hero, 1, 2), 2.5, places=3)
        self.assertEqual(travel_speed(mover([]), 0, 2), 0)

    def test_match_travel_needs_a_locomotion_clip(self):
        objects = [{'name': 'hero', 'kind': 'model', 'assembly_metadata': {}}]
        use = AnimationClipUse(object='hero', clip='a'*24, end=2, match_travel=True)
        mixamo.validate_uses([use], objects, 3, known=[{'id': 'a'*24, 'human_motion': True, 'average_speed': 1.2}])
        # A Mixamo "in place" walk has no root speed but its stance foot travels.
        in_place = {'id': 'a'*24, 'human_motion': True, 'average_speed': .0097, 'stride_speed': 1.1}
        mixamo.validate_uses([use], objects, 3, known=[in_place])
        self.assertIs(mixamo.travels(in_place), True)
        self.assertIsNone(mixamo.travels({'average_speed': 0}))  # unmeasured: Unity falls back safely
        with self.assertRaisesRegex(ValueError, 'match_travel'):
            mixamo.validate_uses([use], objects, 3, known=[{'id': 'a'*24, 'human_motion': True,
                                                            'average_speed': 0, 'stride_speed': .23}])


class ReachTests(unittest.TestCase):
    def setUp(self):
        self.lookup = {'hero': {'name': 'hero', 'kind': 'model', 'assembly_metadata': {}},
                       'panel': {'name': 'panel', 'kind': 'model', 'assembly_metadata': {'nodes': ['button']}}}
        self.clips = [{'object': 'hero', 'start': 0, 'end': 2}, {'object': 'hero', 'start': 2, 'end': 4}]

    def reach(self, **change):
        value = {'object': 'hero', 'hand': 'RightHand', 'target': 'panel', 'node': 'button',
                 'start': 1, 'contact': 1.6, 'release': 2.4, 'end': 3}
        value.update(change)
        return ReachUse(**value).model_dump(mode='json')

    def test_times_must_be_ordered(self):
        with self.assertRaises(ValueError):
            ReachUse(object='hero', hand='LeftHand', target='panel', start=1, contact=.5, release=2, end=3)

    def test_valid_reach_spans_adjacent_clips(self):
        validate_reaches([self.reach()], self.lookup, self.clips, 4)

    def test_reach_needs_a_playing_clip_target_node_and_free_hand(self):
        cases = [
            ([self.reach()], [{'object': 'hero', 'start': 0, 'end': 1.5}], 'clip'),
            ([self.reach(node='lever')], self.clips, 'node'),
            ([self.reach(target='ghost')], self.clips, 'model'),
            ([self.reach(), self.reach(start=2.5, contact=2.8, release=2.9, end=3.5)], self.clips, 'cùng lúc'),
            ([self.reach()], [{'object': 'hero', 'start': 0, 'end': 4,
                               'grip': {'hand': 'RightHand', 'prop': 'cup'}}], 'grip'),
        ]
        for reaches, clips, hint in cases:
            with self.subTest(hint=hint), self.assertRaises(ValueError):
                validate_reaches(reaches, self.lookup, clips, 4)

    def test_shot_without_reaches_serializes_as_before(self):
        from codex_blender.models import Object
        shot = Shot(title='a', start=0, end=1, setting='s', actions=['x'],
                    objects=[Object(name='o', kind='model', asset='a.glb')])
        self.assertNotIn('reaches', shot.model_dump(mode='json'))


if __name__ == '__main__':
    unittest.main()
