"""Blender-only: render a compiled Frame Studio packet (unity-scene.json) with Eevee.

Run inside Blender: blender -b --factory-startup --python eevee_render.py -- request.json
The packet is the same canonical scene Unity renders: placements, keyframes, node tracks, camera and lights.
Sampling mirrors FrameStudioTimeline.Sample: linear vectors/numbers, stepped visibility, delta node tracks.
Humanoid clips (Mixamo) have no Blender player; they are reported as unsupported, never silently faked.
"""
import json
import math
import struct
import sys
import time
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timeline_sampling import value_at  # noqa: E402


# Calibrated once against Unity reference frames of the same packet (URP: flat ambient, energy/1200 lights).
AMBIENT_SCALE = .45
ENERGY_SCALE = .55


def hex_color(value, alpha=1.0):
    value = (value or '#FFFFFF').lstrip('#')
    srgb = [int(value[i:i+2], 16)/255 for i in (0, 2, 4)]
    linear = [c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4 for c in srgb]
    return (*linear, alpha)


COMPANIONS = {}


class Prototypes:
    """Each GLB is imported once; instances are linked copies with remapped parents and armatures."""

    def __init__(self, root):
        self.root = Path(root)
        self.cache = {}
        self.hidden = bpy.data.collections.new('Frame Studio prototypes')
        bpy.context.scene.collection.children.link(self.hidden)
        self.hidden.hide_render = self.hidden.hide_viewport = True

    def get(self, asset):
        if asset not in self.cache:
            before = set(bpy.data.objects)
            options = {'filepath': str((self.root/asset).resolve())}
            if 'disable_bone_shape' in bpy.ops.import_scene.gltf.get_rna_type().properties.keys():
                options['disable_bone_shape'] = True  # no icosphere bone-display meshes in renders
            bpy.ops.import_scene.gltf(**options)
            created = [o for o in bpy.data.objects if o not in before]
            shapes = {b.custom_shape for o in created if o.type == 'ARMATURE' for b in o.pose.bones if b.custom_shape}
            created = [o for o in created if o not in shapes]
            # glTF skinned nodes import as an empty plus a mesh object under the armature; Unity keeps the
            # renderer on the node itself, so hiding that node must also hide its skinned mesh.
            raw = (self.root/asset).read_bytes()
            document = json.loads(raw[20:20+struct.unpack_from('<I', raw, 12)[0]])
            nodes = document.get('nodes', [])
            parent_of = {c: i for i, n in enumerate(nodes) for c in n.get('children', [])}
            by_object = {o.name: o for o in created}
            companions = {}
            for index, node in enumerate(nodes):
                mesh = by_object.get(node.get('name'))
                if 'skin' not in node or mesh is None:
                    continue
                cursor = parent_of.get(index)
                while cursor is not None:
                    companions.setdefault(nodes[cursor].get('name'), []).append(mesh)
                    cursor = parent_of.get(cursor)
            names = {}
            for obj in created:
                original = obj.name
                obj.name = f'proto|{len(self.cache)}|{original}'
                names[obj] = original
                for collection in list(obj.users_collection):
                    collection.objects.unlink(obj)
                self.hidden.objects.link(obj)
            self.cache[asset] = (names, companions)
        return self.cache[asset]

    def instance(self, asset, prefix, collection):
        names, companions = self.get(asset)
        copies = {}
        for proto in names:
            copy = proto.copy()
            copy.name = f'{prefix}|{names[proto]}'
            collection.objects.link(copy)
            copies[proto] = copy
        for proto, copy in copies.items():
            if proto.parent in copies:
                copy.parent = copies[proto.parent]
                copy.matrix_parent_inverse = proto.matrix_parent_inverse.copy()
            for modifier in copy.modifiers:
                if modifier.type == 'ARMATURE' and modifier.object in copies:
                    modifier.object = copies[modifier.object]
        by_name = {names[proto]: copy for proto, copy in copies.items()}
        roots = [copy for proto, copy in copies.items() if proto.parent not in copies]
        for node, meshes in companions.items():
            if node in by_name:
                COMPANIONS.setdefault(by_name[node], []).extend(copies[m] for m in meshes if m in copies)
        return by_name, roots


