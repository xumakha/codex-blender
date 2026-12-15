"""Compact Unity scene planning: place reusable assemblies and animate named nodes."""
import hashlib
import json
from pydantic import Field

from .models import (Model, Vec3, Color, Keyframe, Camera, AreaLight, NodeTrack,
                     ActionBinding, Object, Shot, SceneSpec, AnimationClipUse, ReachUse)
from .jobs import write_json
from . import standard_sets as sets
from .spatial_relations import SpatialRelation, resolve_relations, check_layout
from .cinematography import Framing, Director, action_side
from .unity_layout_cache import (REVISION as CONTEXT_REVISION, LayoutContracts, brief_contract,
                                 layout_key, save_layout_checkpoint)


class Placement(Model):
    name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    requirement: str
    location: Vec3 = (0, 0, 0)
    rotation: Vec3 = (0, 0, 0)
    scale: Vec3 = (1, 1, 1)
    visible: bool = True
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=100)
    # Optional intent; the compiler computes the rest location from measured geometry.
    relation: SpatialRelation | None = None

    on_stage: bool | None = None
    OMIT_IF_NONE = ('relation', 'on_stage')


class Label(Model):
    name: str
    text: str = Field(max_length=2000)
    location: Vec3
    scale: Vec3 = (1, 1, 1)
    color: Color = '#FFFFFF'
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=100)


class UnityLayout(Model):
    repair_base: sets.RepairBase | None = None
    shot_index: int = Field(ge=0, le=59)
    background: Color
    ambient: float = Field(ge=0, le=10)
    lights: list[AreaLight] = Field(max_length=10)
    camera: Camera
    placements: list[Placement] = Field(min_length=1, max_length=60)
    node_tracks: list[NodeTrack] = Field(default_factory=list, max_length=150)
    animation_clips: list[AnimationClipUse] = Field(default_factory=list,max_length=60)
    labels: list[Label] = Field(default_factory=list, max_length=20)
    bindings: list[ActionBinding] = Field(default_factory=list, max_length=40)
    # Optional shot intent; when set, the compiler solves camera from the subjects' bounds.
    framing: Framing | None = None
    # Optional arm IK reaches layered over playing clips (hand contact with props and controls).
    reaches: list[ReachUse] | None = Field(default=None, max_length=12)

    OMIT_IF_NONE = ('framing', 'reaches', 'repair_base')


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
        if composition.camera != shot.camera:
            # An explicit repaired camera replaces the solved preset.
            shot.framing = None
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
            if previous.relation is not None and (tuple(previous.location), tuple(previous.rotation),
                                                  tuple(previous.scale)) != (tuple(placement.location),
                                                  tuple(placement.rotation), tuple(placement.scale)):
                previous.relation = None
            previous.location, previous.rotation, previous.scale = placement.location, placement.rotation, placement.scale
    return layouts


