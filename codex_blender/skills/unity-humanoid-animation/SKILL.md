# Unity Humanoid and Mixamo animation

When available_animation_clips lists verified human_motion clips, prefer a compatible clip for the required action. Select its exact id in animation_clips, identify its placement and shot-local start/end, offset, speed and loop. Choose by the visible action and clip metadata; never invent an unavailable clip.

Select the exact rig name from humanoid_rigs for the placement requirement. Leave humanoid_bones={} so the compiler resolves the supplied role mapping. Skip excluded_rigs pairs [requirement, rig]. Preserve existing bones, joint locations and rest proportions. If the rig lacks a compatible profile, retain editable node animation.

Set ground_feet for supported motion and disable it for airborne action. For continuous one-handed carrying, grip selects an independent prop placement, LeftHand or RightHand and a prop-local handle point before scaling. The hand drives translation while placement keys control rotation and scale. Use separate contact-timed keys for pickup and release.

Clip motion controls mapped bones; do not author competing node tracks on those bones. Facial or prop nodes outside that mapping may retain separate keys. Placement keys provide the root trajectory: the renderer disables clip root motion. Match that trajectory and speed to foot planting rather than letting the body slide. Trim and offset the clip to align with narration/action beats. Inspect contact, silhouettes and transitions in multiple rendered Unity frames.
