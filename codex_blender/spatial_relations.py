"""Typed spatial relations resolved from measured assembly geometry.

The planner states intent ("cup on_top_of table", "girl beside desk, facing screen"); this module
computes world coordinates from the baked bounds and measured support surfaces, so placements
do not depend on hand-computed numbers. Pure Python: no bpy, Unity or topic rules.

Coordinates are Blender Z-up meters, front -Y; rotations are XYZ Euler degrees. A relation sets the
rest transform (t=0). Absolute location keys are shifted by the same correction so authored motion
keeps its shape. Side names follow the target's own axes as seen from its front:
right=+X, left=-X, front=-Y, back=+Y.
"""
import math
from typing import Literal

from pydantic import Field

from .models import Model

RelationKind = Literal['on_top_of', 'supported_by', 'inside', 'under', 'beside', 'in_front_of', 'behind',
                       'attached_to', 'connected_to', 'aligned_with', 'between']
Side = Literal['left', 'right', 'front', 'back', 'top', 'bottom']
SIDES = {'right': (1, 0, 0), 'left': (-1, 0, 0), 'front': (0, -1, 0), 'back': (0, 1, 0),
         'top': (0, 0, 1), 'bottom': (0, 0, -1)}
TOLERANCE = .02


class SpatialRelation(Model):
    relation: RelationKind
    target: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    second_target: str | None = Field(default=None, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    # Exact supplied node of the target whose measured surface or bounds to use.
    surface_node: str | None = Field(default=None, max_length=100)
    side: Side | None = None
    gap: float = Field(default=.05, ge=0, le=20)
    # Offset along the target's local X/Y after the relation, meters.
    offset: tuple[float, float] = (0, 0)
    # Turn to face this placement (yaw only); null keeps the authored rotation.
    face: str | None = Field(default=None, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')

    OMIT_IF_NONE = ('second_target', 'surface_node', 'side', 'face')


def rotation_matrix(degrees):
    x, y, z = (math.radians(v) for v in degrees)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    # Blender XYZ Euler: R = Rz @ Ry @ Rx
    return ((cz*cy, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx),
            (sz*cy, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx),
            (-sy, cy*sx, cy*cx))


def apply(matrix, vector):
    return tuple(sum(matrix[r][c]*vector[c] for c in range(3)) for r in range(3))


def world_point(transform, point):
    location, rotation, scale = transform
    return tuple(l + v for l, v in zip(location, apply(rotation_matrix(rotation),
                                                     tuple(p*s for p, s in zip(point, scale)))))


def world_box(transform, box):
    """World axis-aligned box of a local box under location/rotation/scale."""
    low, high = box
    corners = [world_point(transform, (x, y, z)) for x in (low[0], high[0])
               for y in (low[1], high[1]) for z in (low[2], high[2])]
    return ([min(c[i] for c in corners) for i in range(3)], [max(c[i] for c in corners) for i in range(3)])


def center(box):
    return [(a+b)/2 for a, b in zip(*box)]


def size(box):
    return [b-a for a, b in zip(*box)]


def overlap(a, b, axes=range(3)):
    return all(min(a[1][i], b[1][i]) - max(a[0][i], b[0][i]) > TOLERANCE for i in axes)


def asset_box(item, node=None):
    if node:
        spatial = (item.get('spatial') or {}).get(node)
        if not spatial or 'bounds' not in spatial:
            raise ValueError(f'Node {node} has no measured bounds; use an exact supplied node name')
        return spatial['bounds']
    return item['bounds']


def surfaces(item, node=None):
    """Measured upward faces of the asset (or of one node): (z, area, [minx, miny, maxx, maxy])."""
    spatial = item.get('spatial') or {}
    names = [node] if node else list(spatial)
    found = []
    for name in names:
        for value in (spatial.get(name) or {}).get('support_surfaces', []):
            found.append((value['z'], value['area'], value['xy_bounds'], name))
    return found


def world_surface(transform, surface):
    z, area, (x0, y0, x1, y1), node = surface
    box = world_box(transform, ([x0, y0, z], [x1, y1, z]))
    s = transform[2]
    return box[0][2], area*abs(s[0]*s[1]), (box[0][0], box[0][1], box[1][0], box[1][1]), node


def yaw_toward(origin, target):
    dx, dy = target[0]-origin[0], target[1]-origin[1]
    if math.hypot(dx, dy) < 1e-6:
        return None
    # Local front is -Y: after yaw t the front points to (sin t, -cos t).
    return math.degrees(math.atan2(dx, -dy))


class Resolver:
    def __init__(self, placements, catalog):
        self.items = {p.name: p for p in placements}
        self.catalog = catalog
        self.resolved = set()
        self.warnings = []

    def transform(self, name):
        p = self.items[name]
        return (tuple(p.location), tuple(p.rotation), tuple(p.scale))

    def box(self, name, node=None):
        p = self.items[name]
        return world_box(self.transform(name), asset_box(self.catalog[p.requirement], node))

    def local_box(self, name):
        """Box of a placement with its rotation/scale but its root at the origin."""
        p = self.items[name]
        return world_box(((0, 0, 0), tuple(p.rotation), tuple(p.scale)), self.catalog[p.requirement]['bounds'])

    def resolve_all(self):
        order, state = [], {}

        def visit(name, chain):
            if state.get(name) == 'done':
                return
            if state.get(name) == 'active':
                raise ValueError('Spatial relations form a cycle: ' + ' -> '.join([*chain, name]))
            state[name] = 'active'
            relation = self.items[name].relation
            if relation is not None:
                for target in (relation.target, relation.second_target, relation.face):
                    if target is None:
                        continue
                    if target not in self.items or target == name:
                        raise ValueError(f'{name}: relation target {target} must be another placement in this shot')
                    if target != relation.face:
                        visit(target, [*chain, name])
            state[name] = 'done'
            order.append(name)

        for name in self.items:
            visit(name, [])
        for name in order:
            if self.items[name].relation is not None:
                self.resolve(name)
        # Facing last, so targets have their final positions.
        for name in order:
            relation = self.items[name].relation
            if relation is not None and relation.face:
                node = relation.surface_node if relation.face == relation.target else None
                self.face(name, relation.face, node)
        return self.warnings

    def move_to(self, name, location):
        p = self.items[name]
        delta = [new - old for new, old in zip(location, p.location)]
        p.location = tuple(round(v, 5) for v in location)
        for key in p.keyframes:
            if key.location is not None:
                key.location = tuple(round(v + d, 5) for v, d in zip(key.location, delta))

    def face(self, name, target, node=None):
        p = self.items[name]
        yaw = yaw_toward(center(self.box(name)), center(self.box(target, node)))
        if yaw is None:
            return
        turn = yaw - p.rotation[2]
        before = center(self.box(name))
        p.rotation = (p.rotation[0], p.rotation[1], round(yaw, 3))
        for key in p.keyframes:
            if key.rotation is not None:
                key.rotation = (key.rotation[0], key.rotation[1], round(key.rotation[2] + turn, 3))
        # Turn about the geometric centre, not an off-centre root.
        after = center(self.box(name))
        self.move_to(name, [l + b - a for l, b, a in zip(p.location, before, after)])

    def resolve(self, name):
        p, r = self.items[name], self.items[name].relation
        target = self.items[r.target]
        target_item = self.catalog[target.requirement]
        local = self.local_box(name)
        width = size(local)
        frame = rotation_matrix((0, 0, target.rotation[2]))
        axis_x, axis_y = apply(frame, (1, 0, 0)), apply(frame, (0, 1, 0))
        anchor = None  # desired world position of the moving box's bottom-centre

        if r.relation in ('on_top_of', 'supported_by', 'inside'):
            candidates = [world_surface(self.transform(r.target), s) for s in surfaces(target_item, r.surface_node)]
            tbox = self.box(r.target, r.surface_node)
            footprint = width[0]*width[1]
            if r.relation == 'inside':
                # The lowest measured face above the container floor that the footprint fits.
                usable = [s for s in candidates if fits(s[2], width) and s[0] < tbox[1][2] - TOLERANCE]
                chosen = min(usable, key=lambda s: s[0]) if usable else None
                if chosen is None:
                    raise ValueError(f'{name}: no measured cavity floor of {r.target} fits its footprint; '
                                     'choose a larger container or scale the item down')
                if width[2] > tbox[1][2] - chosen[0] + TOLERANCE:
                    self.warnings.append(f'{name} is taller than the inside of {r.target}; it will stick out')
            else:
                usable = [s for s in candidates if s[1] >= footprint*.25]
                chosen = max(usable, key=lambda s: (s[0], s[1])) if usable else None
                if chosen is None:
                    if candidates:
                        raise ValueError(f'{name}: no measured upward surface of {r.target} is large enough '
                                         f'for a {width[0]:.2f}x{width[1]:.2f} m footprint')
                    chosen = (tbox[1][2], 0, (tbox[0][0], tbox[0][1], tbox[1][0], tbox[1][1]), None)
                    self.warnings.append(f'{r.target} has no measured support surface; {name} uses its bounds top')
                if not fits(chosen[2], width):
                    self.warnings.append(f'{name} footprint is larger than the chosen surface of {r.target}')
            rect = chosen[2]
            anchor = [(rect[0]+rect[2])/2, (rect[1]+rect[3])/2, chosen[0]]
        elif r.relation == 'under':
            tbox = self.box(r.target, r.surface_node)
            anchor = [*center(tbox)[:2], tbox[0][2]]
            lowest = [s[0] for s in (world_surface(self.transform(r.target), s)
                                     for s in surfaces(target_item, r.surface_node)) if s[0] > tbox[0][2] + TOLERANCE]
            if lowest and width[2] > min(lowest) - tbox[0][2]:
                self.warnings.append(f'{name} is taller than the clearance under {r.target}')
        elif r.relation == 'between':
            if r.second_target is None:
                raise ValueError(f'{name}: between needs second_target')
            a, b = self.box(r.target), self.box(r.second_target)
            mid = [(x+y)/2 for x, y in zip(center(a), center(b))]
            anchor = [mid[0], mid[1], min(a[0][2], b[0][2])]
            span = math.dist(center(a)[:2], center(b)[:2])
            if max(width[:2]) > span:
                self.warnings.append(f'{name} is wider than the gap between {r.target} and {r.second_target}')
        else:
            side = r.side or {'in_front_of': 'front', 'behind': 'back', 'beside': 'right',
                              'aligned_with': 'right'}.get(r.relation)
            if side is None:
                raise ValueError(f'{name}: {r.relation} needs side (left/right/front/back/top/bottom)')
            if r.relation in ('in_front_of', 'behind') and side != ('front' if r.relation == 'in_front_of' else 'back'):
                raise ValueError(f'{name}: {r.relation} contradicts side={side}')
            tbox = self.box(r.target, r.surface_node)
            direction = apply(frame, SIDES[side])
            tc = center(tbox)
            # Distance from each centre to its own box face along the direction (AABB support).
            reach_t = sum(abs(d)*s/2 for d, s in zip(direction, size(tbox)))
            reach_p = sum(abs(d)*s/2 for d, s in zip(direction, width))
            gap = 0 if r.relation in ('attached_to', 'connected_to') else r.gap
            mid = [c + d*(reach_t + reach_p + gap) for c, d in zip(tc, direction)]
            if side in ('top', 'bottom'):
                anchor = [mid[0], mid[1], mid[2] - width[2]/2]
            elif r.relation in ('attached_to', 'connected_to'):
                anchor = [mid[0], mid[1], tc[2] - width[2]/2]
            else:
                # Stand on the floor of the whole target, even when a node (desk top) sets the side.
                anchor = [mid[0], mid[1], self.box(r.target)[0][2]]
            if r.relation == 'aligned_with':
                # Share the target's front plane, stepping sideways.
                front = apply(frame, SIDES['front'])
                if side in ('front', 'back', 'top', 'bottom'):
                    raise ValueError(f'{name}: aligned_with steps sideways; use side=left or right')
                depth_t = sum(abs(d)*s/2 for d, s in zip(front, size(tbox)))
                depth_p = sum(abs(d)*s/2 for d, s in zip(front, width))
                # Move along the front axis until both front faces share one plane.
                wanted = sum(f*c for f, c in zip(front, tc)) + depth_t - depth_p
                current = sum(f*a for f, a in zip(front[:2], anchor[:2]))
                anchor = [anchor[0] + front[0]*(wanted-current), anchor[1] + front[1]*(wanted-current), anchor[2]]
        anchor = [anchor[0] + axis_x[0]*r.offset[0] + axis_y[0]*r.offset[1],
                  anchor[1] + axis_x[1]*r.offset[0] + axis_y[1]*r.offset[1], anchor[2]]
        # Root location that puts the local box's bottom centre on the anchor.
        bottom = [(local[0][0]+local[1][0])/2, (local[0][1]+local[1][1])/2, local[0][2]]
        self.move_to(name, [a - b for a, b in zip(anchor, bottom)])


def fits(rect, width):
    return rect[2]-rect[0] + TOLERANCE >= width[0] and rect[3]-rect[1] + TOLERANCE >= width[1]


def resolve_relations(placements, catalog):
    """Resolve relations in place; return warnings. Raise ValueError for an impossible request."""
    if not any(p.relation is not None for p in placements):
        return []
    return Resolver(placements, catalog).resolve_all()


def check_layout(placements, catalog, *, related=None):
    """Candidate problems at rest: floating, interpenetration, extreme scale. Not proof of collision."""
    related = related or {}
    resolver = Resolver(placements, catalog)
    boxes = {p.name: resolver.box(p.name) for p in placements if p.visible}
    floor = min((box[0][2] for box in boxes.values()), default=0)
    warnings = []
    for p in placements:
        if not p.visible:
            continue
        ratio = max(p.scale)/min(p.scale)
        if ratio > 3:
            warnings.append(f'{p.name}: non-uniform scale {ratio:.1f}x distorts its proportions')
    for name, box in boxes.items():
        if box[0][2] <= floor + TOLERANCE:
            continue
        supported = False
        for other, obox in boxes.items():
            if other == name or not overlap(box, obox, (0, 1)):
                continue
            tops = [world_surface(resolver.transform(other), s)[0]
                    for s in surfaces(catalog[resolver.items[other].requirement])]
            if any(abs(z - box[0][2]) <= .03 for z in [*tops, obox[1][2]]) or overlap(box, obox):
                supported = True
                break
        if not supported:
            warnings.append(f'{name} may float: its lowest point is {box[0][2]-floor:.2f} m above the floor '
                            'with no measured surface below it')
    names = sorted(boxes)
    for i, a in enumerate(names):
        for b in names[i+1:]:
            if related.get(a) == b or related.get(b) == a:
                continue
            A, B = boxes[a], boxes[b]
            if not overlap(A, B):
                continue
            inner = [min(A[1][k], B[1][k]) - max(A[0][k], B[0][k]) for k in range(3)]
            small = min(math.prod(size(A)), math.prod(size(B))) or 1
            share = math.prod(inner)/small
            # A room or terrain enclosing an actor is normal; deep partial overlap is a candidate.
            contains = all(A[0][k] <= B[0][k]+TOLERANCE and B[1][k] <= A[1][k]+TOLERANCE for k in range(3)) or \
                all(B[0][k] <= A[0][k]+TOLERANCE and A[1][k] <= B[1][k]+TOLERANCE for k in range(3))
            if share > .35 and not contains:
                warnings.append(f'{a} and {b} bounds overlap {share:.0%}; inspect for interpenetration')
    return warnings
