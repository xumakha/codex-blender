"""Exercise the geometry guard in a separate Blender process, never in the server."""
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


class AssetValidationTests(unittest.TestCase):
    def test_real_meshes_allow_valid_surfaces_only_when_requested(self):
        script = textwrap.dedent('''
            import bpy
            from codex_blender.asset_validation import validate_objects

            bpy.ops.wm.read_factory_settings(use_empty=True)
            material=bpy.data.materials.new('Surface material')
            def mesh(name,vertices,faces):
                data=bpy.data.meshes.new(name)
                data.from_pydata(vertices,[],faces)
                data.update()
                obj=bpy.data.objects.new(name,data)
                bpy.context.scene.collection.objects.link(obj)
                data.materials.append(material)
                return obj
            def check(obj,**options):
                return validate_objects([obj],check_intersections=False,**options)

            plane=mesh('water',[(0,0,0),(2,0,0),(2,3,0),(0,3,0)],[(0,1,2,3)])
            assert 'water: zero volume bounds' in check(plane)['errors']
            allowed=check(plane,allow_planar=True)
            assert not allowed['errors'],allowed
            assert 'water: planar surface (zero thickness)' in allowed['warnings']
            assert not plane.modifiers and all(v.co.z==0 for v in plane.data.vertices)

            vertical=mesh('vertical',[(0,0,0),(0,2,0),(0,2,3),(0,0,3)],[(0,1,2,3)])
            assert not check(vertical,allow_planar=True)['errors']
            tiny=mesh('tiny',[(0,0,0),(.001,0,0),(0,.001,0)],[(0,1,2)])
            assert not check(tiny,allow_planar=True)['errors']

            line=mesh('line',[(0,0,0),(1,1,0),(2,2,0)],[(0,1,2)])
            assert 'line: zero volume bounds' in check(line,allow_planar=True)['errors']
            empty=mesh('empty',[],[])
            assert 'empty: empty mesh' in check(empty,allow_planar=True)['errors']
            collapsed=mesh('collapsed',[(0,0,0)]*3,[(0,1,2)])
            assert 'collapsed: zero volume bounds' in check(collapsed,allow_planar=True)['errors']

            plane.data.materials.clear()
            assert 'water: missing material' in check(plane,allow_planar=True)['errors']
            plane.data.materials.append(material)
            plane.scale.x=-1
            assert 'water: invalid scale' in check(plane,allow_planar=True)['errors']
            plane.scale.x=0
            assert 'water: zero volume bounds' in check(plane,allow_planar=True)['errors']

            bpy.ops.mesh.primitive_cube_add()
            cube=bpy.context.object
            cube.data.materials.append(material)
            assert not check(cube)['errors']
            assert not check(cube,allow_planar=True)['errors']
            assert not check(cube,allow_planar=True)['warnings']
            print('Validated planar, solid, empty, line, collapsed, material and scale cases')
        ''')
        result = subprocess.run([sys.executable,'-c',script],
            cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,
            encoding='utf-8',errors='replace',timeout=90)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)


if __name__=='__main__':
    unittest.main()
