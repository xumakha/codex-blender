"""Purpose-driven camera presets solved from the subjects' measured bounds.

The planner names the shot (wide, close_up, over_the_shoulder, reveal, ...), its subjects and the
viewing side; this module computes location, target, lens and eased keys so the subjects fill the
portrait safe area across their whole motion. Pure Python. Lens maps to Unity's vertical FOV
exactly as FrameStudioTimeline does: fov = 2*atan(36 / (2*lens*max(1, aspect))).
"""
import math
from typing import Literal

from pydantic import Field

from .models import Model, Camera, CameraKeyframe, ShotKind
from .spatial_relations import Resolver, center, size, world_box

SideKind = Literal['front', 'front_left', 'front_right', 'left', 'right', 'back', 'back_left', 'back_right']
AZIMUTH = {'front': 0, 'front_right': 35, 'right': 90, 'back_right': 145, 'back': 180,
           'front_left': -35, 'left': -90, 'back_left': -145}
# elevation deg, fill of the safe area, lens mm, focus crop of the first subject, default move
PRESETS = {
    'establishing': (28, .60, 30, 'whole', 'static'),
    'wide': (18, .68, 35, 'whole', 'static'),
    'medium': (10, .80, 45, 'upper', 'static'),
    'close_up': (6, .78, 55, 'head', 'static'),
    'extreme_close_up': (4, .85, 70, 'detail', 'static'),
    'over_the_shoulder': (8, .70, 45, 'upper', 'static'),
    'low_angle': (-8, .75, 35, 'whole', 'static'),
    'high_angle': (45, .70, 40, 'whole', 'static'),
    'top_down': (85, .72, 40, 'whole', 'static'),
    'orthographic_side': (0, .78, 45, 'whole', 'static'),
    'cutaway': (22, .78, 45, 'whole', 'static'),
    'tracking': (15, .62, 40, 'whole', 'follow'),
    'reveal': (20, .70, 40, 'whole', 'pull_out'),
    'hero': (-5, .80, 35, 'whole', 'push_in'),
}
# Normalized frame, origin bottom-left: captions below 20 %, social UI right 15 %, heads 6 % from top.
SAFE = (.06, .20, .85, .94)
CROPS = {'whole': (0, 1), 'upper': (.42, 1), 'head': (.70, 1), 'detail': (.80, 1)}


class Framing(Model):
    shot: ShotKind
    subjects: list[str] = Field(min_length=1, max_length=8)
    side: SideKind = 'front_right'
    focus: Literal['whole', 'upper', 'head', 'detail'] | None = None
    move: Literal['static', 'push_in', 'pull_out', 'follow'] | None = None
    start: float = Field(default=0, ge=0)
    end: float | None = Field(default=None, gt=0)

    OMIT_IF_NONE = ('focus', 'move', 'end')


def _unit(v):
    length = math.sqrt(sum(x*x for x in v))
    return tuple(x/length for x in v) if length > 1e-9 else None


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def fovs(lens, aspect):
    vertical = 2*math.atan(36/(2*lens*max(1, aspect)))
    return math.atan(math.tan(vertical/2)*aspect)*2, vertical


def _basis(eye, target):
    forward = _unit([t-e for t, e in zip(target, eye)])
    right = _unit(_cross(forward, (0, 0, 1))) or (1, 0, 0)
    return forward, right, _cross(right, forward)


def _corners(box):
    return [(x, y, z) for x in (box[0][0], box[1][0]) for y in (box[0][1], box[1][1])
            for z in (box[0][2], box[1][2])]


def project(eye, target, lens, aspect, box, *, ortho_scale=None):
    """Normalized screen rectangle (x0, y0, x1, y1), origin bottom-left; None if behind the camera."""
    forward, right, up = _basis(eye, target)
    hfov, vfov = fovs(lens, aspect)
    xs, ys = [], []
    for corner in _corners(box):
        v = [c-e for c, e in zip(corner, eye)]
        depth = _dot(v, forward)
        if ortho_scale:
            xs.append(.5 + _dot(v, right)/(ortho_scale*aspect))
            ys.append(.5 + _dot(v, up)/ortho_scale)
            continue
        if depth <= .05:
            return None
        xs.append(.5 + _dot(v, right)/depth/(2*math.tan(hfov/2)))
        ys.append(.5 + _dot(v, up)/depth/(2*math.tan(vfov/2)))
    return min(xs), min(ys), max(xs), max(ys)


def _crop(box, focus):
    low, high = CROPS[focus]
    height = box[1][2]-box[0][2]
    return ([box[0][0], box[0][1], box[0][2]+height*low], [box[1][0], box[1][1], box[0][2]+height*high])


