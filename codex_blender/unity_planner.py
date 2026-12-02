"""Compact Unity scene planning: place reusable assemblies and animate named nodes."""
from pathlib import Path
from pydantic import Field

from .models import (Model, Vec3, Color, Keyframe, Camera, AreaLight, NodeTrack,
                     ActionBinding, Object, Shot, SceneSpec)
from .jobs import write_json


class Placement(Model):
    name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    requirement: str
    location: Vec3 = (0, 0, 0)
    rotation: Vec3 = (0, 0, 0)
    scale: Vec3 = (1, 1, 1)
    visible: bool = True
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=100)


class Label(Model):
    name: str
    text: str = Field(max_length=2000)
    location: Vec3
    scale: Vec3 = (1, 1, 1)
    color: Color = '#FFFFFF'
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=100)


class UnityLayout(Model):
    shot_index: int = Field(ge=0, le=59)
    background: Color
    ambient: float = Field(ge=0, le=10)
    lights: list[AreaLight] = Field(max_length=10)
    camera: Camera
    placements: list[Placement] = Field(min_length=1, max_length=60)
    node_tracks: list[NodeTrack] = Field(default_factory=list, max_length=150)
    labels: list[Label] = Field(default_factory=list, max_length=20)
    bindings: list[ActionBinding] = Field(default_factory=list, max_length=40)


class UnityLayouts(Model):
    shots: list[UnityLayout] = Field(min_length=1, max_length=60)


class PlacementTransform(Model):
    name: str
    requirement: str | None = None
    location: Vec3
    rotation: Vec3
    scale: Vec3


class Composition(Model):
    shot_index: int
    camera: Camera
    placements: list[PlacementTransform]


class Compositions(Model):
    shots: list[Composition]


def apply_compositions(layouts, repaired, catalog):
    """Apply validated placement edits while retaining authored motion and bindings."""
    if [s.shot_index for s in repaired.shots] != list(range(len(layouts.shots))):
        raise ValueError('Composition repair must preserve all shots')
    for shot, composition in zip(layouts.shots, repaired.shots):
        old = {p.name: p for p in shot.placements}
        names = [p.name for p in composition.placements]
        if len(names) != len(set(names)) or set(old) - set(names):
            raise ValueError('Composition repair must preserve existing placement names')
        shot.camera = composition.camera
        for placement in composition.placements:
            if placement.name not in old:
                if placement.requirement not in catalog:
                    raise ValueError('Additional placement needs an existing prepared assembly')
                shot.placements.append(Placement(**placement.model_dump()))
                continue
            previous = old[placement.name]
            if any(v <= 0 for v in placement.scale):
                raise ValueError('Placement scales must remain positive')
            for key in previous.keyframes:
                if key.location is not None:
                    key.location = tuple(v + new - base for v, new, base in zip(key.location, placement.location, previous.location))
                if key.rotation is not None:
                    key.rotation = tuple(v + new - base for v, new, base in zip(key.rotation, placement.rotation, previous.rotation))
                if key.scale is not None:
                    key.scale = tuple(v * new / base for v, new, base in zip(key.scale, placement.scale, previous.scale))
            previous.location, previous.rotation, previous.scale = placement.location, placement.rotation, placement.scale
    return layouts


INSTRUCTIONS = '''Plan camera, placement and motion for ALL storyboard shots using the supplied
finished reusable assemblies. Unity, not Blender, assembles and renders the scenes. Return JSON only.
No tools, scripts or code. Do not rebuild the component geometry or enumerate every part as an object.
Each placement references ONE requirement and instantiates its existing asset hierarchy and rig.
Include every requirement in each shot's required list. Reuse original identity and geometry.
Coordinates and camera vectors remain Blender Z-up meters, front -Y. Locations/rotations of placements
are world transforms of the reusable assembly root. Positive scales only. Camera looks at target.
Inspect actual assembly bounds: some environments are broad and others are table-sized. Place models
to establish contact rather than float or overlap. Camera must frame the intended subject at every key;
portrait output needs extra horizontal room. Camera motion should be slow and readable. auto_fit=false.
Node tracks address placement.name with object, one exact supplied part node or bone with node, and
rig=null for part nodes, or the exact supplied rig name for bones. Existing pivots are preserved.
Node rotation keys are DELTA EULER degrees around that node's REST LOCAL axes. Node location keys are
DELTA vectors in its parent space, scale keys multiply rest scale. Zero rotation/position and unit scale
mean the original asset. Node tracks can change visible/opacity too. Never refer to invented parts.
Animate bones to sit, read, gesture, reach, react and step when requested; do not slide a rigid standing
character to imply those actions. Baked rig bones have calibrated axes, so use the actual given rig.
For each track specify the initial state at t=0 where necessary; key times are SHOT-LOCAL seconds.
Euler angle interpolation preserves multiple complete turns (e.g. 0->1440); synchronise linked rotors.
Only requested parts move: walls/stators remain still. Separate spill flow from turbine flow.
Each binding covers one storyboard action_index, the placement names involved and its local interval.
Cover every action_index. A binding must have real node/root transform or visibility keys in its interval.
Keep transitions and gestures simple but explicit. Use part visibility to select one facial expression.
Labels face the camera automatically; include exact final wording from the storyboard, only at the end.
Do not rewrite narration, audio, timing, assets or shot order. Do not invent per-topic rules in code.
Light energy is mapped to Unity intensity; use readable warm soft lighting even in night scenes.
Use supplied spatial node bounds/pivots and rig head/tail data for staging and contacts. Each
asset's support_surfaces lists measured upward planar face candidates (z, area, xy_bounds),
not semantic labels: pick the usable seat/table/floor surface from geometry and purpose instead
of assuming the top of the whole object's bounding box is its seat. These faces are candidates,
not proof that a contact is safe or unobstructed.
A sitting character must be OVER the seat at its actual height, not beside the chair; feet and furniture
need support. For hand actions key approach, contact/hold, action and release, with a visible
anticipation and settling pose. Walking requires alternating feet with planted support phases.
Do not let a whole character slide while its limbs stay fixed. Preserve local rig axes and
coordinate the body root with its pose. Keep the important subject inside portrait safe margins
at the start, middle and end of every camera/object move. Leave room for captions below.
Use existing terrain/floor assemblies as support when a physical setting needs them. Establish
human scale from actual actor and prop bounds. No floating furniture or disconnected diagrams
unless that presentation was explicitly requested. Frame machinery large enough to read, with
moving parts visible and stationary parts stationary. Final titles must remain legible in frame.
Avoid unnecessary decorative effects. Keep the JSON compact: empty keyframes on static placements,
only named nodes that move get tracks, and no redundant full rig/component definitions.
'''


