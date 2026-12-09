# Universal procedural asset system

The implementation runs on the existing Python 3.11.9 / Blender 5.0.1 environment. It extends the current
prompt → library preparation → screenplay → shot animation → audio → Blender frames → FFmpeg pipeline.
The server still imports Blender lazily. Existing packs and project files remain intact.

## Build and inspect

```powershell
.\.venv\Scripts\python.exe scripts/build_procedural_library.py --resume
.\.venv\Scripts\python.exe scripts/validate_procedural_library.py
```

The same operations are available through `python -m codex_blender.cli library`: `search`, `sync`,
`build --resume`, `compose`, and `validate`. Scripts accept a configured `--root` asset directory.
Use `scripts/validate_procedural_library.py --precise` for mesh surface and containment checks after
the broad moving-part bounds check; clearance inside a hollow ring is not reported as a collision.

This is a maintenance operation, not a per-video operation. The builder indexes existing GLBs, reuses
equivalent Core primitives, and adds only the new reusable library. `--only mechanical examples` rebuilds
selected categories; `--resume` skips categories with complete saved outputs. Asset previews and files are
under the configured asset folder's `procedural-v1/`; metadata is in `asset_registry.json`.

The pack contains 35 primitive APIs, 33 mechanical modules, 18 architectural modules, 27 effect prototypes,
5 acceptance assemblies, 1 inventor rig with 17 actions, and 23 material presets. Each category has a
`.blend`, contact-sheet PNG and validation report. GLBs expose the objects to the existing Studio pipeline.
The original inventor geometry is loaded from the existing reference pack and receives rigid bone weights.
Its original head, goggles, clothing, tools, colors and mesh details are retained.

In Blender Preferences → File Paths → Asset Libraries, add the `procedural-v1` directory. Its
`blender_assets.cats.txt` defines stable category IDs. Objects, category collections, materials and actions
are marked using Blender's Asset API. All exported assets use embedded procedural materials; registry
and recipe paths are relative to the configured asset root.

## Python APIs

```python
from codex_blender.primitive_generator import create_primitive
from codex_blender.material_library import get_material
from codex_blender.asset_manager import AssetManager
from codex_blender.object_builder import build

manager = AssetManager()
matches = manager.search('gear', category='mechanical')
gear = manager.load(matches[0]['asset_id'])
copy = manager.instantiate(gear, linked=True)
manager.apply_material(copy, 'copper', roughness=0.5)
manager.resize(copy, (0.6, 0.6, 0.2))

beam = create_primitive('horizontal_beam', width=2, depth=.15, height=.15,
                        color='#BE8557', bevel_radius=.02, origin='bottom')
```

`create_primitive` supports name, width/depth/height, radius, thickness, local location, degree rotation,
scale, bevel radius/segments, material, color, origin, parent, collection and resolution. Origin is `center`,
`bottom`, or a three-vector in canonical mesh coordinates. Sweep paths support reusable tube/coil shapes.
Meshes are cached by canonical geometry, resolution and wall/path parameters. Dimension and color variants
use transforms and object-linked materials; they do not create a new mesh for every size.

Material APIs support color, roughness, metallic, transmission (`transparency`) and emission. Equivalent
material settings share a datablock. Transmission represents glass/water refraction, not alpha cutout.

## Generic composition

Blueprints contain arbitrary named parts, primitive kinds or registry `asset_id`s, parameters, parent,
local location/rotation, pivot and `movable`. A part can search for an existing model before falling back
to its procedural kind. The engine validates unique names, missing parents and parent cycles.

```json
{
  "name": "Custom assembly",
  "parts": [
    {"name": "body", "kind": "rounded_cube", "parameters": {"width": 1.4, "depth": 0.7, "height": 0.8}},
    {"name": "pivot", "kind": "empty", "parent": "body", "location": [0.5, 0, 0.4], "movable": true},
    {"name": "arm", "kind": "horizontal_beam", "parent": "pivot", "location": [0.5, 0, 0]}
  ]
}
```

```powershell
.\.venv\Scripts\python.exe scripts/compose_object.py assets/procedural-v1/table.blueprint.json
.\.venv\Scripts\python.exe scripts/compose_object.py "A small articulated measuring instrument"
```

The first command needs no AI. Descriptions first search the registry; unknown descriptions go through
Codex's existing structured-output planner and validated part JSON. This uses the current Codex CLI
configuration and usage. `compile_description(..., compiler=...)` also accepts a custom planner adapter.
No generated code is executed. Successful compositions receive a content ID, `.blend`, GLB and preview,
are registered, and are reused on the next identical request.

Assemblies also export component recipes that preserve local hierarchies, attachment points and moving
pivots. The pipeline receives 84 editable recipes, including the inventor rig. Repeated components export
one content-addressed GLB under `generated/shared-components/`; Blender imports share mesh datablocks.
Per-instance colors and fading remain independent. Blueprint hashes reuse existing assemblies even when
requested through a different entry point. Resize sets absolute dimensions, including repeated calls.
Registry writers use process locks and atomic JSON replacement so concurrent work preserves entries.

## Animation and scenes

`animation_presets.apply(armature, name, start=1, duration=60)` creates reusable pose actions with semantic
bone names. Presets cover idle, walk/run, sit/stand, thinking/pointing/explaining, pickup/hold, looking
up/down, surprised/happy/confused/disappointed and celebration. They are stylized rigid-part actions,
not motion capture, facial blend shapes, automatic grip constraints or physical locomotion. Root travel
and prop constraints can be added per shot. The stored inventor recipe exposes existing meshes and rigs
to the shot planner instead of making a new character for every shot.