class Binding:
    def __init__(self, target, data, delta, bone=None):
        self.target, self.data, self.delta, self.bone = target, data, delta, bone
        holder = bone if bone is not None else target
        if bone is None:
            loc, rot, scale = target.matrix_basis.decompose()
        else:
            loc, rot, scale = Vector(), Quaternion(), Vector((1, 1, 1))
        self.rest = (loc.copy(), rot.copy(), scale.copy())
        holder.rotation_mode = 'QUATERNION'

    def apply(self, at, hidden):
        d = self.data
        loc = Vector(value_at(d, 'location', at) or (0, 0, 0))
        deg = value_at(d, 'rotation', at) or (0, 0, 0)
        scale = Vector(value_at(d, 'scale', at) or (1, 1, 1))
        rot = Euler([math.radians(v) for v in deg], 'XYZ').to_quaternion()
        holder = self.bone if self.bone is not None else self.target
        if self.delta:
            r_loc, r_rot, r_scale = self.rest
            holder.location = r_loc + loc
            holder.rotation_quaternion = r_rot @ rot
            holder.scale = Vector([a*b for a, b in zip(r_scale, scale)])
        else:
            holder.location, holder.rotation_quaternion, holder.scale = loc, rot, scale
        visible = value_at(d, 'visible', at)
        opacity = value_at(d, 'opacity', at)
        if self.bone is None and (visible is False or (opacity is not None and opacity < .02)):
            hidden.add(self.target)


def build_world(shot):
    world = bpy.data.worlds.new('Frame Studio world')
    bpy.context.scene.world = world
    world.use_nodes = True
    nodes, links = world.node_tree.nodes, world.node_tree.links
    nodes.clear()
    out = nodes.new('ShaderNodeOutputWorld')
    path = nodes.new('ShaderNodeLightPath')
    lit = nodes.new('ShaderNodeBackground')
    seen = nodes.new('ShaderNodeBackground')
    mix = nodes.new('ShaderNodeMixShader')
    # Camera rays see the solid background; everything else gets flat ambient light (as in Unity).
    ambient = max(.05, min(2.0, shot.get('ambient', .5)))
    lit.inputs['Color'].default_value = (1, 1, 1, 1)
    lit.inputs['Strength'].default_value = ambient*AMBIENT_SCALE
    seen.inputs['Color'].default_value = hex_color(shot.get('background'))
    links.new(path.outputs['Is Camera Ray'], mix.inputs['Fac'])
    links.new(lit.outputs['Background'], mix.inputs[1])
    links.new(seen.outputs['Background'], mix.inputs[2])
    links.new(mix.outputs['Shader'], out.inputs['Surface'])


def build_lights(shot, collection):
    for index, item in enumerate(shot.get('lights') or []):
        light = bpy.data.lights.new(f'Light {index}', 'AREA')
        light.energy = item.get('energy', 1000)*ENERGY_SCALE
        light.size = item.get('size', 2)
        light.color = hex_color(item.get('color'))[:3]
        obj = bpy.data.objects.new(f'Light {index}', light)
        collection.objects.link(obj)
        obj.location = item.get('location', (1, 1, 1))
        direction = Vector((0, 0, 0)) - obj.location
        obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()