INSTRUCTIONS = '''Plan camera, placement and motion for the supplied storyboard shots using the supplied
finished reusable assemblies. Unity, not Blender, assembles and renders the scenes. Return JSON only.
Leave repair_base null for new shots. Combine the closest base with custom story geometry.
For countryside the dirt road runs along X at Y=36..40. Connect routes at the stage edge.
For custom outdoor locations, align independent supports at one level. Grass and distant scenery
are automatic. Frame the action, excluding terrain and backdrop from subjects.
When shot.stage is given the backdrop, lighting and support already exist. Do not add them.
Use character_support for people when stage.walkable is false. Keep props on the stage.
Place the main action inside stage.size centred on stage.centre. For each independent resting
root set on_stage=true, with desired world XY and rest pose. The compiler seats its measured
bottom and shifts location keys with it. Use false for airborne items, raised or attached props
and relation-driven placements. Include framing with subject placement names only.
For portrait choose medium for the whole lead with set context, wide for more setting.
Use close_up for details. Prefer a three-quarter view (front_left or front_right) within the supplied camera zones, away from walls and side props.
When available_animation_clips is supplied, prefer a verified clip matching the action, mood and
timing. Select its exact id, placement name, interval and rig from humanoid_rigs[requirement].
Skip excluded_rigs pairs [requirement, rig]. Return humanoid_bones={} for that named rig.
The compiler supplies the exact mapping.
Trim using offset and speed, loop only cycles. Keep consecutive intervals adjacent without overlap.
Match walk placement speed to planted feet. Set ground_feet=true except for airborne motion.
For continuous one-hand carrying set grip={prop:placement name, hand:LeftHand or RightHand,
handle:prop-local Z-up handle point in meters before scaling}. Author prop rotation/scale keys.
Otherwise set grip=null. For pickup/release use independent prop keys timed to the contact.
For a walk/run cycle on a moving placement set match_travel=true: playback is retimed so planted feet do
not slide. Between adjacent clips set blend_in (0.2-0.4 s for idle->walk or walk->stop; omit for 0.15 s).
For a hand touching, pressing or reaching for something while a clip plays, add reaches=[{object, hand,
target, node?, point: target-local Z-up meters, start, contact, release, end, lean}] (contact = touch
moment; lean 0.03-0.06 m shifts weight toward the target). Omit reaches when there is no hand contact.
Use node animation when no suitable clip or rig is supplied, or contact requires custom poses.
Do not animate mapped bones with node tracks at the same time. Root motion stays in placement keys.
No tools, scripts or code. Do not rebuild the component geometry or enumerate every part as an object.
PREFER INTENT OVER ARITHMETIC. For a placement that rests on, sits in, stands beside or attaches to another,
set relation={relation, target, side?, gap, offset, surface_node?, second_target?, face?}; the compiler
computes its rest location from measured bounds and support_surfaces and shifts its location keys with it.
relation: on_top_of|supported_by (highest measured face that fits), inside (lowest fitting cavity face),
under, beside|in_front_of|behind (same floor level, gap meters), attached_to|connected_to (touching face),
aligned_with (side by side, shared front plane), between (needs second_target). Sides are the target's own
axes seen from its front: right=+X, left=-X, front=-Y, back=+Y, top, bottom. face=placement turns to face
it. Use surface_node to pick an exact supplied node (seat, shelf, tabletop). Leave the anchor root, e.g.
floor or room, without relation. Relations cannot form cycles.
For each shot also set framing={shot, subjects, side, focus?, move?, start, end?}: the compiler then
solves the camera from the subjects' bounds across their motion, inside the portrait safe area (captions
below 20%, UI right 15%). shot: establishing|wide|medium|close_up|extreme_close_up|over_the_shoulder|
low_angle|high_angle|top_down|orthographic_side|cutaway|tracking|reveal|hero. subjects: placement names,
the lead first (over_the_shoulder: [shoulder owner, looked-at]). side: the lead's front|front_left|
front_right|left|right|back|back_left|back_right. move: static|push_in (inner change)|pull_out (context
or result)|follow (subject crosses space). Only one move per shot. Keep side consistent across shots of
the same subjects (180-degree rule). With framing set, camera is replaced by the solved one.
When a shot carries direction, it is the director's decision: stage main_action so silent_read is true
from the images alone, show before then after, use direction.shot as framing.shot and the placements of
direction.subjects as framing subjects. Secondary actions stay small and never hide the main action.
Each placement references ONE requirement and instantiates its existing asset hierarchy and rig.
Include every requirement in each shot's required list. Reuse original identity and geometry.
Coordinates and camera vectors remain Blender Z-up meters, front -Y. Locations/rotations of placements
are world transforms of the reusable assembly root. Positive scales only. Camera looks at target.
Inspect actual assembly bounds: some environments are broad and others are table-sized. Place models
to establish contact rather than float or overlap. Camera must frame the intended subject at every key;
The placement origin is NOT necessarily at the geometry center or feet. Assembly local bounds may be
offset far from zero. For local anchor p, world=location+R*(scale*p); subtract that rotated offset
from the desired world anchor when placing or turning a model. Preserve authored pivots and assets.
portrait output needs extra horizontal room. Camera motion should be slow and readable. auto_fit=false.
Choose each camera for the shot's purpose: wide to introduce space, medium for story, close-up for
emotion/detail, top-down for layout, side for motion, low angle for scale; isometric is optional.
Frame the relevant subjects' bounds, not the whole scene, large enough to read on a phone. Keep
explanatory cameras static; move only with a story purpose, eased, with no continuous orbit, shake or
repeated zoom. Keep screen direction consistent and cut rather than travel between unrelated views.
Prefer moderate lenses (or orthographic for diagrams) over distorting wide angles.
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
The first light is directional, aimed from location at the world origin, and casts shadows.
Remaining lights are point lights without shadows (range 60); intensity=clamp(energy/1200,0.05,8).
All lights are constant: showing a lamp mesh does not illuminate the room. Stage contrast using
actual light placement and visible prepared parts. Do not promise unsupported light animation.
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
Never add ending titles, title cards or outro shots the storyboard does not request.
Avoid unnecessary decorative effects and motion that serves neither the story nor the explanation. Keep the JSON compact: empty keyframes on static placements,
only named nodes that move get tracks, and no redundant full rig/component definitions.
'''


