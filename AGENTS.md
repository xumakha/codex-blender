# Development and asset reuse

- Preserve existing projects, preferences, voice controls, saved progress, pause/resume and render frames.
  When the user deletes a project, cancel its jobs and remove its exclusive outputs/frames and
  outputs/review caches. Keep exported MP4s, reusable assets and jobs shared with live projects.
- Search `assets/asset_registry.json` and the configured library before creating geometry. Reuse a finished
  asset first, then assemble existing parts, then add a reusable procedural primitive. Custom meshes are last.
- Never rebuild the library for every video. `scripts/build_procedural_library.py --resume` is an explicit
  maintenance command; the video pipeline reads the existing library.
- Discover newly added assets from the configured library on each planning run. Include them in retrieval
  automatically; preserve validated completed project assemblies when the library grows.
- Keep source models intact. Store additions in new files, validate them and register reusable results.
- Repeated shapes share a mesh/model path. Color, size, location and motion are instance properties.
- Preserve an existing compatible rig. Add bones or separate moving parts only when the requested motion needs it.
- Export editable component recipes alongside composed GLBs; retain moving pivots through the video importer.
  Verify animated assemblies through the actual renderer as well as static previews.
- Use Z-up meters, front -Y, local child coordinates, meaningful pivots and positive scales. Blueprint rotations
  are degrees. Explicitly declare parents and moving parts; do not infer them from a video topic.
- Keep the style rounded, modular, soft voxel and warm, following `assets/references/`. Create original designs;
  do not copy game characters. Examples are acceptance data, never branches limiting the composition engine.
- Blender imports belong in lazy functions or Blender-only scripts. The server must start without importing bpy.
- Material values are content-addressed. Shared geometry must use object-linked material slots so one instance's
  appearance does not change other instances. Copy only when changing geometry or animating unique material data.
- Validate geometry, hierarchy, materials, paths, registry IDs and animation before registering assets. Render
  changed categories and inspect previews. Treat overlap warnings as candidates for inspection, not proven collisions.
- Run relevant unittest suites and `scripts/validate_procedural_library.py` for procedural changes. Use temporary
  libraries for tests. Do not erase user assets or overwrite original packs to make a test pass.
- New video defaults are 1080x1920, 30 FPS. Explicit saved user settings take priority.
- Speech follows the selected mode: auto, none, upload or TTS. Do not force music-only output globally.
- Captions use short karaoke phrases (up to four words), with a rounded orange background behind the
  current word. Preserve real word timings when available and identify estimated timing honestly.
- Natural-language decomposition uses the existing Codex planner with validated JSON. Do not execute generated code.
- New prepared videos use Blender only to create/cache reusable assets; Unity assembles scenes, animates and
  renders. Preserve the renderer of saved projects and explicit user selections.
- Review actual Unity frames at multiple times before full video output. Check framing, scale, supporting
  surfaces, sitting/feet/hand/prop contact, physical pivots and readable action timing. Use authored part bounds
  and rig geometry, not guessed topic rules. Repair failed shots only, recheck them, and retain approved work.
- Smart animation, not complex animation: choose the simplest method that yields the required rendered
  result. Every motion serves the story or explanation, with a clear start and end. Use keyframes,
  parenting, curves, shape keys or state changes before simulation; detail only what cameras see; never
  degrade the main subject to save cost. Preview at low resolution before the full render.
- Direct cameras per shot purpose (wide, medium, close-up, top-down, side, cutaway, low angle, reveal),
  framed on the relevant subject bounds with caption/social safe areas. Keep explanatory cameras still;
  move only with purpose and easing. Open with a compelling subject in the first three seconds, reveal
  inventions gradually, name them only in the final line we write, and add no title card or outro unless
  requested. Runtime guidance lives in `codex_blender/skills/` and the planner prompts.
- Keep quality reports and pause/resume checkpoints. Do not publish a video with unresolved critical visual
  issues or claim that sampled stills prove continuous collision-free animation.
- Automatically resume visual review and repair failed shots from retained checkpoints. Do not require
  manual Continue or approval for recoverable visual failures. Respect explicit user pauses, preserve
  approved shots, and retain a durable retry budget across restarts and changing review evidence.
