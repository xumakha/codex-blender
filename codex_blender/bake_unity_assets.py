"""Blender-only: export reusable prepared assemblies, never video scenes/frames."""
import json
import math
from pathlib import Path
import struct
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bpy
from mathutils import Quaternion, Vector
from geometry import expand_objects
from render_scene import add_object
from rigging import build_rigs
from codex_blender.jobs import write_json


def read_glb(path):
    raw = path.read_bytes()
    size = struct.unpack_from('<I', raw, 12)[0]
    document = json.loads(raw[20:20 + size])
    binary_offset = 20 + size + 8
    return document, raw[binary_offset:]


def rotations(document, binary, index):
    accessor = document['accessors'][index]
    view = document['bufferViews'][accessor['bufferView']]
    offset = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
    stride = view.get('byteStride', 16)
    return [struct.unpack_from('<4f', binary, offset + i * stride) for i in range(accessor['count'])]


def support_surfaces(meshes):
    """Measure horizontal upward faces; these are geometric candidates, not seat labels."""
    planes = {}
    for mesh in meshes:
        vertices = [mesh.matrix_world @ vertex.co for vertex in mesh.data.vertices]
        for polygon in mesh.data.polygons:
            points = [vertices[i] for i in polygon.vertices]
            normal = sum((a.cross(b) for a,b in zip(points,points[1:]+points[:1])),Vector())
            if normal.length < 1e-8 or normal.z/normal.length < .98:
                continue
            z = round(sum(p.z for p in points)/len(points),3)
            if max(abs(p.z-z) for p in points) > .006:
                continue
            area = normal.z/2
            bounds = [min(p.x for p in points),min(p.y for p in points),max(p.x for p in points),max(p.y for p in points)]
            previous = planes.setdefault(z,{'z':z,'area':0,'xy_bounds':bounds})
            previous['area'] += area
            previous['xy_bounds'] = [min(previous['xy_bounds'][i],bounds[i]) if i<2
                                     else max(previous['xy_bounds'][i],bounds[i]) for i in range(4)]
    return [{'z':p['z'],'area':round(p['area'],5),'xy_bounds':[round(v,5) for v in p['xy_bounds']]}
            for p in sorted(planes.values(),key=lambda p:p['area'],reverse=True)[:3]]