def build_scene(layouts, plan, catalog, draft):
    from .unity_backend import compile_packet
    if [shot.shot_index for shot in layouts.shots] != list(range(len(plan.shots))):
        raise ValueError('Unity layouts must cover every storyboard shot once in order')
    shots = []
    for layout, brief in zip(layouts.shots, plan.shots):
        layout = layout.model_copy(deep=True)
        duration = brief.end - brief.start
        # Speech timing is accumulated floating point. Snap only sub-millisecond
        # endpoint error; do not shorten real motion or change any narration.
        keys = [key for item in [*layout.placements, *layout.labels, *layout.node_tracks] for key in item.keyframes]
        keys += layout.camera.keyframes
        for key in keys:
            if abs(key.time - duration) < .001:
                key.time = duration
        for binding in layout.bindings:
            if abs(binding.end - duration) < .001:
                binding.end = duration
        required = {element.requirement_id for element in brief.elements if element.requirement_id}
        provided = {item.requirement for item in layout.placements}
        if required - provided:
            raise ValueError('Unity shot omits prepared assemblies: ' + ', '.join(sorted(required - provided)))
        objects = []
        for placement in layout.placements:
            if placement.requirement not in catalog:
                raise ValueError('Unknown prepared assembly: ' + placement.requirement)
            asset = catalog[placement.requirement]
            objects.append(Object(name=placement.name, kind='model', asset=asset['asset'],
                location=placement.location, rotation=placement.rotation, scale=placement.scale,
                visible=placement.visible, keyframes=placement.keyframes))
        for label in layout.labels:
            objects.append(Object(name=label.name, kind='text', text=label.text, location=label.location,
                                  scale=label.scale, color=label.color, keyframes=label.keyframes))
        names = {item.name for item in objects}
        if len(names) != len(objects):
            raise ValueError('Unity placement names must be unique within each shot')
        if {binding.action_index for binding in layout.bindings} != set(range(len(brief.actions))):
            raise ValueError('Unity bindings must cover all storyboard actions')
        for binding in layout.bindings:
            if set(binding.objects) - names or not 0 <= binding.start < binding.end <= duration:
                raise ValueError(f'Shot {layout.shot_index}: invalid Unity action binding interval or object')
            candidates = [track.keyframes for track in layout.node_tracks if track.object in binding.objects]
            candidates += [item.keyframes for item in objects if item.name in binding.objects]
            if not any(any(binding.start - .001 <= key.time <= binding.end + .001 for key in keys) for keys in candidates):
                raise ValueError('Unity action binding needs explicit motion/visibility keyframes')
        shots.append(Shot(**brief.model_dump(), objects=objects, rigs=[], ground=False,
            background=layout.background, floor=layout.background, ambient=layout.ambient,
            lights=layout.lights, camera=layout.camera, node_tracks=layout.node_tracks,
            bindings=layout.bindings, element_bindings=[]))
    scene = SceneSpec(renderer='unity', title=plan.title, project_name=plan.project_name,
        prompt=draft.prompt, duration=plan.duration, fps=plan.fps, width=plan.width, height=plan.height,
        samples=draft.samples, shots=shots, font=plan.font, music=draft.music or plan.music,
        music_style=plan.music_style, music_cues=plan.music_cues, effects=plan.effects,
        captions=plan.captions, voice_volume=draft.voice_volume, music_volume=draft.music_volume,
        duck_music=draft.duck_music, speech_enabled=draft.voice_mode == 'auto',
        use_timed_voice=draft.voice_mode == 'auto', warnings=plan.warnings)
    return scene


