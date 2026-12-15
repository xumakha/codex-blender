"""Standard sets are immutable, reviewed Unity assemblies. No geometry runs during planning."""
from typing import Literal, get_args

from pydantic import Field, model_validator

from .asset_manager import AssetManager
from .models import Model, AreaLight, Color, Number, Vec3, StandardSet

IDS = tuple(key for key in get_args(StandardSet) if key != 'none')
RepairBase = Literal['auto-ground', 'countryside', 'room', 'studio']
PACKS = (*IDS, 'auto-ground')
ROOT = 'StandardBackdrop'


class Stage(Model):
    centre: Vec3 = (0, 0, 0)
    size: Vec3
    support_height: Number = 0
    surface: str = Field(min_length=1)
    walkable: bool = True

    @model_validator(mode='after')
    def check(self):
        if min(self.size) <= 0 or self.centre[2] != self.support_height:
            raise ValueError('Stage needs positive clearance and a centre on its support')
        return self


class Look(Model):
    # FrameStudioLook derives trilight colours and SoftSky gradient from this tint.
    background: Color
    ambient: float = Field(gt=0, le=2)
    lights: tuple[AreaLight, AreaLight]


class CameraZone(Model):
    elevation: float = Field(ge=0, le=85)
    lens: float = Field(ge=10, le=200)
    safe_fill: float = Field(gt=0, le=1)
    centre_y: float = Field(ge=.4, le=.6)


class SetMetadata(Model):
    set_id: StandardSet | Literal['auto-ground']
    stage: Stage
    cameras: dict[Literal['wide', 'medium', 'close'], CameraZone]
    layers: dict[Literal['foreground', 'midground', 'background'], list[str]]
    hideable: list[str]
    look: Look

    @model_validator(mode='after')
    def check(self):
        names = [n for group in self.layers.values() for n in group]
        if (self.set_id == 'none' or len(self.cameras) != 3 or len(self.layers) != 3
                or not all(self.layers.values()) or len(names) != len(set(names))
                or self.stage.surface not in names or self.stage.surface in self.hideable
                or not set(self.hideable) <= set(names)):
            raise ValueError('Invalid standard set, camera zones or layer membership')
        return self


# Clear stage extents above the support. The workbench top also uses local Z zero.
STAGES = {
    'countryside': Stage(size=(100, 72, 64), surface='meadow'),
    'auto-ground': Stage(size=(100, 72, 64), surface='meadow'),
    'street': Stage(size=(6, 3.4, 5), surface='plaza'),
    'park': Stage(size=(6, 3.6, 5), surface='path'),
    'room': Stage(size=(4, 3, 3), surface='floor'),
    'workshop': Stage(size=(1.48, 1.16, 2.4), surface='worktop', walkable=False),
    'studio': Stage(size=(8, 6, 6), surface='sweep'),
}


# A clear standing strip in front of the cabinet, below the tabletop.
# The set origin is the prop stage, not the floor. Dimensions are local metres.
CHARACTER_SUPPORTS = {
    'workshop': Stage(surface='floor', centre=(0, -1.75, -.91),
                      size=(6, 1.75, 4), support_height=-.91),
}


def support_context(key):
    return {'stage': STAGES[key].model_dump(mode='json'),
            'character_support': CHARACTER_SUPPORTS.get(key, STAGES[key]).model_dump(mode='json')}


def look(key):
    tint, ambient, direction, energy, fill = {
        'countryside': ('#ABDFF8', .78, (-4,-5,7), 1600, '#FFEACB'),
        'auto-ground': ('#ABDFF8', .78, (-4,-5,7), 1600, '#FFEACB'),
        'street': ('#A5DBFA', .76, (-5,-4,8), 1700, '#D7E9FF'),
        'park': ('#A9DFF7', .78, (-4,-5,7), 1650, '#FFEACB'),
        'room': ('#FFE7D1', .82, (3,-4,6), 1400, '#D1E9FF'),
        'workshop': ('#FFECD7', .8, (4,-5,7), 1550, '#D1ECFF'),
        'studio': ('#E7EFFB', .84, (-5,-4,7), 1450, '#FFE5CA'),
    }[key]
    return Look(background=tint, ambient=ambient, lights=(
        AreaLight(location=direction, energy=energy, color='#FFF0D9'),
        AreaLight(location=(-direction[0]*.6,-2,3), energy=2100, color=fill)))


def cameras(key):
    # Fractions refer to the caption-safe viewport. Distance follows measured subject bounds.
    angle = {'countryside': 9, 'auto-ground': 9, 'street': 3, 'park': 8, 'room': 9, 'workshop': 17, 'studio': 9}[key]
    return {
        'wide': CameraZone(elevation=angle, lens=34, safe_fill=.43, centre_y=.43),
        'medium': CameraZone(elevation=angle, lens=39, safe_fill=.50 if key == 'street' else .56, centre_y=.46),
        'close': CameraZone(elevation=6, lens=55, safe_fill=.78, centre_y=.57),
    }


