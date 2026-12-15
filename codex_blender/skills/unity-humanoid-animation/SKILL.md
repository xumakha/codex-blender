# unity-humanoid-animation

Cover listeners too. Idle in gaps, gesture on each line and react to the result. Check planted feet on the walkable floor beside worktops.

In animation_clips use exact verified human_motion IDs from available_animation_clips. Match the visible action. Set placement, shot-local start/end, offset, speed and loop.

Select the exact humanoid_rigs name, skip excluded_rigs pairs and leave humanoid_bones={} for role mapping. Keep rest joints intact. Use editable node keys for incompatible rigs.

Disable ground_feet only while airborne. For a carry, grip takes an independent prop, LeftHand or RightHand and a prop-local handle before scaling. The hand drives translation. Key rotation and scale separately, with contact keys for pickup and release.

Clips own mapped bones. Key only independent facial and prop nodes alongside them. Root motion is disabled. Match placement keys to foot plants and offset the clip to the narration. Inspect contact, silhouettes and transitions in Unity frames.
Split travel and stationary beats at the stop. Use match_travel only on the moving cycle. Finish blend_in before the first planted step or reaches.contact. Keep the target still from contact to release for a fixed press.