def bake(item, assets):
    output = Path(item['output'])
    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.frame_start, scene.frame_end = 1, 4
    objects = expand_objects(item['objects'])
    authored, cache = {}, {}
    for spec in objects:
        spec['keyframes'] = []
        authored[spec['name']] = add_object(spec, assets, None, cache)
    for spec in objects:
        if spec.get('parent'):
            authored[spec['name']].parent = authored[spec['parent']]
    bpy.context.view_layer.update()
    armatures = build_rigs(item['rigs'], authored, 30, 4)
    scene.frame_set(1)
    bpy.context.view_layer.update()
    selected = set(authored.values()) | set(armatures.values())
    selected |= {child for obj in list(selected) for child in obj.children_recursive}
    for obj in bpy.data.objects:
        obj.select_set(False)
    for obj in selected:
        obj.select_set(True)
    from codex_blender.asset_validation import validate_objects
    validation = validate_objects(selected, check_intersections=False, allow_planar=True)
    if validation['errors']:
        raise ValueError('Invalid reusable Unity assembly: ' + '; '.join(validation['errors']))
    points = [obj.matrix_world @ Vector(c) for obj in selected
              if obj.type == 'MESH' for c in obj.bound_box]
    bounds = [[min(p[i] for p in points) for i in range(3)],
              [max(p[i] for p in points) for i in range(3)]]
    spatial = {}
    for name, obj in authored.items():
        meshes = [child for child in [obj, *obj.children_recursive] if child.type == 'MESH' and child in selected]
        corners = [child.matrix_world @ Vector(c) for child in meshes for c in child.bound_box]
        spatial[name] = {'pivot': [round(v, 5) for v in obj.matrix_world.translation]}
        if corners:
            spatial[name]['bounds'] = [[round(min(p[i] for p in corners), 5) for i in range(3)],
                                       [round(max(p[i] for p in corners), 5) for i in range(3)]]
            spatial[name]['support_surfaces'] = support_surfaces(meshes)
    rig_geometry = {rig['name']: {bone['name']: {'head': bone['head'], 'tail': bone['tail'],
                    'objects': bone['objects'], 'attachments':bone.get('attachments',[])} for bone in rig['bones']} for rig in item['rigs']}
    from codex_blender.unity_assets import exported_node_aliases, probe_axis, validate_export_attributes, validate_joint_axes
    authored_names = {name: obj.name for name, obj in {**authored, **armatures}.items()}
    if item.get('metadata_only'):
        sidecar = output.with_suffix('.unity.json')
        previous = json.loads(sidecar.read_text(encoding='utf-8'))
        document, _ = read_glb(output)
        previous.update(spatial=spatial, spatial_version=2, rig_geometry=rig_geometry, validation=validation,
                        node_aliases=exported_node_aliases(document, authored_names))
        write_json(output.with_name('assembly.json'), {'objects': item['objects'], 'rigs': item['rigs']})
        write_json(sidecar, previous)
        print('Updated spatial metadata only:', item['name'], flush=True)
        return
    axes = {}
    # Calibrate each joint's local axes through Blender's glTF exporter. This
    # preserves rig roll and imported joint conventions rather than guessing axes.
    if armatures:
        for armature in armatures.values():
            armature.animation_data_clear()
            for bone in armature.pose.bones:
                bone.rotation_mode = 'XYZ'
                for frame in range(1, 5):
                    angle = [0., 0., 0.]
                    if frame > 1:
                        angle[frame - 2] = math.radians(10)
                    bone.rotation_euler = angle
                    bone.keyframe_insert(data_path='rotation_euler', frame=frame)
        scene.frame_set(1)
        calibration = Path(item['calibration'])
        bpy.ops.export_scene.gltf(filepath=str(calibration), export_format='GLB',
                                  export_animations=True, export_force_sampling=True,
                                  export_frame_range=True, export_skins=True, use_selection=True)
        doc, binary = read_glb(calibration)
        parents = {child: i for i, node in enumerate(doc.get('nodes', [])) for child in node.get('children', [])}
        for animation in doc.get('animations', []):
            for channel in animation['channels']:
                if channel['target']['path'] != 'rotation':
                    continue
                node_index = channel['target']['node']
                node = doc['nodes'][node_index]
                chain, cursor = [], node_index
                while cursor is not None:
                    chain.append(doc['nodes'][cursor].get('name', ''))
                    cursor = parents.get(cursor)
                rig = next((name for name in armatures if name in chain), None)
                if rig is None or node.get('name') not in armatures[rig].pose.bones:
                    continue
                sample = rotations(doc, binary, animation['samplers'][channel['sampler']]['output'])
                if len(sample) < 4:
                    continue  # Orphan rest-pose actions may also be exported.
                # glTFast changes handedness by reflecting glTF X.
                qs = [Quaternion((q[3], q[0], -q[1], -q[2])) for q in sample[:4]]
                axes[rig + '/' + node['name']] = [probe_axis(qs[0].inverted() @ q) for q in qs[1:]]
        expected = {name + '/' + bone.name for name, armature in armatures.items() for bone in armature.pose.bones}
        if expected - set(axes):
            raise ValueError('Incomplete joint calibration: ' + ', '.join(sorted(expected - set(axes))))
        validate_joint_axes(axes)
        for armature in armatures.values():
            armature.animation_data_clear()
            for bone in armature.pose.bones:
                bone.rotation_euler = (0, 0, 0)
    for obj in scene.objects:
        if obj.type != 'ARMATURE':
            obj.animation_data_clear()
    scene.frame_set(1)
    bpy.context.view_layer.update()
    partial = output.with_name(f'assembly.{uuid.uuid4().hex}.partial.glb')
    try:
        bpy.ops.export_scene.gltf(filepath=str(partial), export_format='GLB',
                                  export_animations=False, export_skins=True, use_selection=True)
        document, _ = read_glb(partial)
        validate_export_attributes(document)
        aliases = exported_node_aliases(document, authored_names)
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
    metadata = {'name': item['name'], 'bounds': bounds, 'bone_axes': axes, 'validation': validation,
                'node_aliases': aliases,
                'spatial': spatial, 'spatial_version':2, 'rig_geometry': rig_geometry,
                'nodes': [obj['name'] for obj in objects],
                'node_defaults': {obj['name']: {'visible': obj.get('visible', True),
                    'opacity': obj.get('opacity', 1)} for obj in objects},
                'rigs': {rig['name']: [bone['name'] for bone in rig['bones']] for rig in item['rigs']}}
    write_json(output.with_name('assembly.json'), {'objects': item['objects'], 'rigs': item['rigs']})
    write_json(output.with_suffix('.unity.json'), metadata)
    if item.get('save_blend'):
        bpy.ops.wm.save_as_mainfile(filepath=str(output.with_suffix('.blend')))
    print('Unity reusable asset:', item['name'], str(output), flush=True)


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    request = json.loads(Path(args[0]).read_text(encoding='utf-8'))
    for completed, item in enumerate(request['assets'], start=1):
        bake(item, Path(request['source_library']))
        if request.get('progress'):
            write_json(Path(request['progress']), {'token': request['token'], 'completed': completed})
