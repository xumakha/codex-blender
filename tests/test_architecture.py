"""Parametric architecture expands into exact, outward-facing parts with real openings."""
import math
import unittest

from codex_blender.architecture import Bridge, Building, Stairs, Wall, expand
from codex_blender.asset_generation import GeneratedAssembly


def vec(a, b):
    return [y-x for x, y in zip(a, b)]


def cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def box(part):
    xs = [[v[i] + part['location'][i] for v in part['mesh']['vertices']] for i in range(3)]
    return [min(x) for x in xs], [max(x) for x in xs]


def meshes(items):
    return [i for i in items if i['kind'] == 'mesh']


def overlap(a, b, eps=1e-4):
    return all(a[0][i] < b[1][i]-eps and b[0][i] < a[1][i]-eps for i in range(3))


class ArchitectureTests(unittest.TestCase):
    def house(self, **change):
        value = dict(kind='building', name='house', width=6, depth=5, floors=2,
                     openings=[{'wall': 'front', 'kind': 'door', 'offset': -1, 'width': 1, 'height': 2.1},
                               {'wall': 'front', 'kind': 'window', 'offset': 1.5, 'width': 1.2, 'height': 1},
                               {'wall': 'left', 'kind': 'window', 'floor': 2, 'width': 1, 'height': 1}])
        value.update(change)
        return Building(**value)

    def assert_outward(self, items):
        for part in meshes(items):
            vertices = part['mesh']['vertices']
            centroid = [sum(v[i] for v in vertices)/len(vertices) for i in range(3)]
            for face in part['mesh']['faces']:
                points = [vertices[i] for i in face]
                normal = cross(vec(points[0], points[1]), vec(points[0], points[2]))
                center = [sum(p[i] for p in points)/len(points) for i in range(3)]
                self.assertGreater(sum(n*c for n, c in zip(normal, vec(centroid, center))), 0,
                                   f'{part["name"]} face {face} points inward (Unity would cull it)')

    def test_every_generated_solid_faces_outward(self):
        for roof in ('gable', 'hip', 'flat'):
            with self.subTest(roof=roof):
                self.assert_outward(expand(self.house(roof=roof)))
        self.assert_outward(expand(Stairs(kind='stairs', name='steps', steps=5)))
        self.assert_outward(expand(Bridge(kind='bridge', name='bridge', span=12, piers=2, arch=True)))
        self.assert_outward(expand(Wall(kind='wall', name='w', length=4,
                                        openings=[{'wall': 'front', 'kind': 'window', 'width': 1, 'height': 1}])))

    def test_openings_are_real_holes_and_walls_close_elsewhere(self):
        parts = expand(self.house())
        names = [p['name'] for p in parts]
        self.assertEqual(names[0], 'house')
        self.assertLess(names.index('house_foundation'), names.index('house_roof'))
        solid = [box(p) for p in meshes(parts) if 'wall_front_1' in p['name']
                 and '_door_' not in p['name'] and '_window_' not in p['name']]
        door_hole = ([-1.5+.01, -2.5, .2+.01], [-.5-.01, -2.3, .2+2.1-.01])
        self.assertFalse([b for b in solid if overlap(b, door_hole)])
        # The front wall still covers its full width outside the openings, floor to top plate.
        self.assertAlmostEqual(min(b[0][0] for b in solid), -3, places=4)
        self.assertAlmostEqual(max(b[1][0] for b in solid), 3, places=4)
        self.assertAlmostEqual(max(b[1][2] for b in solid), .2+2.8, places=4)
        door = next(p for p in parts if p['name'].startswith('house_wall_front_1_door'))
        self.assertAlmostEqual(door['location'][0], -1.5, places=4)  # hinge pivot on the left jamb

    def test_side_walls_fit_between_front_and_back(self):
        parts = meshes(expand(self.house(openings=[])))
        boxes = {p['name']: box(p) for p in parts if '_wall_' in p['name'] and p['name'].endswith('_1_pier_1')}
        for a in boxes:
            for b in boxes:
                if a < b:
                    self.assertFalse(overlap(boxes[a], boxes[b]), (a, b))

    def test_invalid_openings_are_repairable_errors(self):
        bad = [
            [{'wall': 'front', 'kind': 'window', 'offset': 2.8, 'width': 1, 'height': 1}],
            [{'wall': 'front', 'kind': 'window', 'offset': 0, 'width': 1, 'height': 1},
             {'wall': 'front', 'kind': 'window', 'offset': .5, 'width': 1, 'height': 1}],
            [{'wall': 'front', 'kind': 'door', 'floor': 2}],
            [{'wall': 'front', 'kind': 'window', 'floor': 3}],
            [{'wall': 'front', 'kind': 'window', 'sill': 1.5, 'height': 1.5}],
        ]
        for openings in bad:
            with self.subTest(openings=openings), self.assertRaises(ValueError):
                expand(self.house(openings=openings))

    def test_stairs_and_bridge_dimensions(self):
        steps = meshes(expand(Stairs(kind='stairs', name='s', steps=6, rise=.18, run=.3, width=1.2)))
        self.assertEqual(len(steps), 6)
        self.assertAlmostEqual(max(box(p)[1][2] for p in steps), 6*.18, places=4)
        self.assertAlmostEqual(max(box(p)[1][1] for p in steps), 6*.3, places=4)
        bridge = expand(Bridge(kind='bridge', name='b', span=10, deck_height=2, piers=2))
        deck = box(next(p for p in bridge if p['name'] == 'b_deck'))
        self.assertAlmostEqual(deck[1][2], 2, places=4)
        self.assertAlmostEqual(deck[1][0] - deck[0][0], 10, places=4)
        piers = [box(p) for p in bridge if p['name'].startswith('b_pier_')]
        self.assertEqual(len(piers), 2)
        self.assertTrue(all(abs(b[1][2] - deck[0][2]) < 1e-4 and b[0][2] == 0 for b in piers))

    def test_assembly_expands_once_and_rejects_name_collisions(self):
        data = {'description': 'house', 'objects': [{'name': 'tree', 'kind': 'cube'}],
                'structures': [self.house().model_dump(mode='json')]}
        assembly = GeneratedAssembly.model_validate(data)
        again = GeneratedAssembly.model_validate(assembly.model_dump(mode='json'))
        self.assertEqual(len(again.objects), len(assembly.objects))
        self.assertNotIn('structures', assembly.model_dump(mode='json'))
        data['objects'].append({'name': 'house_roof', 'kind': 'cube'})
        with self.assertRaises(ValueError):
            GeneratedAssembly.model_validate(data)

    def test_hip_roof_on_square_plan_is_a_pyramid(self):
        roof = next(p for p in expand(self.house(width=5, depth=5, roof='hip', openings=[])) if p['name'] == 'house_roof')
        self.assertEqual(len(roof['mesh']['vertices']), 5)
        apex = max(v[2] for v in roof['mesh']['vertices'])
        self.assertAlmostEqual(apex, .2 + 2*2.8 + 2.75*math.tan(math.radians(30)), places=3)


if __name__ == '__main__':
    unittest.main()
