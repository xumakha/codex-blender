"""Parametric architecture: buildings with real openings, roofs, stairs, bridges and walls.

The planner states dimensions and openings; this module emits exact mesh parts (Z-up meters, front -Y)
named in construction order under one parent empty. Walls are split around doors and windows instead of
using booleans, so every opening is a real hole and every part keeps a measurable box for spatial checks.
"""
import math
from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from .models import Color, Model, Number, Vec3

Side = Literal['front', 'back', 'left', 'right']


class Opening(Model):
    wall: Side
    kind: Literal['door', 'window']
    # Centre offset along the wall from its middle, meters (+ toward +X for front/back, +Y for left/right).
    offset: Number = 0
    width: Number = Field(default=.9, gt=.2, le=6)
    height: Number = Field(default=2.0, gt=.2, le=6)
    # Bottom of a window above the floor; doors always start at the floor.
    sill: Number = Field(default=.9, ge=0, le=4)
    floor: int = Field(default=1, ge=1, le=12)


class Palette(Model):
    foundation: Color = '#9C9184'
    wall: Color = '#E9D9BF'
    floor: Color = '#B89871'
    roof: Color = '#B5553C'
    trim: Color = '#7A5236'
    glass: Color = '#A8D8F0'


class Building(Model):
    kind: Literal['building']
    name: str = Field(min_length=1, max_length=60)
    location: Vec3 = (0, 0, 0)
    yaw: Number = 0
    width: Number = Field(gt=1, le=60)
    depth: Number = Field(gt=1, le=60)
    floors: int = Field(default=1, ge=1, le=12)
    floor_height: Number = Field(default=2.8, ge=2.2, le=6)
    wall_thickness: Number = Field(default=.2, ge=.08, le=.6)
    foundation_height: Number = Field(default=.2, ge=0, le=1.5)
    roof: Literal['gable', 'hip', 'flat', 'none'] = 'gable'
    roof_pitch: Number = Field(default=30, ge=5, le=60)
    overhang: Number = Field(default=.25, ge=0, le=1.5)
    openings: list[Opening] = Field(default_factory=list, max_length=40)
    palette: Palette = Field(default_factory=Palette)


class Stairs(Model):
    kind: Literal['stairs']
    name: str = Field(min_length=1, max_length=60)
    location: Vec3 = (0, 0, 0)
    yaw: Number = 0
    width: Number = Field(default=1, gt=.4, le=10)
    rise: Number = Field(default=.17, ge=.1, le=.25)
    run: Number = Field(default=.28, ge=.2, le=.5)
    steps: int = Field(default=8, ge=1, le=40)
    color: Color = '#A79E92'


class Bridge(Model):
    kind: Literal['bridge']
    name: str = Field(min_length=1, max_length=60)
    location: Vec3 = (0, 0, 0)
    yaw: Number = 0
    span: Number = Field(gt=2, le=200)
    width: Number = Field(default=3, gt=.8, le=30)
    deck_height: Number = Field(default=1.5, ge=.2, le=40)
    deck_thickness: Number = Field(default=.3, ge=.1, le=2)
    piers: int = Field(default=1, ge=0, le=20)
    railings: bool = True
    arch: bool = False
    deck_color: Color = '#8D8479'
    structure_color: Color = '#A79E92'
    rail_color: Color = '#7A5236'


class Wall(Model):
    kind: Literal['wall']
    name: str = Field(min_length=1, max_length=60)
    location: Vec3 = (0, 0, 0)
    yaw: Number = 0
    length: Number = Field(gt=.2, le=100)
    height: Number = Field(default=2.5, gt=.2, le=20)
    thickness: Number = Field(default=.2, ge=.05, le=1)
    openings: list[Opening] = Field(default_factory=list, max_length=20)
    color: Color = '#E9D9BF'
    glass: Color = '#A8D8F0'
    trim: Color = '#7A5236'

    @model_validator(mode='after')
    def front_only(self):
        if any(o.wall != 'front' or o.floor != 1 for o in self.openings):
            raise ValueError("A standalone wall's openings use wall='front' and floor=1")
        return self