def build_scene(layouts, plan, catalog, draft):
    from .unity_backend import compile_packet
    if [shot.shot_index for shot in layouts.shots] != list(range(len(plan.shots))):
        raise ValueError('Unity layouts must cover every storyboard shot once in order')
    shots, direction_warnings, previous_side = [], [], None
    for layout, brief in zip(layouts.shots, plan.shots):
        layout = layout.model_copy(deep=True)
        duration = brief.end - brief.start
        base = sets.base_for(brief, layout)
        if base in sets.IDS:
            sets.stage_layout(base, layout, catalog,
                              (brief.direction.elevated_support or ()) if brief.direction else ())
        directed = layout.framing is not None or any(p.relation is not None for p in layout.placements)
        if directed:
            unknown = sorted({p.requirement for p in layout.placements} - set(catalog))
            if unknown:
                raise ValueError('Unknown prepared assembly: ' + ', '.join(unknown))
            notes = resolve_relations(layout.placements, catalog)
            related = {p.name: p.relation.target for p in layout.placements if p.relation is not None
                       and p.relation.relation in ('inside', 'attached_to', 'connected_to', 'on_top_of', 'supported_by')}
            notes += check_layout(layout.placements, catalog, related=related)
            if layout.framing is not None:
                director = Director(layout.placements, catalog, plan.width, plan.height, duration)
                layout.camera, camera_notes = director.solve(
                    layout.framing, zones=sets.cameras(base) if base else None)
                notes += camera_notes
                subjects = layout.framing.subjects
                layout.camera.subjects = subjects
                key = tuple(sorted({next(p.requirement for p in layout.placements if p.name == n) for n in subjects}))
                side = action_side(layout.camera, [director.box_at(n, 0) for n in subjects])
                if previous_side and previous_side[0] == key and side and previous_side[1] and side != previous_side[1]:
                    notes.append('camera crosses the action line from the previous shot (screen direction flips)')
                previous_side = (key, side)
            direction_warnings += [f'Shot {layout.shot_index+1}: {note}' for note in dict.fromkeys(notes)]
        # Speech timing is accumulated floating point. Snap only sub-millisecond
        # endpoint error; do not shorten real motion or change any narration.
        keys = [key for item in [*layout.placements, *layout.labels, *layout.node_tracks] for key in item.keyframes]
        keys += layout.camera.keyframes
        for key in keys:
            if abs(key.time - duration) < .001:
                key.time = duration
        for use in layout.animation_clips:
            if not draft.use_mixamo:
                raise ValueError('Mixamo chưa bật cho dự án này')
            if abs(use.end - duration) < .001:
                use.end = duration
            if not use.humanoid_bones:
                from .mixamo import rig_profiles, motion_review
                placement = next((p for p in layout.placements if p.name == use.object), None)
                profiles = rig_profiles(catalog.get(placement.requirement, {})) if placement else {}
                if use.rig not in profiles:
                    raise ValueError('Chọn đúng rig Humanoid được cung cấp hoặc dùng node_tracks')
                geometry = catalog[placement.requirement]['rig_geometry'][use.rig]
                if use.clip in motion_review(geometry):
                    raise ValueError('Clip không phù hợp với tỷ lệ rig đã kiểm tra, hãy dùng node_tracks')
                use.humanoid_bones = profiles[use.rig]
        for binding in layout.bindings:
            if abs(binding.end - duration) < .001:
                binding.end = duration
        required = {element.requirement_id for element in brief.elements
                    if element.requirement_id and element.construction != 'overlay'}
        provided = {item.requirement for item in layout.placements}
        if required - provided:
            raise ValueError(f'Cảnh Unity {layout.shot_index+1} ({brief.title}): '
                             'thiếu nhóm asset đã chuẩn bị: ' + ', '.join(sorted(required - provided)))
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
        for reach in layout.reaches or []:
            if {reach.object, reach.target} - names:
                raise ValueError(f'Shot {layout.shot_index+1}: reach object/target must be placements of this shot')
        animation_notes = []
        for use in layout.animation_clips:
            item = next(o for o in objects if o.name == use.object)
            if use.ground_feet and not use.match_travel and use.loop:
                from .unity_backend import travel_speed
                speed = travel_speed(item.model_dump(mode='json'), use.start, use.end)
                if speed > .25:
                    animation_notes.append(f'{use.object} travels {speed:.2f} m/s on a looping clip without '
                                           'match_travel; planted feet may slide')
        direction_warnings += [f'Shot {layout.shot_index+1}: {note}' for note in animation_notes]
        if {binding.action_index for binding in layout.bindings} != set(range(len(brief.actions))):
            raise ValueError('Unity bindings must cover all storyboard actions')
        for binding in layout.bindings:
            if set(binding.objects) - names or not 0 <= binding.start < binding.end <= duration:
                raise ValueError(f'Shot {layout.shot_index}: invalid Unity action binding interval or object')
            candidates = [track.keyframes for track in layout.node_tracks if track.object in binding.objects]
            candidates += [item.keyframes for item in objects if item.name in binding.objects]
            clip_motion=any(use.object in binding.objects and max(use.start,binding.start)<min(use.end,binding.end)
                            for use in layout.animation_clips)
            if not clip_motion and not any(any(binding.start - .001 <= key.time <= binding.end + .001 for key in keys) for keys in candidates):
                raise ValueError('Unity action binding needs explicit motion/visibility keyframes')
        if base:
            transform = sets.ground_transform(layout, catalog, duration) if base == 'auto-ground' else None
            sets.attach(base, layout, objects, transform)
        shots.append(Shot(**brief.model_dump(), objects=objects, rigs=[], ground=False,
            background=layout.background, floor=layout.background, ambient=layout.ambient,
            lights=layout.lights, camera=layout.camera, node_tracks=layout.node_tracks, animation_clips=layout.animation_clips,
            reaches=layout.reaches, bindings=layout.bindings, element_bindings=[],
            prepared_placements={placement.name: placement.requirement for placement in layout.placements}))
    scene = SceneSpec(renderer='unity', title=plan.title, project_name=plan.project_name,
        prompt=draft.prompt, duration=plan.duration, fps=plan.fps, width=plan.width, height=plan.height,
        samples=draft.samples, shots=shots, font=plan.font, music=draft.music or plan.music,
        music_style=plan.music_style, music_cues=plan.music_cues, effects=plan.effects,
        captions=plan.captions, voice_volume=draft.voice_volume, music_volume=draft.music_volume,
        duck_music=draft.duck_music, speech_enabled=draft.voice_mode == 'auto',
        use_timed_voice=draft.voice_mode == 'auto', warnings=[*plan.warnings, *direction_warnings][:30])
    return scene