def camera_at(camera, data, at, duration):
    keys = list(data.get('keyframes') or [])
    if not keys:
        keys = [{'time': 0, 'location': data['location'], 'target': data['target'], 'lens': data.get('lens'),
                 'ortho_scale': data.get('ortho_scale')}]
        if data.get('end_location'):
            keys.append({'time': duration, 'location': data['end_location'], 'target': data['target'],
                         'lens': data.get('lens'), 'ortho_scale': data.get('ortho_scale')})
    keys.sort(key=lambda k: k['time'])
    a = b = keys[0]
    for key in keys:
        if key['time'] <= at:
            a = key
        if key['time'] >= at:
            b = key
            break
    else:
        b = keys[-1]
    f = min(1.0, max(0.0, (at-a['time'])/max(1e-6, b['time']-a['time'])))
    lerp = lambda p, q: Vector([x+(y-x)*f for x, y in zip(p, q)])  # noqa: E731
    location, target = lerp(a['location'], b['location']), lerp(a['target'], b['target'])
    camera.location = location
    camera.rotation_euler = (target-location).to_track_quat('-Z', 'Y').to_euler()
    lens_a, lens_b = a.get('lens') or 45, b.get('lens') or 45
    camera.data.lens = lens_a+(lens_b-lens_a)*f
    if data.get('projection') == 'orthographic':
        camera.data.type = 'ORTHO'
        sa = a.get('ortho_scale') or data.get('ortho_scale') or 10
        sb = b.get('ortho_scale') or data.get('ortho_scale') or 10
        camera.data.ortho_scale = sa+(sb-sa)*f
    camera.data.sensor_fit = 'AUTO'
    camera.data.sensor_width = 36
    camera.data.clip_start, camera.data.clip_end = .05, 2000


def find_node(instance, name):
    return instance.get(name)


def build_shot(shot, packet, root, notes):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    COMPANIONS.clear()
    scene = bpy.context.scene
    collection = scene.collection
    prototypes = Prototypes(root)
    wrappers, instances, bindings = {}, {}, []
    for item in shot['objects']:
        name = item['name']
        wrapper = bpy.data.objects.new(name, None)
        collection.objects.link(wrapper)
        wrappers[name] = wrapper
        if item['kind'] == 'model':
            by_name, roots = prototypes.instance(item['asset'], name, collection)
            for obj in roots:
                obj.parent = wrapper
                obj.matrix_parent_inverse = Matrix.Identity(4)
            metadata = item.get('assembly_metadata') or {}
            for logical, exported in (metadata.get('node_aliases') or {}).items():
                if exported in by_name and logical not in by_name:
                    by_name[logical] = by_name[exported]
            instances[name] = by_name
            for node, data in (metadata.get('node_defaults') or {}).items():
                if node in by_name:
                    defaults = {**data, 'location': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'keyframes': []}
                    bindings.append(Binding(by_name[node], defaults, True))
        elif item['kind'] == 'text':
            curve = bpy.data.curves.new(name+' text', 'FONT')
            curve.body = item.get('text', '')
            curve.align_x, curve.align_y = 'CENTER', 'CENTER'
            text = bpy.data.objects.new(name+' text', curve)
            collection.objects.link(text)
            text.parent = wrapper
            material = bpy.data.materials.new(name+' text')
            material.use_nodes = True
            material.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = hex_color(item.get('color'))
            curve.materials.append(material)
            notes.add('text labels use Blender fonts; size and font may differ from Unity TextMesh')
        bindings.append(Binding(wrapper, item, False))
    for item in shot['objects']:
        if item.get('parent'):
            wrappers[item['name']].parent = wrappers[item['parent']]
    for track in shot.get('node_tracks') or []:
        nodes = instances.get(track['object']) or {}
        data = {'location': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'keyframes': track['keyframes']}
        if track.get('rig'):
            armature = nodes.get(track['rig'])
            bone = armature.pose.bones.get(track['node']) if armature and armature.type == 'ARMATURE' else None
            if bone is None:
                raise ValueError(f"Missing joint {track['rig']}/{track['node']} on {track['object']}")
            bindings.append(Binding(armature, data, True, bone=bone))
        else:
            target = nodes.get(track['node'])
            if target is None:
                raise ValueError(f"Missing asset node {track['node']} on {track['object']}")
            bindings = [b for b in bindings if not (b.target is target and b.delta and b.bone is None)]
            bindings.append(Binding(target, data, True))
    if shot.get('animation_clips'):
        notes.add('Humanoid (Mixamo) clips are not playable in Blender; those actors hold their rest pose')
    if shot.get('reaches'):
        notes.add('reach IK is Unity-only; Eevee frames show the unreached arm')
    build_world(shot)
    build_lights(shot, collection)
    camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    collection.objects.link(camera)
    scene.camera = camera
    return scene, wrappers, bindings, camera