def _union(boxes):
    return ([min(b[0][i] for b in boxes) for i in range(3)], [max(b[1][i] for b in boxes) for i in range(3)])


def _fill(rect):
    return max((rect[2]-rect[0])/(SAFE[2]-SAFE[0]), (rect[3]-rect[1])/(SAFE[3]-SAFE[1]))


def solve_view(box, direction, lens, aspect, fill, *, ortho=False, centre_y=None):
    """Eye/target putting `box` at `fill` of the safe area, centred in it."""
    c = center(box)
    radius = max(.05, math.dist(box[0], box[1])/2)
    if ortho:
        eye = [ci + d*(radius*4+5) for ci, d in zip(c, direction)]
        scale = 1
        for _ in range(2):
            rect = project(eye, c, lens, aspect, box, ortho_scale=scale)
            scale *= max(1e-3, _fill(rect)/fill)
        eye, target = _recenter(eye, c, lens, aspect, box, scale)
        return eye, target, scale
    low, high = radius*.2, radius*400
    for _ in range(60):
        distance = math.sqrt(low*high)
        eye = [ci + d*distance for ci, d in zip(c, direction)]
        rect = project(eye, c, lens, aspect, box)
        if rect is None or _fill(rect) > fill:
            low = distance
        else:
            high = distance
    eye = [ci + d*high for ci, d in zip(c, direction)]
    eye, target = _recenter(eye, c, lens, aspect, box, None, centre_y)
    return eye, target, None


def _recenter(eye, target, lens, aspect, box, ortho_scale, centre_y=None):
    for _ in range(3):
        rect = project(eye, target, lens, aspect, box, ortho_scale=ortho_scale)
        if rect is None:
            break
        forward, right, up = _basis(eye, target)
        dx = (rect[0]+rect[2])/2 - (SAFE[0]+SAFE[2])/2
        dy = (rect[1]+rect[3])/2 - (centre_y or (SAFE[1]+SAFE[3])/2)
        if ortho_scale:
            width, height = ortho_scale*aspect, ortho_scale
        else:
            hfov, vfov = fovs(lens, aspect)
            depth = _dot([c-e for c, e in zip(center(box), eye)], forward)
            width, height = 2*depth*math.tan(hfov/2), 2*depth*math.tan(vfov/2)
        shift = [r*dx*width + u*dy*height for r, u in zip(right, up)]
        eye = [e+s for e, s in zip(eye, shift)]
        target = [t+s for t, s in zip(target, shift)]
    return eye, target


def _direction(azimuth, elevation, yaw):
    # Subject front is -Y rotated by its yaw; positive azimuth turns toward the subject's +X side.
    angle = math.radians(yaw + azimuth)
    flat = (math.sin(angle), -math.cos(angle))
    e = math.radians(elevation)
    return (flat[0]*math.cos(e), flat[1]*math.cos(e), math.sin(e))


def _segment_hits(a, b, box):
    return _segment_entry(a, b, box) is not None


def _segment_entry(a, b, box):
    """Fraction along a->b where the segment enters box, or None."""
    t0, t1 = 0, 1
    for i in range(3):
        d = b[i]-a[i]
        if abs(d) < 1e-9:
            if a[i] < box[0][i] or a[i] > box[1][i]:
                return None
            continue
        u, v = (box[0][i]-a[i])/d, (box[1][i]-a[i])/d
        t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
        if t0 > t1:
            return None
    return t0


def _segment_exit(a, b, box):
    t0, t1 = 0, 1
    for i in range(3):
        d = b[i]-a[i]
        if abs(d) < 1e-9:
            continue
        u, v = (box[0][i]-a[i])/d, (box[1][i]-a[i])/d
        t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
    return t1 if t1 >= t0 else None


def _volume(box):
    return max(0.0, (box[1][0]-box[0][0])*(box[1][1]-box[0][1])*(box[1][2]-box[0][2]))


SET_SIZE = 1.2  # m: narrowest footprint side of a room, stage or yard that encloses subjects


def _inside(point, box, pad=0):
    return all(box[0][i]-pad <= point[i] <= box[1][i]+pad for i in range(3))