Structure = Annotated[Union[Building, Stairs, Bridge, Wall], Field(discriminator='kind')]

BOX_FACES = [[3, 2, 1, 0], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]


def _mesh(name, vertices, faces, location, color, *, parent, rotation=(0, 0, 0), transmission=0, roughness=.85):
    return {'name': name, 'kind': 'mesh', 'parent': parent, 'location': [round(v, 5) for v in location],
            'rotation': list(rotation), 'scale': [1, 1, 1], 'color': color, 'metallic': 0, 'roughness': roughness,
            'transmission': transmission,
            'mesh': {'vertices': [[round(c, 5) for c in v] for v in vertices], 'faces': faces}}


def _box(name, low, high, color, *, parent, pivot=None, **extra):
    """Axis-aligned box from low to high (parent-local). pivot moves the origin (e.g. a door hinge)."""
    origin = pivot or [(a+b)/2 for a, b in zip(low, high)]
    lo = [a-o for a, o in zip(low, origin)]
    hi = [b-o for b, o in zip(high, origin)]
    vertices = [[lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]], [hi[0], hi[1], lo[2]], [lo[0], hi[1], lo[2]],
                [lo[0], lo[1], hi[2]], [hi[0], lo[1], hi[2]], [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]]]
    return _mesh(name, vertices, BOX_FACES, origin, color, parent=parent, **extra)


def _wall_parts(prefix, length, height, thickness, openings, z0, frame, colors, parent):
    """A wall along local +X centred at 0, split around openings. frame maps (u, v, z) -> parent coords
    where u runs along the wall and v across it; returns boxes in construction order."""
    half = length/2
    spans = []
    for o in sorted(openings, key=lambda o: o.offset):
        bottom = 0 if o.kind == 'door' else o.sill
        a, b = o.offset - o.width/2, o.offset + o.width/2
        if a < -half + .1 or b > half - .1:
            raise ValueError(f'{prefix}: opening at offset {o.offset:g} m does not fit inside the {length:g} m wall')
        if bottom + o.height > height - .1:
            raise ValueError(f'{prefix}: {o.kind} is taller than the {height:g} m storey allows')
        if spans and a < spans[-1][1] + .1:
            raise ValueError(f'{prefix}: openings overlap or leave less than 0.1 m of wall between them')
        spans.append((a, b, bottom, bottom + o.height, o))
    parts, cursor = [], -half

    def piece(name, u0, u1, z_low, z_high, color, **extra):
        (x0, y0), (x1, y1) = frame(u0, -thickness/2), frame(u1, thickness/2)
        low = [min(x0, x1), min(y0, y1), z0 + z_low]
        high = [max(x0, x1), max(y0, y1), z0 + z_high]
        parts.append(_box(name, low, high, color, parent=parent, **extra))

    for index, (a, b, bottom, top, o) in enumerate(spans, 1):
        if a - cursor > 1e-6:
            piece(f'{prefix}_pier_{index}', cursor, a, 0, height, colors['wall'])
        if bottom > 1e-6:
            piece(f'{prefix}_sill_{index}', a, b, 0, bottom, colors['wall'])
        piece(f'{prefix}_lintel_{index}', a, b, top, height, colors['wall'])
        if o.kind == 'window':
            piece(f'{prefix}_window_{index}', a, b, bottom, top, colors['glass'], transmission=.6, roughness=.1)
        else:
            # Door leaf hinged on its left edge so a rotation about Z opens it.
            (hx, hy) = frame(a, 0)
            leaf_low, leaf_high = list(frame(a, -thickness*.3)), list(frame(b - .01, thickness*.3))
            low = [min(leaf_low[0], leaf_high[0]), min(leaf_low[1], leaf_high[1]), z0]
            high = [max(leaf_low[0], leaf_high[0]), max(leaf_low[1], leaf_high[1]), z0 + top - .01]
            parts.append(_box(f'{prefix}_door_{index}', low, high, colors['trim'], parent=parent,
                              pivot=[hx, hy, z0]))
        cursor = b
    if half - cursor > 1e-6:
        piece(f'{prefix}_pier_{len(spans)+1}', cursor, half, 0, height, colors['wall'])
    return parts


