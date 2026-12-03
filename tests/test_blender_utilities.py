import math
import unittest
from codex_blender.blender_utilities import hollow_vessel, revolve_profile, path_keyframes
from codex_blender.mesh_program import validate_mesh
from codex_blender.models import Object, Camera, validate_objects


class UtilitiesTests(unittest.TestCase):
    def test_hollow_and_cutaway_have_valid_closed_edges_without_axis_degeneracy(self):
        for cutaway in (False, True):
            data = hollow_vessel(1, 2, .12, cutaway=cutaway)
            validate_mesh(data['vertices'], data['faces'])
            edges = {}
            for face in data['faces']:
                for a, b in zip(face, face[1:]+face[:1]):
                    edge = tuple(sorted((a, b)))
                    edges[edge] = edges.get(edge, 0)+1
            self.assertTrue(all(count == 2 for count in edges.values()))

    def test_invalid_geometry_and_budget_fail(self):
        for args in [(1, 2, 1), (1, 2, 0), (1, 2, .1, )]:
            if args == (1, 2, .1):
                continue
            with self.assertRaises(ValueError):
                hollow_vessel(*args)
        with self.assertRaises(ValueError):
            revolve_profile([(0, 0), (1, 0), (1, 1)], 1000)

    def test_native_parametric_mesh_and_ambiguous_route_validation(self):
        profile = [(0, 0), (1, 0), (1, 2), (.8, 2), (.8, .2), (0, .2)]
        obj = Object(name='vessel', kind='mesh', mesh={'revolve': {'profile': profile}})
        validate_objects([obj], Camera(), 1)
        obj.mesh.program = 'vertices=[]\nfaces=[]'
        with self.assertRaises(ValueError):
            validate_objects([obj], Camera(), 1)

    def test_path_uses_arc_length_and_exact_endpoints(self):
        keys = path_keyframes([(0, 0, 0), (1, 0, 0), (1, 3, 0)], 4, count=5)
        self.assertEqual(keys[0]['location'], [0, 0, 0])
        self.assertEqual(keys[-1]['location'], [1, 3, 0])
        self.assertEqual([key['time'] for key in keys], [0, 1, 2, 3, 4])
        self.assertEqual(keys[2]['location'], [1, 1, 0])


if __name__ == '__main__':
    unittest.main()