def repair_cached_layouts(pid, draft, root, plan, catalog, layouts, task, planner, save=None, *,
                          previous_context=None, source_scene=None, source_catalog=None, report=None):
    """Plan or recover each shot using its actual storyboard and asset provenance."""
    from . import studio
    from .unity_backend import compile_packet
    from .process_control import checkpoint
    contracts = LayoutContracts(plan, catalog, draft, root)
    origins = {}
    if source_scene is not None and source_scene.renderer == 'unity' and source_scene.shots:
        from .unity_quality import _plan, layouts_from_scene
        old_contracts = LayoutContracts(_plan(source_scene, draft), source_catalog or catalog, draft, root)
        for index, shot in enumerate(source_scene.shots):
            try:
                single = source_scene.model_copy(update={'shots': [shot]})
                old = layouts_from_scene(single, source_catalog or catalog).shots[0]
                old.shot_index = index
                origins[index, layout_key(old)] = old_contracts.record(old)
            except (OSError, ValueError, KeyError):
                continue
    manifest = previous_context if isinstance(previous_context, dict) else {}
    if manifest.get('revision') == CONTEXT_REVISION:
        records = manifest.get('shots', [])
        for record in records if isinstance(records, list) else []:
            if (isinstance(record, dict) and isinstance(record.get('shot_index'), int)
                    and isinstance(record.get('layout_key'), str)):
                origins[record['shot_index'], record['layout_key']] = record
    legacy_current = (manifest.get('revision') != CONTEXT_REVISION and manifest.get('context') ==
                      hashlib.sha256(json.dumps(task, sort_keys=True).encode()).hexdigest())
    candidates = []
    for shot in layouts.shots if layouts else []:
        previous = shot.model_copy(deep=True)
        candidates.append((previous, origins.get((shot.shot_index, layout_key(shot)))))
    # Match known intent first, so inserting/reordering shots does not steal a
    # still-compatible layout merely because its old numeric index was reused.
    assigned, available = {}, set(range(len(candidates)))
    for index, brief in enumerate(plan.shots):
        match = next((token for token in sorted(available)
                      if candidates[token][1] and candidates[token][1].get('brief') == brief_contract(brief)), None)
        if match is not None:
            assigned[index] = candidates[match]
            available.remove(match)
    for index in range(len(plan.shots)):
        if index not in assigned:
            match = next((token for token in sorted(available)
                          if candidates[token][0].shot_index == index), None)
            if match is not None:
                assigned[index] = candidates[match]
                available.remove(match)
    current, checked, errors = {}, set(), {}
    validators = {}
    for index in range(len(plan.shots)):
        previous, origin = assigned.get(index, (None, None))
        if previous is not None:
            previous.shot_index = index
            current[index] = previous
        brief = plan.shots[index]
        local = brief.model_copy(deep=True)
        for cue in local.narration:
            cue.start -= brief.start
            cue.end -= brief.start
        local.start, local.end = 0, brief.end-brief.start
        single_plan = plan.model_copy(update={
            'shots': [local], 'duration': local.end, 'music_cues': [], 'effects': [],
        })

        def validate(value, index=index, brief=brief, single_plan=single_plan):
            if value.shot_index != index:
                raise ValueError(f'Unity repair must preserve shot_index={index}')
            single = value.model_copy(update={'shot_index': 0}, deep=True)
            try:
                scene = build_scene(UnityLayouts(shots=[single]), single_plan, catalog, draft)
            except ValueError as exc:
                message = str(exc).replace(f'Cảnh Unity 1 ({brief.title}): ', '', 1)
                raise ValueError(message) from exc
            compile_packet(scene, root)
        validators[index] = validate
        try:
            if previous is None:
                raise ValueError('Chưa có bố cục cho cảnh này')
            validate(previous)
            expected = contracts.record(previous)
            if origin:
                if origin.get('brief') != expected['brief'] or origin.get('settings') != expected['settings']:
                    raise ValueError('Kịch bản, yêu cầu hoặc thời lượng cảnh đã thay đổi')
                if origin.get('assemblies') != expected['assemblies']:
                    raise ValueError('Hình học hoặc cấu trúc asset dùng trong cảnh đã thay đổi')
            elif previous_context is not None and not legacy_current:
                raise ValueError('Bố cục cũ chưa có bằng chứng khớp với kịch bản hiện tại')
        except ValueError as exc:
            errors[index] = str(exc)
        else:
            checked.add(index)

    def notify():
        if report:
            report({'total': len(plan.shots), 'checked': sorted(checked), 'invalid': [
                {'shot_index': index, 'title': plan.shots[index].title, 'error': error}
                for index, error in sorted(errors.items())]})
    notify()
    for index in list(errors):
        previous = current.get(index)
        if previous is not None and not draft.auto_repair:
            continue
        checkpoint(pid)
        studio.save_project(pid, planning_detail=f'Unity: chuẩn bị cảnh {index+1}/{len(plan.shots)}; giữ các cảnh hợp lệ')
        required = set(task['shots'][index]['required'])
        used = required | ({item.requirement for item in previous.placements} if previous else set())
        repair_task = {
            'dimensions': task['dimensions'], 'style': task['style'],
            'shot': task['shots'][index], 'brief': plan.shots[index].model_dump(mode='json'),
            'assemblies': {key: value for key, value in task['assemblies'].items() if key in used},
            'previous_layout': previous.model_dump(mode='json') if previous else None,
            'validation_error': errors[index],
        }
        if draft.use_mixamo:
            from .mixamo import planning_context
            repair_task.update(planning_context(repair_task['assemblies']))
        try:
            def validate_new(value):
                if value.repair_base is not None:
                    raise ValueError('Reserve repair_base for rendered shot repairs')
                if sets.base_for(plan.shots[index], value) and value.framing is None:
                    raise ValueError('Supply framing with topic subjects for the standard set')
                validators[index](value)

            fixed = planner(pid, draft, root, UnityLayout, repair_task,
                INSTRUCTIONS+'\nPlan or repair ONLY the supplied shot for the current storyboard. '
                'Return one UnityLayout with the exact shot_index. Add missing required placements '
                'using the existing assemblies. Preserve working placements, motion, labels and '
                'action bindings wherever possible. Other shots are retained by the app.',
                f'unity-layout-shot-{index+1:02d}-repair', validate_new, images=[],
                attempts=1+(draft.max_repair_attempts if draft.auto_repair else 0), timeout_seconds=180)
            validate_new(fixed)
        except ValueError as exc:
            errors[index] = str(exc)
        else:
            current[index] = fixed
            checked.add(index)
            del errors[index]
            if save:
                save(UnityLayouts(shots=[current[i] for i in sorted(current)]), checked)
        notify()
    if errors:
        raise ValueError('Unity: bố cục chưa khớp kịch bản; đã giữ các cảnh hợp lệ. '+ '; '.join(
            f'Cảnh {index+1} ({plan.shots[index].title}): {error}' for index, error in sorted(errors.items())))
    return UnityLayouts(shots=[current[i] for i in range(len(plan.shots))])


