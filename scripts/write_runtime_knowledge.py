"""Maintain Frame Studio's original runtime knowledge package (no bpy needed)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]/'codex_blender/skills'
KNOWLEDGE = {
'object-design': ('Recognizable functional silhouettes, proportion and connected part graphs', '''Before geometry, describe function, characteristic silhouette, dimensions/ratios, front (-Y), top (+Z), recognizable parts, interfaces and moving axes. Block the main mass, then functional details. Use rounded matte low-poly forms; curved objects must remain curved. A successful mesh export does not establish correct identity.
Reuse a suitable finished asset without distorting its recognizable proportions; adapt reusable parts when needed. Missing forms may use native custom mesh vertices/faces, bounded mathematical mesh programs or curves. The catalog is a resource, not the set of allowed subjects. Never substitute an unsuitable solid primitive for a hollow, articulated or curved functional form.
Use a named parent graph with local coordinates and positive scales. Connect interfaces; do not scatter disconnected primitives. Preserve existing compatible rigs and valid pivots. Specify which defective component needs adaptation; keep other parts unchanged. Create new source files, never overwrite original models.
Native spheres have local radius 1; choose local axis proportions deliberately before rotation. Cylinders extend along local Z: a frame member between endpoints needs actual axis alignment, not only a midpoint. A two-point curve is often simpler and more reliable than guessing Euler angles. Measure the lowest world point after rotation so rounded parts do not sink into the support.
Validate silhouette from side and three-quarter views, proportion, required quantities, connectivity and usable interior. Numerical bounds alone cannot approve the design.'''),
'spatial-reasoning': ('Geometry-based placement, support, attachment and contact intervals', '''Declare relationships before choosing coordinates: on, under, inside, outside, attached, in front, behind, next to, facing, supported, connected, moving along. For each relation identify source/target geometry, local anchor or supporting surface, tolerance and active interval. Measure evaluated world geometry with parent transforms, not source sizes alone.
Place on a surface by matching the moving part's lowest evaluated point to the named surface and ensuring footprint overlap. A bounding box is a conservative envelope: an empty cavity is not a solid support. Inside requires an actual cavity; connected pipes require matching endpoints. For attachment, align named local anchors in world coordinates and preserve the desired local rest offset. Doors pivot at the hinge, wheels at axle centers.
Check start, contact, extreme and release poses. Keep held props under the hand/grip transform during contact; avoid changing world position when reparenting. Declare intended intersections at interfaces; unexplained overlap is a candidate for inspection, not proof of collision. Report untested intervals honestly.'''),
'scene-composition': ('Purpose, visual hierarchy and readable vertical staging', '''Name the shot's information goal, primary subject, action target and visible result before layout. Every prop must serve that goal. Separate foreground, action plane and restrained background. Do not line all elements up or place every root at the origin.
Use screen space intentionally: primary action large enough on a phone, negative space for the hand/prop path, lower safe area for captions. Keep decoration behind the action, avoid tangencies and inspect occlusion in real rendered frames. Rule of thirds, balance and leading lines are optional tools, never reasons to violate functional contact. Retain related environment placement between shots.
Validate that a viewer can identify actor, target and result without reading object names. Fix the failed shot only.'''),
'environment-design': ('Coherent reusable settings, terrain and scale relationships', '''Infer recognizable spatial structure from the requested environment rather than scattering random shapes. Establish human/prop scale, supporting terrain, access paths and functional zones. Use a small number of meaningful landmarks and a coherent matte natural palette.
Keep terrain subordinate to the action. Reuse the same setting assembly and stable object identities across related scenes. Library lookup is a starting point; absent environments can use original meshes, curves and reusable modules. Preserve exact requested quantities. Never let a large ground plane drive subject camera framing.
Inspect contact with actual terrain and continuity across shots. No topic-specific construction rules: reason from this setting's purpose and part relationships.'''),
'animation-principles': ('Intentional timing, key poses, arcs, easing and readable action', '''Describe actor, affected object, initial state, anticipation if useful, main contact/peak, resulting state and recovery. Assign shot-local seconds after measured narration timing. Establish key poses before adding breakdowns. A held explanatory pose is valid; do not add arbitrary motion during every silence.
Timing is when; spacing is how position changes. Use additional explicit keys for ease-in/out, arcs or follow-through when the schema's interpolation needs them. Keep mechanisms rigid and deterministic. Secondary action must not obscure the causal action. Motion of the camera alone never fulfills a physical action.
Review start/middle/end and contact/extreme beats in the actual renderer. Sampled frames cannot prove all intermediate motion is collision free.'''),
'character-animation': ('Grounded poses, meaningful gestures, grip and release', '''Preserve a compatible character rig and rest proportions. Choose a small performance that makes intent clear: body weight, facing/eyeline, limb pose and reaction. Do not leave the character inert when the narration requires an action.
For travel, coordinate root displacement with planted-foot intervals and swinging legs. Sitting requires the pelvis above the actual seat, supported feet when appropriate. Reach the hand to a named prop anchor; while gripping, the prop follows the hand at a fixed local offset. At release, preserve its world pose, then move independently. Break down unfamiliar actions into editable key poses rather than requiring a preset.
Rig bones support objects for rigid mesh weights and attachments for empty grip/pivot groups. A group's entire subtree follows that bone rigidly; do not also deform those descendants or they move twice. New hand actions can use editable bone keys or a local grip group, not only presets.
Check contact and silhouette from the story camera and a diagnostic angle, including before/after grip or release. Do not infer contact from nearby origins or bounds alone.'''),
'mechanical-animation': ('Functional moving parts, pivot axes and linked motion', '''Identify stationary frame, actuator, moving part, joint axis, travel range, connected followers and collision envelope. Use explicit empty pivots or existing bones, local transforms and rigid positive scales. Rotate a moving part, not the entire assembly, unless whole-body travel is intended.
Relate coupled movements mathematically: rolling distance to wheel angle, actuator phase to follower displacement, fill height to cavity limits. Use explicit keyframes or bounded procedural math when presets do not fit. Avoid fake bending/stretching of rigid parts and separating connected pieces during motion.
Check joint alignment and extreme states, then actual frames at the functional event. Intentional interface overlap is permitted; do not claim a physical simulation if motion is an illustrative approximation.'''),
'animation-simplification': ('Stable explanatory alternatives to expensive simulation', '''When full simulation is unnecessary, choose the simplest truthful representation: before/after state, sequential assembly, cutaway, exploded view, targeted visibility/color change, curve-based flow or a stable change of camera angle. State the approximation honestly.
Visibility is appropriate for incremental construction; rigid pieces should not grow from zero scale when that implies physical deformation. Keep retained connection pivots and final placements. For flow, use a moving marker or narrow curve inside the intended path, with correct direction and a visible source/result.
Simplify execution, not the required cause or result. Preserve narration and scene order. Do not use random arrows, particles or decoration to hide an unreadable action.'''),
'camera-direction': ('Subject and motion envelope framing rather than whole-scene bounds', '''Choose the camera from what must be understood: establish context briefly, show actor and target for interaction, close up on a mechanism, or use side/top/cutaway for spatial explanation. Keep explanatory cameras stable unless tracking has a concrete purpose.
For auto framing, explicitly declare camera.subjects as the focal object/root names. Fit evaluated bounds of those objects and descendants across key motion times; exclude large terrain and decoration. Empty subjects preserves legacy all-object framing. Check the actual vertical aspect ratio and caption safe area. Perspective framing must also consider depth and lens; never apply an orthographic formula to perspective.
Use actual rendered images to detect occlusion and clipped important parts. Frustum overlap alone is not visibility, identity or readability. Do not accept a tiny primary subject merely because its bounds intersect the frame.'''),
'visual-storytelling': ('Narration to visible cause, action and result', '''Interpret the meaning of the entire statement, not only its nouns. For each shot identify the initial problem or question, the visible causal action, and the resulting state that explains the narration. Keep actor, target and result visible at the relevant beat.
Translate abstract claims into controlled comparisons, state transitions, purposeful movement or a revealed structure. Keep unrelated variables stable in comparisons. Bind physical actions to the actual moving parts and timed intervals, not a decorative group or camera.
Reuse characters and settings for continuity. Narration keeps its selected voice and natural measured pace; extend the shot if necessary. Review whether the actual frames convey the stated relationship. A scene containing the named objects can still fail to tell the story.'''),
'scientific-visualization': ('Legible comparisons, cutaways, forces and directional flow', '''Extract the scientific relationship and assumptions before choosing graphics. Choose a controlled comparison, local cutaway, exploded mechanism, directional marker or color encoding only when it helps explain that relationship.
Maintain comparable dimensions and reference levels across comparisons; distinguish explanatory exaggeration from measured fact. Preserve an object's recognizable outer shell while exposing only the necessary interior. Keep fluid/air paths connected to their source and destination. Respect direction, height and cause/effect timing.
Do not imply quantitative physics from a hand-authored animation. Avoid global transparency or excessive graphics that hide shape. Verify the explanation against the requested content and inspect actual explanatory frames.'''),
'visual-validation': ('Evidence-based visual gate, bounded repair and honest uncertainty', '''Inspect the supplied ACTUAL rendered images with their timestamps, original brief and declared action. Check silhouette/identity, connected functional parts, proportions, support/hand/prop contact, camera focus, causal action and result. Do not infer a pass from object lists, renderer exit code or geometry checks.
Put concrete primary functional defects in issues: wrong recognizable form, missing required mechanism, unsupported primary subject, disconnected held prop, hidden main action, or a clear contradiction of the narration. Give affected object/part, timestamp, evidence and a local correction. Put cosmetic refinements and uncertainty in warnings. Do not invent defects outside this shot.
Render side and three-quarter asset views; scene start/mid/end plus contact/extreme action frames. If vision is unavailable, leave visual review pending with preview paths for human inspection. Never fabricate a visual pass. Repair only the failed geometry/layout/pivot/contact/timing, retain approved work, bound attempts, render changed output again. Sampled images do not establish continuous collision-free animation.'''),
}

REFERENCES = {
    'object-design': ('geometry-recipes.md', '''Native geometry remains unrestricted by subject. Choose exactly one custom mesh route:
- Explicit vertices and faces for arbitrary connected shapes.
- A bounded numeric mesh program, interpreted without eval/exec/import/file access.
- mesh.revolve={profile:[[0,0],[1,0],[1,2],[.9,2],[.9,.1],[0,.1]],segments:32,angle:360} for a thick open container. Coordinates are radius and Z. angle=270 makes a capped cutaway. The inner profile defines actual interior; a solid cylinder cannot hold visible contents.
Ellipsoid: kind=sphere, scale contains its local semiaxes. Curved or straight members: kind=curve with explicit local points, radius, mode=poly|bezier|nurbs. Repeated geometry shares content-addressed model data; appearance and transforms belong to each instance. Do not apply a parent transform twice.
Blender utilities also expose revolve_profile, hollow_vessel, evaluated_bounds, place_on_surface, align_anchors, create_pivot and parent_keep_world. These are app-owned helpers; model output is validated data, never unrestricted bpy code.
'''),
    'spatial-reasoning': ('geometry-spaces.md', '''For a local anchor a on object O, world point is O.matrix_world @ a using evaluated transforms. To place a source anchor on a target anchor, compute target_world - source_world and apply that WORLD translation through the source parent's inverse as appropriate. An origin is not a hand, hinge, seat or pipe endpoint unless authored there.
place_on_surface casts a vertical ray onto the actual evaluated support mesh and places the source's lowest world bound at the hit. It establishes ONE support point, not stable footprint contact or collision freedom. For an open cavity, the ray should reach its bottom, not the top of its bounding box. Reject a ray with no hit or a non-upward normal. Select the intended surface from semantic purpose and authored geometry.
Parenting for a grip must preserve world pose at binding, then keep the desired local offset. Use measured bounds and exact anchors as evidence; image inspection is still required for silhouette, occlusion and action readability.
'''),
    'mechanical-animation': ('pivots-and-grips.md', '''Separate a rigid part's geometry orientation from its motion pivot. Put an empty at the actual joint, orient the mesh under it, then animate the pivot about the declared physical axis. A disk initially rotated into another plane does not necessarily spin correctly by changing its original Euler Z. Verify the transformed axle direction.
Bone.objects binds mesh geometry with weights. Bone.attachments binds named EMPTY pivot groups with descendants to a bone in rest space. An attachment subtree must not also be bone-weighted or attached twice. Existing compatible rigs and rest pivots are retained. Exported component recipes keep the grip group and source hierarchy; the renderer creates the bone attachment at runtime.
For a new path, path_keyframes samples authored points by arc length and returns editable location keys. For intentional ease or arcs add explicit breakdown keys; do not claim physical simulation. Check rest, contact, maximum excursion and release in actual frames.
'''),
}


def main():
    for name, (description, body) in KNOWLEDGE.items():
        folder = ROOT/name
        folder.mkdir(parents=True, exist_ok=True)
        (folder/'SKILL.md').write_text('# '+name+'\n\n'+body+'\n', encoding='utf-8')
        references=['validation.md']
        if name in REFERENCES:
            filename, text=REFERENCES[name]
            (folder/filename).write_text(text,encoding='utf-8')
            references.append(filename)
        (folder/'manifest.json').write_text(json.dumps({'id': name, 'version': 1,
            'description': description, 'references': references}, indent=2)+'\n', encoding='utf-8')
        (folder/'validation.md').write_text(
            'Record the requirement, named parts, coordinate space, measured evidence, sampled times, '
            'preview paths, remaining uncertainty and targeted repair. Preserve sources and approved '
            'shots. Checks not performed must remain NOT_TESTED. Geometry checks and image inspection '
            'are separate evidence; neither proves continuous collision-free movement.\n', encoding='utf-8')


if __name__ == '__main__':
    main()