def descendants(obj):
    yield obj
    for extra in COMPANIONS.get(obj, []):
        yield from descendants(extra)
    for child in obj.children:
        yield from descendants(child)


def configure(scene, packet, samples):
    for engine in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
        try:
            scene.render.engine = engine
            break
        except TypeError:
            continue
    scene.render.resolution_x, scene.render.resolution_y = packet['width'], packet['height']
    scene.render.resolution_percentage = 100
    scene.render.fps = packet['fps']
    scene.render.image_settings.file_format = 'PNG'
    # Standard keeps the planned background colour exact (Unity has no tone mapping either).
    scene.view_settings.view_transform = 'Standard'
    try:
        scene.eevee.taa_render_samples = samples
    except AttributeError:
        pass


def sample(at, bindings, camera, shot, duration):
    hidden = set()
    for binding in bindings:
        binding.apply(at, hidden)
    for obj in bpy.context.scene.objects:
        obj.hide_render = False
    for obj in hidden:
        for child in descendants(obj):
            child.hide_render = True
    camera_at(camera, shot['camera'], at, duration)
    for obj in bpy.context.scene.objects:
        if obj.type == 'FONT':
            obj.rotation_euler = camera.rotation_euler


def main():
    request = json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text(encoding='utf-8'))
    packet = json.loads(Path(request['packet']).read_text(encoding='utf-8'))
    output, root, mode = Path(request['output']), request['assets_root'], request.get('mode', 'video')
    (output/'frames').mkdir(parents=True, exist_ok=True)
    (output/'review').mkdir(parents=True, exist_ok=True)
    notes, report = set(), {'shots': [], 'engine': 'eevee', 'samples': request.get('samples', 16)}
    started = time.perf_counter()
    for index, shot in enumerate(packet['shots']):
        build_started = time.perf_counter()
        scene, wrappers, bindings, camera = build_shot(shot, packet, root, notes)
        configure(scene, packet, request.get('samples', 16))
        built = time.perf_counter()
        duration, fps = shot['duration'], packet['fps']
        if mode == 'video':
            times = [(f/fps, output/'frames'/f"frame_{shot['start_frame']+f+1:04d}.png")
                     for f in range(shot['frame_count'])]
        else:
            fractions = [0, .25, .5, .75, .99]
            times = [(duration*f, output/'review'/f'shot_{index+1:02d}_{f:.2f}.png') for f in fractions]
            times += [(t, output/'review'/f'shot_{index+1:02d}_{t/duration:.3f}.png') for t in shot.get('review_times') or []]
        first = None
        for at, path in times:
            sample(at, bindings, camera, shot, duration)
            scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True)
            first = first or time.perf_counter()
        done = time.perf_counter()
        report['shots'].append({'shot': index+1, 'build_seconds': round(built-build_started, 2),
                                'first_frame_seconds': round(first-built, 2) if first else None,
                                'frames': len(times), 'render_seconds': round(done-built, 2)})
        print(f'EEVEE shot {index+1}: {len(times)} frames in {done-built:.1f}s', flush=True)
    report['total_seconds'] = round(time.perf_counter()-started, 2)
    report['notes'] = sorted(notes)
    (output/'eevee-report.json').write_text(json.dumps(report, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