def validate_render_scene(scene, catalog, draft, root):
    """The render/resume route must honor the same layout contract as planning."""
    from .unity_quality import layouts_from_scene, _plan
    from .unity_backend import compile_packet
    rebuilt = build_scene(layouts_from_scene(scene, catalog), _plan(scene, draft), catalog, draft)
    def sources(value):
        return {(index, obj.name): obj.asset for index, shot in enumerate(value.shots)
                for obj in shot.objects if obj.kind == 'model'}
    if sources(scene) != sources(rebuilt):
        raise ValueError('Cảnh còn tham chiếu phiên bản assembly cũ')
    compile_packet(scene, root)


def plan_prepared(pid, draft, root, plan, preparation, prepared_data, *, auto_render=False, render_mode='video'):
    from . import studio
    from .director import call_planner
    from .planning import signature
    from .unity_assets import prepare
    from .unity_backend import compile_packet
    path = studio.project_path(pid)
    studio.save_project(pid, planning_detail='Đang đóng gói asset Blender để dựng cảnh trong Unity')
    old_catalog_path = path / 'unity-preparation/unity-asset-catalog.json'
    try:
        old_catalog = json.loads(old_catalog_path.read_text(encoding='utf-8'))
        if not isinstance(old_catalog, dict):
            old_catalog = {}
    except (OSError, ValueError):
        old_catalog = {}
    catalog = prepare(preparation.requirements, root, path / 'unity-preparation')
    if draft.use_gemini_textures:
        from .gemini_textures import enhance
        from .process_control import checkpoint
        catalog=enhance(catalog,root,path/'unity-preparation',enabled=True,checkpoint=lambda:checkpoint(pid))
    compact = {key: {name: item[name] for name in ('name', 'bounds', 'nodes', 'rigs', 'spatial', 'rig_geometry')}
               for key, item in catalog.items()}
    for key, item in catalog.items():
        compact[key]['hidden_nodes'] = [name for name, defaults in item.get('node_defaults', {}).items()
                                       if not defaults.get('visible', True)]
    task = {'dimensions': [plan.width, plan.height], 'style': plan.style,
            'assemblies': compact, 'shots': [{'shot_index': i, 'title': shot.title,
                'duration': round(shot.end - shot.start, 6), 'setting': shot.setting, 'actions': shot.actions,
                'setting_type': shot.setting_type, 'standard_set': shot.standard_set,
                **({**sets.support_context(shot.standard_set),
                    'camera_zones': {k: v.model_dump() for k,v in sets.cameras(shot.standard_set).items()}} if shot.standard_set in sets.IDS else {}),
                'required': sorted({e.requirement_id for e in shot.elements
                                    if e.requirement_id and e.construction != 'overlay'}),
                **({'direction': shot.direction.model_dump(mode='json')} if shot.direction else {})}
                for i, shot in enumerate(plan.shots)]}
    studio.save_project(pid, planning_detail='Unity: kiểm tra và chuẩn bị bố cục theo từng cảnh')
    layout_path = path / 'unity-layout.json'
    context_path = path/'unity-layout-context.json'
    try:
        previous_context = json.loads(context_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        previous_context = {}
    layouts = None
    if layout_path.is_file():
        try:
            layouts = UnityLayouts.model_validate_json(layout_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            # Salvage independently parseable rows from an interrupted/older cache.
            try:
                rows = json.loads(layout_path.read_text(encoding='utf-8')).get('shots', [])
                valid = []
                for row in rows:
                    try:
                        valid.append(UnityLayout.model_validate(row))
                    except ValueError:
                        pass
                layouts = UnityLayouts(shots=valid) if valid else None
            except (OSError, ValueError, TypeError, AttributeError):
                pass
    if layouts is None and draft.scene and draft.scene.renderer == 'unity':
        from .unity_quality import layouts_from_scene
        valid = []
        for index, shot in enumerate(draft.scene.shots):
            try:
                single = draft.scene.model_copy(update={'shots': [shot]})
                row = layouts_from_scene(single, old_catalog or catalog).shots[0]
                row.shot_index = index
                valid.append(row)
            except ValueError:
                continue
        layouts = UnityLayouts(shots=valid) if valid else None
    contracts = LayoutContracts(plan, catalog, draft, root)
    layouts = repair_cached_layouts(pid, draft, root, plan, catalog, layouts, task, call_planner,
        lambda value, checked: save_layout_checkpoint(path, value, contracts, checked),
        previous_context=previous_context, source_scene=draft.scene, source_catalog=old_catalog or catalog,
        report=lambda value: write_json(path/'unity-layout-validation.json', value))
    scene = build_scene(layouts, plan, catalog, draft)
    compile_packet(scene, root)
    save_layout_checkpoint(path, layouts, contracts)
    from .unity_quality import review_scene, layouts_from_scene
    scene = review_scene(pid,draft,scene,catalog,root)
    save_layout_checkpoint(path, layouts_from_scene(scene,catalog), contracts)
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