class Director:
    """Evaluates placement boxes over the shot, then solves and checks a Framing."""

    def __init__(self, placements, catalog, width, height, duration):
        self.placements = {p.name: p for p in placements}
        self.catalog = catalog
        self.aspect = width/height
        self.duration = duration
        self.resolver = Resolver(placements, catalog)
        bottoms = [self.box_at(p.name, 0)[0][2] for p in placements if p.visible]
        self.floor = min(bottoms, default=0)

    def box_at(self, name, time):
        p = self.placements[name]
        location, rotation, scale = list(p.location), list(p.rotation), list(p.scale)
        for key in sorted(p.keyframes, key=lambda k: k.time):
            if key.time > time + 1e-6:
                break
            location = list(key.location or location)
            rotation = list(key.rotation or rotation)
            scale = list(key.scale or scale)
        return world_box((location, rotation, scale), self.catalog[p.requirement]['bounds'])

    def times(self, names, start, end):
        found = {start, end}
        for name in names:
            found.update(k.time for k in self.placements[name].keyframes if start <= k.time <= end)
        return sorted(found)

    def framed(self, names):
        """Subjects that drive the framing box: an enclosing set (a room around the others) is context only."""
        if len(names) < 2:
            return list(names)
        boxes = {n: self.box_at(n, 0) for n in names}
        def encloses(outer, inner):
            # A set is walk-in sized and holds the subject's centre. A character whose reach box
            # overlaps the cup it grabs is not a set (it was dropped and became an occluder).
            a, b = boxes[outer], boxes[inner]
            return min(a[1][i]-a[0][i] for i in (0, 1)) >= SET_SIZE and _inside(center(b), a)
        kept = [n for n in names if not any(o != n and encloses(n, o) for o in names)]
        return kept or list(names)

    def subject_box(self, names, start, end, focus):
        boxes = []
        names = self.framed(names)
        for index, name in enumerate(names):
            for time in self.times([name], start, end):
                box = self.box_at(name, time)
                boxes.append(_crop(box, focus) if index == 0 else box)
        return _union(boxes)

    def solve(self, framing, *, zones=None):
        missing = [s for s in framing.subjects if s not in self.placements]
        if missing:
            raise ValueError('Camera subjects must be placements of this shot: ' + ', '.join(missing))
        elevation, fill, lens, focus, move = PRESETS[framing.shot]
        focus, move = framing.focus or focus, framing.move or move
        centre_y = None
        if zones and self.aspect < 1 and framing.shot in ('establishing', 'wide', 'medium'):
            zone = zones['wide' if framing.shot == 'establishing' else framing.shot]
            elevation, fill, lens = zone.elevation, zone.safe_fill, zone.lens
            focus, centre_y = 'whole', zone.centre_y
        start = min(framing.start, self.duration)
        end = min(framing.end if framing.end is not None else self.duration, self.duration)
        if end <= start:
            start, end = 0, self.duration
        lead = self.placements[framing.subjects[0]]
        yaw = lead.rotation[2]
        side = framing.side if framing.shot != 'orthographic_side' or framing.side not in ('front', 'back') else 'right'
        ortho = framing.shot == 'orthographic_side'
        if framing.shot == 'over_the_shoulder':
            if len(framing.subjects) < 2:
                raise ValueError('over_the_shoulder needs subjects=[shoulder owner, person or object looked at]')
            return self._over_shoulder(framing, start, end, lens, fill)
        warnings = []
        best = None
        for turn in (0, 20, -20, 40, -40, 60, -60, 90, -90):
            direction = _direction(AZIMUTH[side] + turn, elevation, yaw)
            keys = self._keys(framing, direction, lens, fill, focus, move, start, end, ortho, centre_y)
            candidates = [(keys, self._check(framing, keys), turn, False)]
            if candidates[0][1] and not ortho:
                pulled = self._pull_in(framing, keys)
                if pulled is not None:
                    candidates.append((pulled, self._check(framing, pulled), turn, True))
            for candidate in candidates:
                if best is None or _cost(candidate) < _cost(best):
                    best = candidate
            if not best[1] and not best[3] and best[2] == turn:
                break
        keys, problems, turn, pulled = best
        if pulled:
            warnings.append('camera moved in front of a wall/occluder with a wider lens; framing is tighter')
        lowest = self.floor + .2
        if any(k.location[2] < lowest for k in keys):
            # Low angles stay above the ground plane instead of filming its underside.
            keys = [k.model_copy(update={'location': (k.location[0], k.location[1], max(k.location[2], lowest))})
                    for k in keys]
            warnings.append('camera raised to stay 0.2 m above the floor; the angle is less steep')
        if turn:
            warnings.append(f'camera turned {turn:+d} deg from side={side} to keep a clear view')
        warnings.extend(problems)
        first = keys[0]
        camera = Camera(framing_kind=framing.shot, framing_focus=focus, location=first.location, target=first.target, lens=first.lens,
                        projection='orthographic' if ortho else 'perspective',
                        ortho_scale=first.ortho_scale or 10, keyframes=keys if len(keys) > 1 else [])
        return camera, warnings

    def _keys(self, framing, direction, lens, fill, focus, move, start, end, ortho, centre_y=None):
        aspect = self.aspect
        whole = self.subject_box(framing.subjects, start, end, focus)

        def key(time, box, fill_value, lens_value=lens):
            eye, target, scale = solve_view(box, direction, lens_value, aspect, fill_value, ortho=ortho, centre_y=centre_y)
            return CameraKeyframe(time=round(time, 4), location=tuple(round(v, 4) for v in eye),
                                  target=tuple(round(v, 4) for v in target), lens=lens_value,
                                  ortho_scale=round(scale, 4) if scale else None)

        if move == 'static':
            return [key(start, whole, fill)]
        if move == 'follow':
            # Constant subject size along the path: one distance from the largest instantaneous box.
            framed = self.framed(framing.subjects)
            times = self.times(framed, start, end)
            boxes = {t: _union([_crop(self.box_at(n, t), focus) if i == 0 else self.box_at(n, t)
                                for i, n in enumerate(framed)]) for t in times}
            biggest = max(boxes.values(), key=lambda b: math.dist(b[0], b[1]))
            reference = key(start, biggest, fill)
            offset = [e - c for e, c in zip(reference.location, center(biggest))]
            aim = [t - c for t, c in zip(reference.target, center(biggest))]
            return [CameraKeyframe(time=round(t, 4), location=tuple(round(c+o, 4) for c, o in zip(center(b), offset)),
                                   target=tuple(round(c+a, 4) for c, a in zip(center(b), aim)), lens=lens,
                                   ortho_scale=reference.ortho_scale) for t, b in boxes.items()]
        lead = self.subject_box(framing.subjects[:1], start, end, 'head' if framing.shot == 'reveal' else focus)
        if move == 'push_in':
            a, b = key(start, whole, fill*.82), key(end, whole, fill)
        else:  # pull_out: from the detail to the whole result
            a, b = key(start, lead, .8), key(end, whole, fill)
        return _eased(a, b, start, end)

    def _over_shoulder(self, framing, start, end, lens, fill):
        owner = self.subject_box(framing.subjects[:1], start, end, 'whole')
        looked = self.subject_box(framing.subjects[1:], start, end, 'whole')
        oc, lc = center(owner), center(looked)
        back = _unit([oc[0]-lc[0], oc[1]-lc[1], 0])
        if back is None:
            raise ValueError('over_the_shoulder subjects overlap; separate them first')
        side = 1 if 'left' not in framing.side else -1
        lateral = (-back[1]*side, back[0]*side, 0)
        height = owner[1][2] - owner[0][2]
        eye = [oc[0] + back[0]*.55 + lateral[0]*.35, oc[1] + back[1]*.55 + lateral[1]*.35, owner[0][2] + height*.9]
        target = [lc[0], lc[1], looked[0][2] + (looked[1][2]-looked[0][2])*.6]
        rect = project(eye, target, lens, self.aspect, looked)
        warnings = []
        if rect is None or _fill(rect) < .25:
            warnings.append('over_the_shoulder: the looked-at subject reads small; move the characters closer')
        camera = Camera(location=tuple(round(v, 4) for v in eye), target=tuple(round(v, 4) for v in target), lens=lens)
        return camera, warnings

    def _occluders(self, framing, time):
        """(name, world box) pairs that can block the view; enclosing sets contribute their parts."""
        framed = self.framed(framing.subjects)
        subjects = set(framed)
        boxes = [self.box_at(s, time) for s in framed]
        centers = [center(b) for b in boxes]
        feet = min(b[0][2] for b in boxes)
        found = []
        for name, p in self.placements.items():
            if name in subjects or not p.visible:
                continue
            box = self.box_at(name, time)
            if not any(_inside(c, box) for c in centers):
                found.append((name, box, False))
                continue
            # An enclosing room/set: its walls and roof block, the container itself does not.
            item = self.catalog[p.requirement]
            whole = item['bounds']
            for node, spatial in (item.get('spatial') or {}).items():
                local = (spatial or {}).get('bounds')
                if not local or _volume(local) >= .5*_volume(whole):
                    continue
                part = self._node_box(name, local, time)
                # Ground under the subjects' feet supports them; the camera stays above the floor.
                if any(_inside(c, part) for c in centers) or part[1][2] <= feet + .05:
                    continue
                found.append((f'{name}.{node}', part, True))
        return found

    def _node_box(self, name, local, time):
        p = self.placements[name]
        location, rotation, scale = list(p.location), list(p.rotation), list(p.scale)
        for key in sorted(p.keyframes, key=lambda k: k.time):
            if key.time > time + 1e-6:
                break
            location = list(key.location or location)
            rotation = list(key.rotation or rotation)
            scale = list(key.scale or scale)
        return world_box((location, rotation, scale), local)

    def _pull_in(self, framing, keys):
        """Move each key's eye toward its target until it is past every occluder (walls of the set it
        stands behind or inside); widen the lens to keep the framing. None when no clear position remains."""
        result, changed = [], False
        for k in keys:
            eye, target = list(k.location), list(k.target)
            distance = math.dist(eye, target)
            past = 0.0  # fraction of eye->target the eye must travel to clear the occluders
            for box in (b for _, b, _ in self._occluders(framing, k.time)):
                grown = [[v-.02 for v in box[0]], [v+.02 for v in box[1]]]
                for s in self.framed(framing.subjects):
                    goal = center(self.box_at(s, k.time))
                    if _segment_entry(eye, goal, grown) is None:
                        continue
                    leave = _segment_exit(eye, goal, grown)
                    if leave is not None:
                        # Convert the fraction on eye->subject to a distance, then to eye->target.
                        past = max(past, leave*math.dist(eye, goal)/distance)
            if past <= 0:
                result.append(k)
                continue
            new_distance = distance*(1-past) - .2
            ratio = new_distance/distance
            # Past half the way in, the lens falls under half and the shot turns into a distorted
            # close-up of whatever is nearest; turning to a clear side is better.
            if new_distance < .6 or ratio < .5 or k.lens*ratio < 18:
                return None
            new_eye = [t + (e-t)*ratio for e, t in zip(eye, target)]
            if new_eye[2] < self.floor + .2:
                return None  # a pulled-in eye below the floor would be clamped back behind the occluder
            changed = True
            result.append(k.model_copy(update={'location': tuple(round(v, 4) for v in new_eye),
                                               'lens': round(k.lens*ratio, 3)}))
        return result if changed else None

    def _check(self, framing, keys):
        problems = []
        framed = self.framed(framing.subjects)
        for k in (keys[0], keys[-1]):
            eye = k.location
            for name, box, part in self._occluders(framing, k.time):
                if _inside(eye, box, .02 if part else 0):
                    problems.append(f'camera at t={k.time:g}s is inside {name}')
                    continue
                for s in framed:
                    if _segment_hits(eye, center(self.box_at(s, k.time)), box):
                        problems.append(f'{name} may hide {s} at t={k.time:g}s')
            for s in framed:
                rect = project(eye, k.target, k.lens, self.aspect, self.box_at(s, k.time), ortho_scale=k.ortho_scale)
                if rect is None:
                    problems.append(f'{s} is behind the camera at t={k.time:g}s')
                elif rect[3]-rect[1] < .10 and len(framed) > 1 and framing.shot != 'establishing':
                    problems.append(f'{s} fills only {rect[3]-rect[1]:.0%} of the frame height at t={k.time:g}s')
        return problems


