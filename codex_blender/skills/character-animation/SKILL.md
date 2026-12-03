# character-animation

Preserve a compatible character rig and rest proportions. Choose a small performance that makes intent clear: body weight, facing/eyeline, limb pose and reaction. Do not leave the character inert when the narration requires an action.
For travel, coordinate root displacement with planted-foot intervals and swinging legs. Sitting requires the pelvis above the actual seat, supported feet when appropriate. Reach the hand to a named prop anchor; while gripping, the prop follows the hand at a fixed local offset. At release, preserve its world pose, then move independently. Break down unfamiliar actions into editable key poses rather than requiring a preset.
Rig bones support objects for rigid mesh weights and attachments for empty grip/pivot groups. A group's entire subtree follows that bone rigidly; do not also deform those descendants or they move twice. New hand actions can use editable bone keys or a local grip group, not only presets.
Check contact and silhouette from the story camera and a diagnostic angle, including before/after grip or release. Do not infer contact from nearby origins or bounds alone.