def plan_prepared(pid, draft, root, plan, preparation, prepared_data, *, auto_render=False, render_mode='video'):
    from . import studio
    from .director import call_planner
    from .planning import signature
    from .unity_assets import prepare
    from .unity_backend import compile_packet
    path = studio.project_path(pid)
    studio.save_project(pid, planning_detail='Đang đóng gói asset Blender để dựng cảnh trong Unity')
    old_catalog_path = path / 'unity-preparation/unity-asset-catalog.json'
    import json
    old_catalog = json.loads(old_catalog_path.read_text(encoding='utf-8')) if old_catalog_path.is_file() else {}
    catalog = prepare(preparation.requirements, root, path / 'unity-preparation')
    compact = {key: {name: item[name] for name in ('name', 'bounds', 'nodes', 'rigs', 'spatial', 'rig_geometry')}
               for key, item in catalog.items()}
    for key, item in catalog.items():
        compact[key]['hidden_nodes'] = [name for name, defaults in item.get('node_defaults', {}).items()
                                       if not defaults.get('visible', True)]
    task = {'dimensions': [plan.width, plan.height], 'style': plan.style,
            'assemblies': compact, 'shots': [{'shot_index': i, 'title': shot.title,
                'duration': round(shot.end - shot.start, 6), 'setting': shot.setting, 'actions': shot.actions,
                'required': sorted({e.requirement_id for e in shot.elements if e.requirement_id})}
                for i, shot in enumerate(plan.shots)]}
    def validate(value):
        scene = build_scene(value, plan, catalog, draft)
        compile_packet(scene, root)
    studio.save_project(pid, planning_detail='Unity: đang lập bố cục và chuyển động cho toàn bộ cảnh')
    layout_path = path / 'unity-layout.json'
    import hashlib
    context = hashlib.sha256(json.dumps(task,sort_keys=True).encode()).hexdigest()
    context_path = path/'unity-layout-context.json'
    previous_context = json.loads(context_path.read_text(encoding='utf-8')) if context_path.exists() else {}
    changed_bounds = any(old_catalog.get(key, {}).get('bounds') != item['bounds'] for key, item in catalog.items())
    if layout_path.exists() and previous_context.get('context') == context:
        layouts = UnityLayouts.model_validate_json(layout_path.read_text(encoding='utf-8'))
        validate(layouts)
    elif draft.scene and draft.scene.renderer == 'unity' and draft.source_signature == signature(draft):
        from .unity_quality import layouts_from_scene
        layouts = layouts_from_scene(draft.scene,catalog)
        validate(layouts)
    elif layout_path.is_file() and old_catalog and changed_bounds:
        layouts = UnityLayouts.model_validate_json(layout_path.read_text(encoding='utf-8'))
        repair_task = {**task, 'previous_composition': [{'shot_index': shot.shot_index,
            'camera': shot.camera.model_dump(mode='json'), 'placements': [p.model_dump(mode='json') for p in shot.placements]}
            for shot in layouts.shots]}
        repaired = call_planner(pid, draft, root, Compositions, repair_task,
            INSTRUCTIONS + '\nOnly correct camera and placement transforms for the actual asset bounds. '
            'Furniture must have human scale and contact; preserve shot IDs and placement names exactly. '
            'Existing node motions and bindings are already validated and will be retained by code.',
            'unity-layout-composition', images=[], attempts=2)
        apply_compositions(layouts, repaired, catalog)
        validate(layouts)
    else:
        layouts = call_planner(pid, draft, root, UnityLayouts, task, INSTRUCTIONS, 'unity-layout', validate,
                               images=[], attempts=3)
    scene = build_scene(layouts, plan, catalog, draft)
    compile_packet(scene, root)
    write_json(path / 'unity-layout.json', layouts.model_dump(mode='json'))
    write_json(context_path,{'context':context})
    from .unity_quality import review_scene, layouts_from_scene
    scene = review_scene(pid,draft,scene,catalog,root)
    write_json(path/'unity-layout.json',layouts_from_scene(scene,catalog).model_dump(mode='json'))
    latest = draft.model_copy(deep=True)
    latest.scene = scene
    latest.duration = scene.duration
    latest.fps, latest.width, latest.height = scene.fps, scene.width, scene.height
    latest.narration = '\n'.join(cue.text for shot in scene.shots for cue in shot.narration)
    latest.source_signature = signature(latest)
    prepared_data = dict(prepared_data)
    prepared_data['source_signature'] = latest.source_signature
    write_json(path / 'asset-preparation.json', prepared_data)
    studio.save_project(pid, draft=latest.model_dump(mode='json'), asset_preparation=prepared_data,
        screenplay=plan.model_dump(mode='json'), screenplay_signature=latest.source_signature,
        state='ready', error=None, planning_detail=None, current_job=None, failed_plan=None,
        pause_requested=False,quality_job=None)
    if auto_render:
        studio.render_project(pid, render_mode)
    return scene
