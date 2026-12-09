import copy
import json
import unittest

from codex_blender.models import Keyframe
from codex_blender.studio import strict_schema
from codex_blender.unity_planner import UnityLayout, UnityLayouts
from codex_blender.unity_motion_channels import (
    MotionChannels, ChannelUnityLayout, compact_layout, expand_layout)


def example_layout():
    return UnityLayout(shot_index=0, background='#BBCCDD', ambient=.7, lights=[], camera={},
        placements=[{'name': 'hero', 'requirement': 'inventor', 'location': [1, -2, 0],
                     'keyframes': [{'time': 0, 'visible': False}, {'time': .1, 'visible': True}]}],
        node_tracks=[{'object': 'hero', 'node': 'arm', 'rig': 'body', 'keyframes': [
            {'time': 0, 'rotation': [0, -15, 0], 'opacity': 1},
            {'time': 1, 'location': [.1, -.2, .3]}, {'time': 2},
            {'time': 3, 'rotation': [0, 1440, 0], 'opacity': .4},
            {'time': 4, 'visible': False}]}],
        labels=[{'name': 'label', 'text': 'Giữ nguyên lời', 'location': [0, 0, 2]}],
        bindings=[{'action_index': 0, 'objects': ['hero'], 'start': 0, 'end': 4}])


class MotionChannelTests(unittest.TestCase):
    def test_linear_round_trip_keeps_sparse_keys_turns_visibility_camera_and_bindings(self):
        original = example_layout()
        before = copy.deepcopy(original.model_dump())
        compact = compact_layout(original)
        restored = expand_layout(ChannelUnityLayout.model_validate_json(compact.model_dump_json()))
        self.assertEqual(restored, original)
        self.assertEqual(original.model_dump(), before)
        self.assertEqual(expand_layout(compact_layout(UnityLayouts(shots=[original]))).shots, [original])

    def test_schema_uses_numeric_rows_that_allow_negative_vector_components(self):
        schema = strict_schema(MotionChannels.model_json_schema())
        row = schema['properties']['rotation']['items']
        self.assertEqual(row['items']['type'], 'number')
        self.assertNotIn('minimum', row['items'])
        self.assertNotIn('prefixItems', json.dumps(schema))
        self.assertEqual(MotionChannels(rotation=[[0, -30, 0, 0]]).keyframes()[0].rotation, (-30, 0, 0))

    def test_smooth_preserves_contact_cues_and_uses_gentle_start_and_stop(self):
        motion = MotionChannels(location=[[0, 0, 0, 0], [2, 2, 0, 0], [3, 3, 1, 0]],
                                visible=[[0, 1], [2, 0]], easing='smooth')
        keys = {key.time: key for key in motion.keyframes()}
        for time, value in [(0, (0, 0, 0)), (2, (2, 0, 0)), (3, (3, 1, 0))]:
            self.assertEqual(keys[time].location, value)
        self.assertEqual(keys[1].location, (1, 0, 0))
        self.assertLess(keys[.25].location[0], .25)
        self.assertGreater(keys[1.75].location[0], 1.75)
        self.assertEqual([(key.time, key.visible) for key in keys.values() if key.visible is not None],
                         [(0, True), (2, False)])
        self.assertTrue(all(0 <= key.location[0] <= 3 for key in keys.values() if key.location))

    def test_baking_is_bounded_and_never_drops_explicit_key_poses(self):
        original = [[i/10, i, 0, 0] for i in range(100)]
        with self.assertLogs('codex_blender.unity_motion_channels', 'WARNING'):
            keys = MotionChannels(location=original, easing='smooth').keyframes()
        self.assertEqual(len(keys), 100)
        self.assertEqual([key.location[0] for key in keys], list(range(100)))
        shorter = MotionChannels(location=original[:30], rotation=[[.05, 0, 0, 0], [3, 0, 0, 90]],
                                 easing='smooth').keyframes()
        self.assertLessEqual(len(shorter), 100)
        by_time = {key.time: key for key in shorter}
        for time, x, y, z in original[:30]:
            self.assertEqual(by_time[time].location, (x, y, z))

    def test_invalid_channels_fail_before_rendering(self):
        invalid = [
            {'location': [[-1, 0, 0, 0]]}, {'rotation': [[3601, 0, 0, 0]]},
            {'location': [[0, 0, 0, float('nan')]]},
            {'location': [[1, 0, 0, 0], [0, 0, 0, 0]]},
            {'rotation': [[0, 0, 0, 0], [0, 1, 0, 0]]},
            {'scale': [[0, 0, 1, 1]]}, {'scale': [[0, -1, 1, 1]]},
            {'visible': [[0, .5]]}, {'opacity': [[0, 1.1]]},
            {'holds': [float('inf')]},
            {'location': [[i, 0, 0, 0] for i in range(100)], 'holds': [100]},
        ]
        for data in invalid:
            with self.subTest(data=str(data)[:80]), self.assertRaises(ValueError):
                MotionChannels.model_validate(data)
        value = compact_layout(example_layout())
        value.node_tracks[0].motion = MotionChannels()
        with self.assertRaises(ValueError):
            expand_layout(value)

    def test_rotation_only_tracks_reduce_expanded_output_without_loss(self):
        keys = [Keyframe(time=i/5, rotation=(i, -i, 0)) for i in range(30)]
        channels = MotionChannels.from_keyframes(keys)
        old = json.dumps([key.model_dump(mode='json') for key in keys], separators=(',', ':'))
        self.assertLess(len(channels.model_dump_json()), len(old)*.4)
        self.assertEqual(channels.keyframes(), keys)


if __name__ == '__main__':
    unittest.main()