`animation_presets.particles` creates seeded, linked instances with count, color, size, speed, direction,
spread and visibility interval. Multiple particles share one mesh. This implementation uses instancing,
not Geometry Nodes simulation.

`scene_builder.camera` provides isometric, front/side/top, close-up/macro, dolly in/out, orbit and tracking.
`lighting` provides soft studio, daylight, indoor warm, scientific and neutral product lighting.
`compose` supports explicitly selected cutaway walls, exploded views, transformation and construction
keyframes, plus highlighting the narrated component. Interior/exterior/scientific staging accepts the
same arbitrary assemblies. Scene coordinates, references and narration drive composition, not topic names.

Orthographic cameras can use `auto_fit` to frame evaluated geometry at sampled animation frames, with
portrait aspect ratio and moving parts included. Explicit camera keyframes retain shot-level control.

## Pipeline and voice

The existing planner sees registry metadata and all GLBs through `model_inventory`. The library-first
policy prefers whole assets, then modular composition; missing geometry or required articulation is built
only after reuse fails. Successful generated additions are synchronized back to the registry. The registry
can be searched through `GET /api/asset-registry?q=gear&category=mechanical`; POST synchronizes existing files.

Voice controls are visible again. Auto synthesizes timeline narration, TTS uses the chosen text/provider,
upload mixes the chosen recording, and none suppresses speech while preserving effects and music. The
pipeline no longer forces `music_only`. Existing explicit music-only scene utilities remain supported.
New defaults are portrait 1080x1920 at 30 FPS; stored user preferences are respected.

Planner calls default to a 180-second deadline, configurable with the positive integer environment
variable `CODEX_PLANNER_TIMEOUT_SECONDS`. A timeout preserves validated checkpoints and reports a
resumable interruption. Resume retries the unfinished planner stage; partial model reasoning is not
a checkpoint. Complete valid JSON written before a stalled CLI exit is validated and saved normally.
Asset inventory timeouts try another available model once before stopping. Large completed recipes
are referenced by catalog path in the initial inventory response and hydrated locally before validation,
preserving their complete geometry, materials, rigs, pivots and parent links without AI transcription.

## Verification and limits

The acceptance script checks all 7 category `.blend`s, mesh/material sharing, all primitive APIs, the
5 generic examples, 48 linked particles, 17 rig actions, 10 cameras, 5 lighting presets and registry paths.
Missing materials/textures, invalid coordinates, zero bounds, invalid parent cycles/scales, duplicate IDs,
missing files and missing animation are errors. Moving-part bounding-box intersections are inspection
warnings; they are not an exact Boolean collision or mechanical tolerance certificate. Intentional layered
geometry and clothing can overlap. No asset is an engineering manufacturing design.

Reference review: all 5 images in `assets/references/` were inspected: interior furniture, science/lab,
vehicles/mechanics, character variants and modular town architecture. The new shapes preserve their warm
rounded visual direction. The 5 example PNGs and group contact sheets were rendered in Blender. Aesthetic
fidelity and arbitrary new compositions still require visual review; the system does not promise a
perfect model from every natural-language description.

`scripts/validate_editable_assemblies.py` round-trips all five examples through the actual video importer,
checks bounds and moving pivots, shared geometry, independent colors/fades, and precise clearance tests.
`scripts/qa_procedural_video.py` renders a six-second, 72-frame portrait video through Blender and FFmpeg:
table construction, cart wheels, washer door, house door, windmill rotor and inventor animation. It mixes
an existing cached Edge speech sample as uploaded voice and verifies AAC audio, without online AI calls.
Its report is `outputs/procedural-motion-qa/report.json`. Live online speech generation and new natural
language planning are separate from this offline run.

## Reusable assembly motions

`ShotDesign`, `Shot` and a single-scene `SceneSpec` accept `assembly_motions`. These actions use
existing editable component recipes, preserve model paths/materials/rigs and compile to normal local
location keyframes before validation or rendering. No generated Python is executed.

```json
{
  "assembly_motions": [
    {"mode":"explode","root":"AssemblyRoot","parts":[],"layout":"radial","axis":[0,0,1],"distance":0.5,"start":0.2,"end":1.2,"stagger":0.2},
    {"mode":"assemble","root":"AssemblyRoot","parts":[],"layout":"radial","axis":[0,0,1],"distance":0.5,"start":1.8,"end":2.8,"stagger":0.2}
  ]
}
```

`root` names an explicit empty assembly group. `parts=[]` selects its direct children; an explicit
list can select nested component roots, but cannot contain both an ancestor and its descendant.
Children of each selected component keep their local transforms, hinges and instance properties.
`radial` separates components away from their pivot centroid. `axis` spaces components along the
given assembly-local direction in declared order. Distances are meters in assembly-local coordinates;
rotated/scaled intermediate parents are accounted for. Use the same parts/order/settings to reassemble.
`stagger` spreads start times over a fraction of the interval. Time is local to the shot.

Existing location animation cannot overlap a new action; other keyframe channels are retained.
Bone-bound pieces cannot be detached: select their complete rig group instead. Monolithic models need
an editable component recipe before their internal parts can separate. Saved scene JSON contains the
resolved editable keyframes; the original planner output retains the compact action JSON.

`scripts/qa_assembly_motions.py` reads the configured registry and renders existing table, washer and
house assemblies through the production renderer. It verifies reassembly, arbitrary frame seeking and
unchanged source GLBs, and exports a video plus contact sheet under `outputs/assembly-motion-qa/`.
