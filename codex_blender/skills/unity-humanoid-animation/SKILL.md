# Unity Humanoid and Mixamo animation

When available_animation_clips lists verified human_motion clips, prefer a compatible clip for the required action. Select its exact id in animation_clips, identify its placement and shot-local start/end, offset, speed and loop. Choose by the visible action and clip metadata; never invent an unavailable clip.

For a prepared rig declare its exact rig name and humanoid_bones mapping from canonical Humanoid roles to real authored bone names. Map hips, spine, head, both upper/lower arms and hands, both upper/lower legs and feet from the supplied rig geometry. Preserve existing bones, joint locations and rest proportions. If the rig is not humanoid or lacks required joints, retain editable node animation.

Clip motion controls mapped bones; do not author competing node tracks on those bones. Facial or prop nodes outside that mapping may retain separate keys. Placement keys provide the root trajectory: the renderer disables clip root motion. Match that trajectory and speed to foot planting rather than letting the body slide. Trim and offset the clip to align with narration/action beats. Inspect contact, silhouettes and transitions in multiple rendered Unity frames.