def _building(s):
    root = s.name
    c = s.palette.model_dump()
    w, d, t = s.width, s.depth, s.wall_thickness
    parts = []
    if s.foundation_height > 0:
        parts.append(_box(f'{root}_foundation', [-w/2-.05, -d/2-.05, 0], [w/2+.05, d/2+.05, s.foundation_height],
                          c['foundation'], parent=root))
    walls = {
        # u along the wall, v across; front/back span the full width, sides fit between them.
        'front': (w, lambda u, v: (u, -d/2 + t/2 + v)),
        'back': (w, lambda u, v: (u, d/2 - t/2 + v)),
        'left': (d - 2*t, lambda u, v: (-w/2 + t/2 + v, u)),
        'right': (d - 2*t, lambda u, v: (w/2 - t/2 + v, u)),
    }
    for o in s.openings:
        if o.floor > s.floors:
            raise ValueError(f'{root}: opening on floor {o.floor} but the building has {s.floors}')
    for level in range(1, s.floors + 1):
        z = s.foundation_height + (level-1)*s.floor_height
        parts.append(_box(f'{root}_floor_{level}', [-w/2+t, -d/2+t, z], [w/2-t, d/2-t, z+.12], c['floor'], parent=root))
        for side, (length, frame) in walls.items():
            openings = [o for o in s.openings if o.wall == side and o.floor == level]
            if level > 1 and any(o.kind == 'door' for o in openings):
                raise ValueError(f'{root}: doors belong on floor 1; use windows above')
            parts += _wall_parts(f'{root}_wall_{side}_{level}', length, s.floor_height, t, openings, z, frame, c, root)
    top = s.foundation_height + s.floors*s.floor_height
    o = s.overhang
    x0, x1, y0, y1 = -w/2-o, w/2+o, -d/2-o, d/2+o
    if s.roof == 'flat':
        parts.append(_box(f'{root}_roof', [x0, y0, top], [x1, y1, top+.2], c['roof'], parent=root))
    elif s.roof in ('gable', 'hip'):
        rise = (d/2 + o)*math.tan(math.radians(s.roof_pitch))
        inset = 0 if s.roof == 'gable' else min((d/2 + o), (w/2 + o))
        ridge = [[x0 + inset, 0, top + rise], [x1 - inset, 0, top + rise]]
        if s.roof == 'hip' and ridge[0][0] >= ridge[1][0]:
            ridge = [[0, 0, top + rise]]
        eaves = [[x0, y0, top], [x1, y0, top], [x1, y1, top], [x0, y1, top]]
        if len(ridge) == 2:
            vertices = eaves + ridge          # 0..3 eaves, 4 ridge left, 5 ridge right
            faces = [[3, 2, 1, 0], [0, 1, 5, 4], [2, 3, 4, 5], [3, 0, 4], [1, 2, 5]]
        else:
            vertices = eaves + ridge          # pyramid
            faces = [[3, 2, 1, 0], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]]
        parts.append(_mesh(f'{root}_roof', vertices, faces, (0, 0, 0), c['roof'], parent=root))
        if s.roof == 'gable':
            # Gable end walls close the triangle between the top plate and the roof.
            inner = rise*(d/2)/(d/2 + o)
            for side, x in (('left', -w/2 + t/2), ('right', w/2 - t/2)):
                tri = [[x - t/2, -d/2, top], [x - t/2, d/2, top], [x - t/2, 0, top + inner],
                       [x + t/2, -d/2, top], [x + t/2, d/2, top], [x + t/2, 0, top + inner]]
                parts.append(_mesh(f'{root}_gable_{side}', tri, [[2, 1, 0], [3, 4, 5], [1, 4, 3, 0], [2, 5, 4, 1], [0, 3, 5, 2]],
                                   (0, 0, 0), c['wall'], parent=root))
    return parts


def _stairs(s):
    parts = []
    for i in range(s.steps):
        parts.append(_box(f'{s.name}_step_{i+1}', [-s.width/2, i*s.run, 0], [s.width/2, (i+1)*s.run, (i+1)*s.rise],
                          s.color, parent=s.name))
    return parts


