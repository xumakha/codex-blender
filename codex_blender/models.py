"""Scene format including direct and procedural mesh definitions."""
import math
from typing import Annotated, ClassVar, Literal
from pydantic import BaseModel, ConfigDict, Field, AfterValidator, model_serializer, model_validator
from pydantic.json_schema import SkipJsonSchema


def finite(value: float) -> float:
    if not math.isfinite(value) or abs(value) > 100000:
        raise ValueError("Coordinates must be finite and within +/-100000")
    return value


Number = Annotated[float, AfterValidator(finite)]
Vec3 = tuple[Number, Number, Number]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
MAX_DURATION = 3600
DEFAULT_VOICE_VOLUME = 1.3
DEFAULT_MUSIC_VOLUME = .03


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Optional fields added after projects were saved. Omitting them while unset keeps
    # existing scene, layout, review and checkpoint hashes byte-for-byte unchanged.
    OMIT_IF_NONE: ClassVar[tuple[str, ...]] = ()

    @model_serializer(mode='wrap')
    def _omit_unset_additions(self, handler):
        data = handler(self)
        # A plain dict assigned to a model-typed field is serialized unchanged.
        omit = getattr(self, 'OMIT_IF_NONE', ()) if isinstance(self, BaseModel) else ()
        if omit and isinstance(data, dict):
            for name in omit:
                if name in data and data[name] is None:
                    del data[name]
        return data


class Keyframe(Model):
    time: float = Field(ge=0, le=MAX_DURATION)
    location: Vec3 | None = None
    rotation: Vec3 | None = None
    scale: Vec3 | None = None
    visible: bool | None = None
    opacity: float | None = Field(default=None, ge=0, le=1)


class Repetition(Model):
    count: int = Field(default=1, ge=1, le=500)
    offset: Vec3 = (0, 0, 0)
    rotation: Vec3 = (0, 0, 0)


class RevolveGeometry(Model):
    profile: list[tuple[Number, Number]] = Field(min_length=3, max_length=100)
    segments: int = Field(default=32, ge=3, le=128)
    angle: float = Field(default=360, gt=0, le=360, allow_inf_nan=False)


class MeshGeometry(Model):
    vertices: list[Vec3] = Field(default_factory=list, max_length=50_000)
    faces: list[list[int]] = Field(default_factory=list, max_length=50_000)
    program: str | None = Field(default=None, max_length=24_000)
    revolve: RevolveGeometry | None = None
    smooth: bool = False
    subdivision: int = Field(default=0, ge=0, le=2)
    solidify: float = Field(default=0, ge=0, le=1)
    mirror_x: bool = False


class CurveGeometry(Model):
    points: list[Vec3] = Field(min_length=2, max_length=5000)
    mode: Literal['bezier', 'nurbs', 'poly'] = 'bezier'
    closed: bool = False
    radius: float = Field(gt=0, le=1000)


class Object(Model):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["cube", "sphere", "cylinder", "cone", "torus", "plane", "text", "model", "image", "empty", "mesh", "curve"]
    mesh: MeshGeometry | None = None
    curve: CurveGeometry | None = None
    location: Vec3 = (0, 0, 1)
    rotation: Vec3 = (0, 0, 0)
    scale: Vec3 = (1, 1, 1)
    color: Color = "#4F8CFF"
    metallic: float = Field(default=0.15, ge=0, le=1)
    roughness: float = Field(default=0.35, ge=0, le=1)
    text: str = Field(default="", max_length=2000)
    asset: str | None = None
    asset_nodes: list[str] = Field(default_factory=list,max_length=200)
    asset_pivot: Vec3 = (0,0,0)
    recolor: Color | None = None
    transmission: float = Field(default=0,ge=0,le=1)
    bevel: float = Field(default=0,ge=0,le=1)
    parent: str | None = None
    visible: bool = True
    opacity: float = Field(default=1, ge=0, le=1)
    repeat: Repetition | None = None
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def required_asset(self):
        if self.kind in ("model", "image") and not self.asset:
            raise ValueError("model/image objects require an asset path")
        if self.asset and self.kind not in ('model','image'):
            raise ValueError("asset must be null for primitives/text/empty; text uses the video's font")
        if (self.kind == 'mesh') != (self.mesh is not None):
            raise ValueError("Custom mesh data is required exactly for kind=mesh")
        if (self.kind == 'curve') != (self.curve is not None):
            raise ValueError("Curve data is required exactly for kind=curve")
        return self


