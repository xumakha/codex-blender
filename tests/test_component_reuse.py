import unittest

from codex_blender.component_reuse import primitive_key, reuse_prototype
from codex_blender.models import Object
from codex_blender.asset_preparation import model_counts


class ComponentReuseTests(unittest.TestCase):
    def test_custom_geometry_is_shared_across_names_materials_and_sizes(self):
        first=Object(name='first',kind='mesh',mesh={'revolve':{'profile':[[0,0],[1,0],[1,1]]}}).model_dump(mode='json')
        second={**first,'name':'second','color':'#ABCDEF','scale':[2,3,4]}
        self.assertEqual(primitive_key(first),primitive_key(second))
        instance=Object.model_validate(reuse_prototype(second,'shared/custom.glb'))
        self.assertIsNone(instance.mesh)
        self.assertEqual(instance.recolor,'#ABCDEF')

    def test_particles_share_geometry_despite_color_size_and_motion_groups(self):
        particles=[Object(name=f'particle_{i}',kind='sphere',color='#ff0000' if i%2 else '#00ffff',
                          location=(i,0,1),scale=(i+1,1,1)).model_dump(mode='json') for i in range(48)]
        self.assertEqual(len({primitive_key(p) for p in particles}),1)
        for particle in particles:
            instance=Object.model_validate(reuse_prototype(particle,'shared/sphere.glb'))
            self.assertEqual(instance.recolor,particle['color'])
            self.assertEqual(list(instance.location),particle['location'])
            self.assertEqual(list(instance.scale),particle['scale'])

    def test_distinct_geometry_keeps_distinct_prototypes(self):
        cube=Object(name='cube',kind='cube').model_dump(mode='json')
        sphere=Object(name='sphere',kind='sphere').model_dump(mode='json')
        beveled={**cube,'bevel':0.3}
        self.assertEqual(len({primitive_key(o) for o in [cube,sphere,beveled]}),3)
        self.assertIsNone(primitive_key({'kind':'model'}))

    def test_repeated_instances_preserve_count_parent_and_material(self):
        data=Object(name='particle',kind='sphere',parent='group',transmission=1,
                    metallic=0.2,roughness=0.1,repeat={'count':48,'offset':[1,0,0]}).model_dump(mode='json')
        instance=Object.model_validate(reuse_prototype(data,'shared/sphere.glb'))
        self.assertEqual(model_counts([Object(name='group',kind='empty'),instance]),{'shared/sphere.glb':48})
        self.assertEqual(instance.parent,'group')
        self.assertEqual(instance.transmission,1)
        self.assertEqual(instance.roughness,0.1)


if __name__=='__main__':
    unittest.main()