def _bridge(s):
    root, half, hw = s.name, s.span/2, s.width/2
    deck_low = s.deck_height - s.deck_thickness
    parts = [_box(f'{root}_abutment_left', [-half-.6, -hw, 0], [-half, hw, s.deck_height], s.structure_color, parent=root),
             _box(f'{root}_abutment_right', [half, -hw, 0], [half+.6, hw, s.deck_height], s.structure_color, parent=root)]
    for i in range(s.piers):
        x = -half + s.span*(i+1)/(s.piers+1)
        parts.append(_box(f'{root}_pier_{i+1}', [x-.25, -hw*.8, 0], [x+.25, hw*.8, deck_low], s.structure_color, parent=root))
    if s.arch:
        segments, radius_rise = 10, max(.3, deck_low*.7)
        for i in range(segments):
            a0, a1 = math.pi*i/segments, math.pi*(i+1)/segments
            p0 = (-half*math.cos(a0), radius_rise*math.sin(a0))
            p1 = (-half*math.cos(a1), radius_rise*math.sin(a1))
            length = math.dist(p0, p1) + .02
            mid = ((p0[0]+p1[0])/2, (p0[1]+p1[1])/2)
            angle = math.degrees(math.atan2(p1[1]-p0[1], p1[0]-p0[0]))
            box = _box(f'{root}_arch_{i+1}', [-length/2, -hw*.7, -.12], [length/2, hw*.7, .12],
                       s.structure_color, parent=root)
            box['location'] = [round(mid[0], 5), 0, round(mid[1], 5)]
            box['rotation'] = [0, round(-angle, 4), 0]
            parts.append(box)
    parts.append(_box(f'{root}_deck', [-half, -hw, deck_low], [half, hw, s.deck_height], s.deck_color, parent=root))
    if s.railings:
        count = max(2, int(s.span) + 1)
        for side, y in (('left', -hw + .05), ('right', hw - .05)):
            for i in range(count):
                x = -half + s.span*i/(count-1)
                parts.append(_box(f'{root}_rail_post_{side}_{i+1}', [x-.04, y-.04, s.deck_height],
                                  [x+.04, y+.04, s.deck_height+.9], s.rail_color, parent=root))
            parts.append(_box(f'{root}_rail_{side}', [-half, y-.04, s.deck_height+.82], [half, y+.04, s.deck_height+.92],
                              s.rail_color, parent=root))
    return parts


def _wall(s):
    frame = lambda u, v: (u, v)  # noqa: E731
    colors = {'wall': s.color, 'glass': s.glass, 'trim': s.trim}
    return _wall_parts(s.name, s.length, s.height, s.thickness, s.openings, 0, frame, colors, s.name)


def expand(structure):
    """Parent empty followed by its parts in construction order (reveal them in this order)."""
    s = structure
    root = {'name': s.name, 'kind': 'empty', 'location': list(s.location), 'rotation': [0, 0, s.yaw],
            'scale': [1, 1, 1]}
    parts = {'building': _building, 'stairs': _stairs, 'bridge': _bridge, 'wall': _wall}[s.kind](s)
    return [root, *parts]


def expand_structures(data):
    """Model-validator hook: replace a `structures` list with expanded objects, once."""
    if not isinstance(data, dict) or not data.get('structures'):
        if isinstance(data, dict) and 'structures' in data:
            data = {k: v for k, v in data.items() if k != 'structures'}
        return data
    from pydantic import TypeAdapter
    adapter = TypeAdapter(Structure)
    objects = list(data.get('objects') or [])
    taken = {o.get('name') if isinstance(o, dict) else getattr(o, 'name', None) for o in objects}
    for raw in data['structures']:
        structure = adapter.validate_python(raw)
        for item in expand(structure):
            if item['name'] in taken:
                raise ValueError(f'Structure part name {item["name"]} collides with an existing object')
            taken.add(item['name'])
            objects.append(item)
    return {**{k: v for k, v in data.items() if k != 'structures'}, 'objects': objects}