class Camera(Model):
    framing_kind: "ShotKind | None" = None
    framing_focus: Literal['whole', 'upper', 'head', 'detail'] | None = None
    OMIT_IF_NONE = ('framing_kind', 'framing_focus')
    auto_fit: bool = False
    subjects: list[str] = Field(default_factory=list, max_length=100)
    location: Vec3 = (7, -10, 6)
    target: Vec3 = (0, 0, 1)
    lens: float = Field(default=45, ge=10, le=200)
    projection: Literal['perspective', 'orthographic'] = 'perspective'
    ortho_scale: float = Field(default=10, gt=0, le=10000)
    end_location: Vec3 | None = None
    keyframes: list["CameraKeyframe"] = Field(default_factory=list, max_length=100)


class CameraKeyframe(Model):
    time: float = Field(ge=0, le=MAX_DURATION)
    location: Vec3
    target: Vec3
    lens: float = Field(default=45, ge=10, le=200)
    ortho_scale: float | None = Field(default=None, gt=0, le=10000)


class SpeechCue(Model):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    text: str = Field(min_length=1, max_length=15000)
    voice_id: str = "vi-VN-NamMinhNeural"
    rate: int = Field(default=0, ge=-50, le=100)
    audio: str | None = None
    paragraph_break_after: bool = False

    @model_validator(mode="after")
    def interval(self):
        if self.end <= self.start:
            raise ValueError("Speech end must follow its start")
        return self


class SoundCue(Model):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    kind: Literal['chime','footstep','click','mechanical','whoosh','success','breath','pop','scan',
                  'bird','fly','water_drop']
    volume: float = Field(default=.35, ge=0, le=1)
    audio: str | None = None


class MusicCue(Model):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    style: Literal['playful','ambient','triumphant']
    volume: float = Field(default=1, ge=0, le=1)
    audio: str | None = None


class BoneKeyframe(Model):
    time: float = Field(ge=0, le=MAX_DURATION)
    rotation: Vec3


class Bone(Model):
    name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.]{0,39}$')
    parent: str | None = None
    head: Vec3
    tail: Vec3
    objects: list[str] = Field(default_factory=list, max_length=100)
    attachments: list[str] = Field(default_factory=list, max_length=100)
    rotation: Vec3 = (0, 0, 0)
    keyframes: list[BoneKeyframe] = Field(default_factory=list, max_length=100)


class Rig(Model):
    name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    root: str
    bones: list[Bone] = Field(min_length=1, max_length=100)


class ElementPart(Model):
    name: str = Field(min_length=1, max_length=100)
    count: int = Field(default=1, ge=1, le=1000)


class GeometryElement(Model):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    label: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=3000)
    role: Literal['setting','character','prop','graphic']
    construction: Literal['geometry','asset','image','overlay'] = 'geometry'
    requirement_id: str | None = None
    asset_paths: list[str] = Field(default_factory=list,max_length=150)
    rigged: bool = False
    reusable: bool = False
    count: int = Field(default=1, ge=1, le=1000)
    appearance: str = Field(min_length=1, max_length=3000)
    parts: list[ElementPart] = Field(default_factory=list, max_length=40)


ShotKind = Literal['establishing', 'wide', 'medium', 'close_up', 'extreme_close_up', 'over_the_shoulder',
                   'low_angle', 'high_angle', 'top_down', 'orthographic_side', 'cutaway', 'tracking',
                   'reveal', 'hero']


class ShotDirection(Model):
    """Director's intent for one shot, decided before any placement or keyframe."""
    elevated_support: list[str] | None = Field(default=None, max_length=60,
        description="Character requirement IDs only when the story explicitly requires standing or climbing on a non-walkable surface")
    OMIT_IF_NONE = ('elevated_support',)
    purpose: str = Field(min_length=1, max_length=200)
    main_action: str = Field(min_length=1, max_length=200)
    secondary_actions: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list, max_length=3)
    emotion: str = Field(default='', max_length=60)
    before: str = Field(default='', max_length=160)
    after: str = Field(default='', max_length=160)
    silent_read: str = Field(min_length=1, max_length=200)
    shot: ShotKind
    subjects: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=6)
    transition: Literal['cut', 'match_cut', 'fade', 'continuous'] = 'cut'


