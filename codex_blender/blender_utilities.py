"""Original geometry, placement and motion helpers. Safe to import without bpy.

No script execution. Mesh recipes are ordinary bounded data and remain editable.
Blender-only operations import bpy/mathutils lazily and operate on supplied objects.
"""
import math


def _finite(values):
    if any(not math.isfinite(v) or abs(v) > 100000 for v in values):
        raise ValueError('Geometry values must be finite and bounded')


def revolve_profile(profile, segments=32, *, angle=math.tau):
    """Revolve a closed radial/Z cross-section; partial angle caps a cutaway.

    Axis points are single vertices (not zero-area rings). Profiles are caller
    data, allowing unfamiliar silhouettes without adding subject-specific code.
    """
    profile = [tuple(p) for p in profile]
    if not 3 <= len(profile) <= 256 or not 3 <= segments <= 256:
        raise ValueError('Profile/segment budget exceeded')
    _finite([v for point in profile for v in point]+[angle])
    if any(r < 0 for r, z in profile) or not 0 < angle <= math.tau:
        raise ValueError('Invalid radius or revolution angle')
    full = math.isclose(angle, math.tau)
    count = segments if full else segments+1
    vertices, rings, faces = [], [], []
    for radius, height in profile:
        if radius == 0:
            rings.append([len(vertices)])
            vertices.append((0, 0, height))
        else:
            ring = []
            for i in range(count):
                a = angle*i/segments
                ring.append(len(vertices))
                vertices.append((radius*math.cos(a), radius*math.sin(a), height))
            rings.append(ring)
    for first, second in zip(rings, rings[1:]+rings[:1]):
        for i in range(segments):
            j = (i+1) % count
            indices = [first[i % len(first)], first[j % len(first)],
                       second[j % len(second)], second[i % len(second)]]
            polygon = list(dict.fromkeys(indices))
            if len(polygon) >= 3:
                faces.append(polygon)
    if not full:
        faces.append([ring[0] for ring in reversed(rings)])
        faces.append([ring[-1] for ring in rings])
    return {'vertices': vertices, 'faces': faces}


def hollow_vessel(radius, height, wall, *, base=None, segments=32, cutaway=False):
    base = wall if base is None else base
    _finite([radius, height, wall, base])
    if not 0 < wall < radius or not 0 < base < height:
        raise ValueError('Cavity requires positive wall, bottom and interior')
    return revolve_profile([(0, 0), (radius, 0), (radius, height),
                            (radius-wall, height), (radius-wall, base), (0, base)],
                           segments, angle=math.pi*1.5 if cutaway else math.tau)


def path_keyframes(points, duration, *, count=12):
    """Constant arc-length travel through an authored polyline; editable keys."""
    points = [tuple(p) for p in points]
    if not 2 <= len(points) <= 5000 or not 2 <= count <= 100 or not 0 < duration <= 3600:
        raise ValueError('Invalid path/timing budget')
    if any(len(p) != 3 for p in points):
        raise ValueError('Path points need three coordinates')
    _finite([v for p in points for v in p]+[duration])
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total <= 0:
        raise ValueError('Path must have length')
    keys = []
    for i in range(count):
        distance, index = total*i/(count-1), 0
        while index < len(lengths)-1 and distance > lengths[index]:
            distance -= lengths[index]
            index += 1
        mix = distance/lengths[index] if lengths[index] else 0
        keys.append({'time': duration*i/(count-1), 'location': [
            a+(b-a)*mix for a, b in zip(points[index], points[index+1])]})
    return keys


def evaluated_bounds(objects):
    import bpy
    from mathutils import Vector
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in objects:
        if obj.type not in {'MESH', 'CURVE', 'FONT'}:
            continue
        evaluated = obj.evaluated_get(graph)
        points.extend(evaluated.matrix_world@Vector(c) for c in evaluated.bound_box)
    if not points:
        raise ValueError('No evaluated geometry to measure')
    return tuple(tuple(fn(p[i] for p in points) for i in range(3)) for fn in (min, max))


def parent_keep_world(obj, parent):
    ancestor = parent
    while ancestor is not None:
        if ancestor == obj:
            raise ValueError('Parent cycle')
        ancestor = ancestor.parent
    world = obj.matrix_world.copy()
    obj.parent = parent
    obj.parent_type = 'OBJECT'
    obj.parent_bone = ''
    obj.matrix_world = world


def create_pivot(obj, position, name):
    import bpy
    from mathutils import Matrix
    _finite(position)
    pivot = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(pivot)
    parent, parent_type, parent_bone = obj.parent, obj.parent_type, obj.parent_bone
    pivot.parent, pivot.parent_type, pivot.parent_bone = parent, parent_type, parent_bone
    bpy.context.view_layer.update()
    pivot.matrix_world = Matrix.Translation(position)
    parent_keep_world(obj, pivot)
    return pivot


def align_anchors(obj, local_anchor, target, target_local_anchor):
    import bpy
    from mathutils import Vector
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    source = obj.evaluated_get(graph).matrix_world@Vector(local_anchor)
    destination = target.evaluated_get(graph).matrix_world@Vector(target_local_anchor)
    world = obj.matrix_world.copy()
    world.translation += destination-source
    obj.matrix_world = world
    bpy.context.view_layer.update()
    return (destination-source).length


def place_on_surface(obj, support, *, xy=None, gap=0):
    """Cast onto actual evaluated geometry, not the top of a containing AABB.

    This checks one vertical support point, not footprint stability or collision.
    It does not modify source geometry, rig or mesh data.
    """
    import bpy
    from mathutils import Vector
    _finite([gap])
    lower, upper = evaluated_bounds([obj, *obj.children_recursive])
    x, y = xy or ((lower[0]+upper[0])/2, (lower[1]+upper[1])/2)
    slo, shi = evaluated_bounds([support])
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = support.evaluated_get(graph)
    inverse = evaluated.matrix_world.inverted()
    origin = Vector((x, y, max(shi[2], upper[2])+1))
    direction = inverse.to_3x3()@Vector((0, 0, -1))
    hit, point, normal, face = evaluated.ray_cast(inverse@origin, direction.normalized())
    if not hit:
        raise ValueError('No actual surface under the declared support point')
    world_point = evaluated.matrix_world@point
    world_normal = evaluated.matrix_world.inverted().transposed().to_3x3()@normal
    if world_normal.normalized().z < .5:
        raise ValueError('Declared support point is not an upward supporting surface')
    matrix = obj.matrix_world.copy()
    matrix.translation.z += world_point.z+gap-lower[2]
    obj.matrix_world = matrix
    bpy.context.view_layer.update()
    return {'surface': tuple(world_point), 'face': face, 'gap': gap,
            'scope': 'single vertical support point; footprint/collision not established'}
