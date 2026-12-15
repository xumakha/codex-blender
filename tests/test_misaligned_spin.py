import math
import unittest

from codex_blender.unity_backend import misaligned_spin


def document(rotation, scale):
    return {'nodes': [{'name': 'wheel', 'rotation': rotation, 'scale': scale, 'mesh': 0}],
            'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}],
            'accessors': [{'min': [-1, -1, -1], 'max': [1, 1, 1]}]}


def spin(axis, degrees=2950):
    return {'keyframes': [{'time': 0, 'rotation': [0, 0, 0]},
                          {'time': 5, 'rotation': [degrees if i == axis else 0 for i in range(3)]}]}


QUARTER_Z = [0, 0, -math.sqrt(.5), math.sqrt(.5)]


class MisalignedSpinTest(unittest.TestCase):
    def test_wheel_rotated_at_rest_drops_assembly_axis_spin(self):
        wheel = document(QUARTER_Z, [.34, .13, .34])
        self.assertTrue(misaligned_spin(wheel, 'wheel', spin(1)))
        self.assertFalse(misaligned_spin(wheel, 'wheel', spin(2)))  # Blender Z -> local y, the axle.

    def test_short_turns_and_bulky_parts_are_kept(self):
        self.assertFalse(misaligned_spin(document(QUARTER_Z, [.34, .13, .34]), 'wheel', spin(1, 90)))
        self.assertFalse(misaligned_spin(document(QUARTER_Z, [1, .9, 1]), 'wheel', spin(1)))
        self.assertFalse(misaligned_spin(document(QUARTER_Z, [.34, .13, .34]), 'missing', spin(1)))


if __name__ == '__main__':
    unittest.main()