def _cost(candidate):
    """Blocked views are worse than a small subject; turning and pulling in are mild penalties."""
    keys, problems, turn, pulled = candidate
    blocked = sum(1 for p in problems if 'hide' in p or 'inside' in p or 'behind the camera' in p)
    return blocked*10 + (len(problems)-blocked) + abs(turn)/100 + (.5 if pulled else 0)


def _eased(a, b, start, end, steps=8):
    """Linear Unity interpolation between dense smoothstep samples gives ease-in/out."""
    keys = []
    for i in range(steps+1):
        u = i/steps
        w = u*u*(3-2*u)
        mix = lambda p, q: tuple(round(x+(y-x)*w, 4) for x, y in zip(p, q))
        scale = None if a.ortho_scale is None else round(a.ortho_scale+(b.ortho_scale-a.ortho_scale)*w, 4)
        keys.append(CameraKeyframe(time=round(start+(end-start)*u, 4), location=mix(a.location, b.location),
                                   target=mix(a.target, b.target), lens=round(a.lens+(b.lens-a.lens)*w, 3),
                                   ortho_scale=scale))
    return keys


def action_side(camera, boxes):
    """Which side of the line through the first two subjects the camera is on (+1/-1/0)."""
    if len(boxes) < 2:
        return 0
    a, b = center(boxes[0]), center(boxes[1])
    eye = camera.keyframes[0].location if camera.keyframes else camera.location
    value = (b[0]-a[0])*(eye[1]-a[1]) - (b[1]-a[1])*(eye[0]-a[0])
    return 0 if abs(value) < 1e-6 else (1 if value > 0 else -1)