def version(key):
    return 2 if key in ('street', 'workshop', 'studio') else 1


def asset(key):
    if key not in PACKS:
        raise ValueError('Unknown standard set')
    return f'generated/standard-sets/{key}/v{version(key)}/assembly.glb'


def available(root, draft):
    if getattr(draft, 'renderer', None) != 'unity':
        return {}
    manager = AssetManager(root)
    result = {}
    paths = {asset(k) for k in IDS}
    for row in manager.read()['assets']:
        if 'standard_set' not in row:
            continue
        if row['source_file'] not in paths:
            continue
        meta = SetMetadata.model_validate(row['standard_set'])
        key = meta.set_id
        # Older immutable packs predate the walkability annotation.
        if 'walkable' not in meta.stage.model_fields_set:
            meta.stage.walkable = STAGES[key].walkable
        if (row['source_file'] == asset(key) and meta.stage == STAGES[key]
                and manager.path(asset(key)).is_file()):
            result[key] = {**meta.stage.model_dump(mode='json'), 'character_support': support_context(key)['character_support']}
    return result


def stage_layout(key, layout, catalog, elevated=()):
    """Resolve independent supports before dependent placements and camera solving."""
    from .spatial_relations import Resolver
    from .mixamo import rig_profiles
    solver = Resolver(layout.placements, catalog)
    if layout.framing is None and not layout.camera.subjects:
        from .cinematography import Framing
        lead = next((p for p in layout.placements if p.visible), layout.placements[0])
        layout.framing = Framing(shot='medium', subjects=[lead.name], side='front_right')
    for p in layout.placements:
        if p.requirement not in catalog or p.name == ROOT:
            raise ValueError('Invalid standard stage placement '+p.name)
        if p.on_stage is False or (p.on_stage is None and p.relation):
            continue
        if p.relation:
            raise ValueError('Choose stage support or a placement relation')
        stage = STAGES[key]
        if not stage.walkable and p.requirement not in elevated and rig_profiles(catalog[p.requirement]):
            stage = CHARACTER_SUPPORTS[key]
        low, high = solver.local_box(p.name)
        location = list(p.location)
        for axis in (0,1):
            half = stage.size[axis]/2
            start = stage.centre[axis] - half - low[axis]
            end = stage.centre[axis] + half - high[axis]
            if start > end + .001 or high[2]-low[2] > stage.size[2]+.001:
                raise ValueError(f'{p.name} exceeds the clear stage. Check scale or use a custom world.')
            location[axis] = min(end, max(start, location[axis]))
        location[2] = stage.support_height - low[2]
        solver.move_to(p.name, location)


def backdrop_key(objects):
    return next((key for obj in objects if obj.get('name') == ROOT
                 for key in PACKS if obj.get('asset') == asset(key)), None)


def base_for(brief, layout=None):
    if layout and getattr(layout, 'repair_base', None):
        return layout.repair_base
    if getattr(brief, 'standard_set', None) in IDS:
        return brief.standard_set
    return {'outdoor': 'auto-ground', 'indoor': 'studio'}.get(getattr(brief, 'setting_type', None))


def ground_transform(layout, catalog, duration):
    """Keep all scenery outside the swept topic footprint, including root travel."""
    from .cinematography import Director
    director = Director(layout.placements, catalog, 1, 1, duration)
    from .mixamo import visible_intervals
    boxes = [director.box_at(p.name, t) for p in layout.placements
             for start, end in visible_intervals(p.model_dump(), duration)
             for t in director.times([p.name], start, end)]
    if not boxes:
        boxes = [director.box_at(p.name, 0) for p in layout.placements]
    low = [min(box[0][i] for box in boxes) for i in range(3)]
    high = [max(box[1][i] for box in boxes) for i in range(2)]
    centre = [(low[i]+high[i])/2 for i in range(2)]
    # Keep distant scenery behind the camera positions as well as the subjects.
    positions = [layout.camera.location, *(k.location for k in layout.camera.keyframes if k.location)]
    if layout.camera.end_location:
        positions.append(layout.camera.end_location)
    radius = max([sum(((high[i]-low[i])/2)**2 for i in range(2))**.5,
                  *(sum((p[i]-centre[i])**2 for i in range(2))**.5 for p in positions)])
    factor = max(1, radius/54)
    return (*centre, low[2]), (factor,)*3


def attach(key, layout, objects, transform=None):
    from .models import Object
    subjects = layout.framing.subjects if layout.framing else layout.camera.subjects
    names = [p.name for p in layout.placements]
    if not set(subjects) <= set(names) or any(obj.name == ROOT for obj in objects):
        raise ValueError('Standard backdrops cannot be camera subjects or topic placements')
    layout.camera.subjects = subjects or names
    preset = look(key)
    layout.background, layout.ambient, layout.lights = preset.background, preset.ambient, list(preset.lights)
    location, scale = transform or ((0,0,0), (1,1,1))
    objects.append(Object(name=ROOT, kind='model', asset=asset(key), location=location, scale=scale))