SettingType = Literal['outdoor', 'indoor', 'abstract']
StandardSet = Literal['countryside', 'street', 'park', 'room', 'workshop', 'studio', 'none']


class ShotBrief(Model):
    setting_type: SettingType | None = None
    standard_set: StandardSet | None = None
    location_id: str | None = Field(default=None, min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    setting: str = Field(min_length=1, max_length=5000)
    actions: list[str] = Field(max_length=40)
    # Global video timestamps, so narration keeps its exact position across cuts.
    narration: list[SpeechCue] = Field(default_factory=list, max_length=100)
    animate: bool = True
    elements: list[GeometryElement] = Field(default_factory=list)
    direction: ShotDirection | None = None

    OMIT_IF_NONE = ('direction', 'standard_set', 'location_id', 'setting_type')


class ActionBinding(Model):
    action_index: int = Field(ge=0, le=39)
    objects: list[str] = Field(min_length=1, max_length=50)
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    elements: list[str] = Field(default_factory=list, max_length=60)


class PartBinding(Model):
    part: str = Field(min_length=1, max_length=100)
    objects: list[str] = Field(min_length=1, max_length=100)


class ElementBinding(Model):
    element_id: str
    objects: list[str] = Field(min_length=1, max_length=100)
    parts: list[PartBinding] = Field(default_factory=list, max_length=40)


class AreaLight(Model):
    location: Vec3 = (2, -4, 8)
    energy: float = Field(default=1800, ge=0, le=100000)
    size: float = Field(default=6, gt=0, le=100)
    color: Color = "#FFFFFF"


class AssemblyMotion(Model):
    mode: Literal['explode','assemble']
    root: str = Field(min_length=1,max_length=100)
    parts: list[str] = Field(default_factory=list,max_length=150)
    layout: Literal['radial','axis'] = 'radial'
    axis: Vec3 = (0,0,1)
    distance: float = Field(default=.5,gt=0,le=1000,allow_inf_nan=False)
    start: float = Field(ge=0,le=MAX_DURATION)
    end: float = Field(gt=0,le=MAX_DURATION)
    stagger: float = Field(default=0,ge=0,le=.9,allow_inf_nan=False)


def resolve_assembly_motions(value):
    if value.assembly_motions:
        from .assembly_motions import compile_motions
        value.objects=[Object.model_validate(obj) for obj in compile_motions(
            [o.model_dump(mode='json') for o in value.objects],
            [m.model_dump(mode='json') for m in value.assembly_motions],
            [r.model_dump(mode='json') for r in value.rigs])]
        # Source planner JSON retains recipes; saved scenes contain ordinary editable keys.
        value.assembly_motions=[]
    return value


class NodeTrack(Model):
    """Delta transforms of an explicitly named node in a reusable Unity assembly."""
    object: str = Field(min_length=1, max_length=100)
    node: str = Field(min_length=1, max_length=100)
    rig: str | None = None
    keyframes: list[Keyframe] = Field(min_length=1, max_length=100)


class ClipGrip(Model):
    prop: str = Field(min_length=1, max_length=100)
    hand: Literal['LeftHand', 'RightHand']
    handle: Vec3


class AnimationClipUse(Model):
    object: str = Field(min_length=1,max_length=100)
    clip: str = Field(pattern=r'^[a-f0-9]{24}$')
    start: Number = Field(default=0,ge=0)
    end: Number = Field(gt=0,le=MAX_DURATION)
    offset: Number = Field(default=0,ge=0)
    speed: Number = Field(default=1,ge=.1,le=4)
    loop: bool = True
    ground_feet: bool = True
    grip: ClipGrip | None = None
    rig: str | None = None
    humanoid_bones: dict[str,str] = Field(default_factory=dict,max_length=60)
    # Optional: crossfade seconds from the clip ending at this start (default 0.15 s).
    blend_in: Number | None = Field(default=None, ge=0, le=1.5)
    # Optional: retime a locomotion cycle so planted feet match the placement's travel speed.
    match_travel: bool | None = None
    OMIT_IF_NONE = ('blend_in', 'match_travel')


class ReachUse(Model):
    """Two-bone arm IK toward a target point, layered over the actor's playing clip."""
    object: str = Field(min_length=1, max_length=100)
    hand: Literal['LeftHand', 'RightHand']
    target: str = Field(min_length=1, max_length=100)
    node: str | None = Field(default=None, max_length=100)
    # Target-local Z-up point in meters (before scaling), e.g. a cup handle or a button face.
    point: Vec3 = (0, 0, 0)
    start: Number = Field(ge=0, le=MAX_DURATION)
    contact: Number = Field(ge=0, le=MAX_DURATION)
    release: Number = Field(ge=0, le=MAX_DURATION)
    end: Number = Field(ge=0, le=MAX_DURATION)
    # Hips shift toward the target at full reach (weight transfer), meters.
    lean: Number = Field(default=.04, ge=0, le=.2)
    OMIT_IF_NONE = ('node',)

    @model_validator(mode='after')
    def ordered(self):
        if not self.start < self.contact <= self.release < self.end:
            raise ValueError('reach needs start < contact <= release < end')
        return self


class ShotDesign(Model):
    background: Color = "#101828"
    floor: Color = "#202C40"
    ground: bool = True
    ambient: float = Field(default=.5, ge=0, le=10)
    lights: list[AreaLight] = Field(default_factory=lambda: [AreaLight(location=(2,-4,8)), AreaLight(location=(-5,-1,5),energy=1200), AreaLight(location=(2,5,6),energy=2200)], max_length=10)
    camera: Camera = Field(default_factory=Camera)
    objects: list[Object] = Field(min_length=1)
    rigs: list[Rig] = Field(default_factory=list, max_length=30)
    bindings: list[ActionBinding] = Field(default_factory=list, max_length=100)
    element_bindings: list[ElementBinding] = Field(default_factory=list, max_length=60)
    assembly_motions: list[AssemblyMotion] = Field(default_factory=list,max_length=30)
    node_tracks: list['NodeTrack'] = Field(default_factory=list, max_length=500)
    # Keep reading existing design/asset checkpoints. Only Unity layouts and
    # assembled shots need clip choices in their structured output schemas.
    animation_clips: SkipJsonSchema[list[AnimationClipUse]] = Field(default_factory=list,max_length=60)

    @model_validator(mode='after')
    def resolve_motions(self):
        return resolve_assembly_motions(self)


class Shot(ShotBrief, ShotDesign):
    animation_clips: list[AnimationClipUse] = Field(default_factory=list,max_length=60)
    reaches: list[ReachUse] | None = Field(default=None, max_length=12)
    OMIT_IF_NONE = (*ShotBrief.OMIT_IF_NONE, 'reaches')
    # Explicit logical identity survives shared GLB paths and asset replacements.
    prepared_placements: dict[str, str] = Field(default_factory=dict)


class VideoPlan(Model):
    title: str = Field(max_length=200)
    project_name: str | None = Field(default=None, min_length=1, max_length=80,
        description='Short uppercase topic name for the project, distinct from the full video title')
    duration: float = Field(gt=0, le=MAX_DURATION)
    fps: int = Field(default=30, ge=1, le=60)
    width: int = Field(default=720, ge=64, le=3840, multiple_of=2)
    height: int = Field(default=1280, ge=64, le=3840, multiple_of=2)
    style: str = Field(max_length=5000)
    characters: list[str] = Field(default_factory=list, max_length=30)
    music: str | None = None
    music_style: Literal['none','playful','ambient','triumphant'] = 'none'
    music_cues: list[MusicCue] = Field(default_factory=list, max_length=100)
    export_assets: bool = False
    effects: list[SoundCue] = Field(default_factory=list, max_length=200)
    font: str | None = None
    captions: bool = False
    voice_volume: float = Field(default=DEFAULT_VOICE_VOLUME, ge=0, le=2)
    music_volume: float = Field(default=DEFAULT_MUSIC_VOLUME, ge=0, le=1)
    duck_music: bool = True
    unsupported: list[str] = Field(default_factory=list, max_length=30)
    warnings: list[str] = Field(default_factory=list, max_length=30)
    natural_timing_applied: bool = False
    shots: list[ShotBrief] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def schedule(self):
        validate_shots(self.shots, self.duration)
        if any(not 0 <= effect.start < effect.end <= self.duration for effect in self.effects):
            raise ValueError("Sound effects must fit the video timeline")
        validate_music(self.music_cues, self.duration)
        return self


def validate_music(cues, duration):
    previous = 0
    for cue in sorted(cues, key=lambda item: item.start):
        if not 0 <= cue.start < cue.end <= duration or cue.start < previous:
            raise ValueError('Music cues must have non-overlapping intervals within the video')
        previous = cue.end


def validate_rigs(rigs, objects, duration):
    from .geometry import descendants
    lookup = {obj.name: obj for obj in objects}
    names, bound = set(lookup), set()
    templates = [obj.model_dump(mode='json') for obj in objects]
    for rig in rigs:
        if rig.name in names or rig.root not in lookup or lookup[rig.root].kind != 'empty':
            raise ValueError('Rig needs a unique name and an existing empty root')
        names.add(rig.name)
        bones = {bone.name: bone for bone in rig.bones}
        if len(bones) != len(rig.bones):
            raise ValueError('Bone names must be unique within a rig')
        owned = descendants(templates, [rig.root])
        attached = set()
        deformed = set()
        for bone in rig.bones:
            if sum((a-b)**2 for a,b in zip(bone.head,bone.tail)) < .000001:
                raise ValueError('Bone head and tail must differ')
            chain, parent = {bone.name}, bone.parent
            while parent is not None:
                if parent not in bones or parent in chain:
                    raise ValueError('Bone parents must exist and must not form cycles')
                chain.add(parent)
                parent = bones[parent].parent
            for name in bone.objects:
                if name not in owned or lookup[name].kind not in {'cube','sphere','cylinder','cone','torus','plane','model','mesh'}:
                    raise ValueError('Bones must bind mesh geometry inside their rig root')
                if name in bound:
                    raise ValueError('A geometry object may bind to only one bone')
                if lookup[name].repeat:
                    raise ValueError('Rigged geometry cannot use repeat recipes')
                bound.add(name)
                deformed.update(descendants(templates,[name]))
            for name in bone.attachments:
                if name == rig.root or name not in owned or lookup[name].kind != 'empty':
                    raise ValueError('Bone attachments need an empty pivot inside the rig root')
                subtree = descendants(templates,[name])
                if attached & subtree or bound & subtree:
                    raise ValueError('Bone attachment overlap would double-transform geometry')
                attached.update(subtree)
            times = [key.time for key in bone.keyframes]
            if len(times) != len(set(times)) or any(time > duration for time in times):
                raise ValueError('Bone keys must have unique times within the shot')
        if attached & deformed:
            raise ValueError('Bone attachment and deformation overlap would double-transform geometry')
        if any(lookup[name].repeat for name in owned):
            raise ValueError('Rig roots and their descendants cannot use repeat recipes')


def validate_locations(shots):
    choices = {}
    for shot in shots:
        if shot.location_id and choices.setdefault(shot.location_id, (shot.standard_set, shot.setting_type)) != (shot.standard_set, shot.setting_type):
            raise ValueError('A location must keep one standard set across shots')


def validate_shots(shots, duration):
    validate_locations(shots)
    cursor = 0
    for shot in shots:
        if abs(shot.start - cursor) > .001 or shot.end <= shot.start:
            raise ValueError("Shots must form a continuous timeline starting at zero")
        for cue in shot.narration:
            if cue.start < shot.start or cue.end > shot.end:
                raise ValueError("Narration must fit its shot's video timestamps")
        cursor = shot.end
    if abs(cursor - duration) > .001:
        raise ValueError("Last shot must end at the full video duration")


def validate_objects(objects, camera, duration):
    from .geometry import expand_objects
    from .mesh_program import build_mesh, validate_mesh, mesh_budget
    expanded = expand_objects([obj.model_dump(mode='json', exclude={'mesh', 'curve'}) for obj in objects])
    costs = {}
    for obj in objects:
        if obj.curve is not None:
            costs[obj.name] = len(obj.curve.points) * 12 * 12
        if obj.mesh is None:
            continue
        mesh = obj.mesh
        if mesh.revolve is not None:
            if mesh.vertices or mesh.faces or mesh.program is not None:
                raise ValueError(f'{obj.name}: choose exactly one mesh construction route')
            from .blender_utilities import revolve_profile
            data = revolve_profile(mesh.revolve.profile, mesh.revolve.segments, angle=math.radians(mesh.revolve.angle))
            vertices, faces = validate_mesh(data['vertices'], data['faces'])
        elif mesh.program is not None:
            if mesh.vertices or mesh.faces:
                raise ValueError(f'{obj.name}: choose a mesh program or explicit vertices/faces')
            vertices, faces = build_mesh(mesh.program)
        else:
            vertices, faces = validate_mesh(mesh.vertices, mesh.faces)
        costs[obj.name] = (len(vertices) + sum(map(len, faces)) * (4 ** mesh.subdivision)) * (
            (2 if mesh.mirror_x else 1) * (2 if mesh.solidify else 1))
    if sum(costs.get(obj['name'].split('__R', 1)[0], 0) for obj in expanded) > mesh_budget():
        raise ValueError('Custom meshes exceed the configured shot geometry budget')
    names = {obj.name for obj in objects}
    if len(names) != len(objects):
        raise ValueError("Object names must be unique within a shot")
    if not set(camera.subjects)<=names:
        raise ValueError('Camera subjects must name existing objects or roots')
    parents = {obj.name: obj.parent for obj in objects}
    for obj in objects:
        chain = {obj.name}
        parent = obj.parent
        while parent is not None:
            if parent not in names or parent in chain:
                raise ValueError("Object parents must exist and must not form cycles")
            chain.add(parent)
            parent = parents[parent]
        times = [key.time for key in obj.keyframes]
        if len(times) != len(set(times)) or any(t > duration for t in times):
            raise ValueError("Object keyframes must have unique times within the shot duration")
    times = [key.time for key in camera.keyframes]
    if len(times) != len(set(times)) or any(t > duration for t in times):
        raise ValueError("Camera keyframes must have unique times within the shot duration")


class SceneSpec(Model):
    renderer: Literal['blender', 'unity'] = 'blender'
    title: str = Field(default="Codex Blender Video", max_length=200)
    project_name: str | None = Field(default=None, min_length=1, max_length=80,
        description='Short uppercase topic name for the project, distinct from the full video title')
    prompt: str = Field(default="", max_length=70002)
    content: str = Field(default="", max_length=50000)
    duration: float = Field(default=5, ge=0.1, le=MAX_DURATION)
    fps: int = Field(default=30, ge=1, le=60)
    width: int = Field(default=720, ge=64, le=3840, multiple_of=2)
    height: int = Field(default=1280, ge=64, le=3840, multiple_of=2)
    background: Color = "#101828"
    floor: Color = "#202C40"
    ground: bool = True
    camera: Camera = Field(default_factory=Camera)
    objects: list[Object] = Field(default_factory=list)
    rigs: list[Rig] = Field(default_factory=list, max_length=30)
    assembly_motions: list[AssemblyMotion] = Field(default_factory=list,max_length=30)
    shots: list[Shot] = Field(default_factory=list, max_length=60)
    captions: bool = False
    audio: str | None = None
    audio_mode: Literal['full','music_only'] = 'full'
    speech_enabled: bool = True
    use_timed_voice: bool = True
    font: str | None = None
    voice_audio: str | None = None
    music: str | None = None
    music_style: Literal['none','playful','ambient','triumphant'] = 'none'
    music_cues: list[MusicCue] = Field(default_factory=list, max_length=100)
    export_assets: bool = False
    cache_reusable_assets: bool = False
    warnings: list[str] = Field(default_factory=list, max_length=30)
    effects: list[SoundCue] = Field(default_factory=list, max_length=200)
    voice_volume: float = Field(default=DEFAULT_VOICE_VOLUME, ge=0, le=2)
    music_volume: float = Field(default=DEFAULT_MUSIC_VOLUME, ge=0, le=1)
    duck_music: bool = True
    samples: int = Field(default=16, ge=1, le=256)
    subtitles: str = Field(default="", max_length=10000)

    @model_validator(mode="after")
    def timeline(self):
        if self.shots and self.assembly_motions:
            raise ValueError('Declare assembly motions inside their shot')
        resolve_assembly_motions(self)
        validate_music(self.music_cues, self.duration)
        if any(not 0 <= effect.start < effect.end <= self.duration for effect in self.effects):
            raise ValueError("Sound effects must fit the video timeline")
        if self.shots:
            if self.objects or self.rigs:
                raise ValueError("Use shots or legacy objects/rigs, not both")
            validate_shots(self.shots, self.duration)
            for shot in self.shots:
                validate_objects(shot.objects, shot.camera, shot.end - shot.start)
                validate_rigs(shot.rigs, shot.objects, shot.end - shot.start)
        else:
            if not self.objects:
                raise ValueError("A video must contain shots or objects")
            validate_objects(self.objects, self.camera, self.duration)
            validate_rigs(self.rigs, self.objects, self.duration)
        return self
