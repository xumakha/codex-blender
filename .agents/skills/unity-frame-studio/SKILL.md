---
name: unity-frame-studio
description: Work on Frame Studio Unity scenes, rendering, Humanoid/Mixamo animation, and optional Gemini UV textures while preserving its prepared-asset and checkpoint pipeline. Use for this project's Unity integration, not unrelated Unity projects.
---

# Frame Studio Unity

Find the linked Editor project in `studio-data/unity-sync.json` and read the repository AGENTS.md. The source bridge is in `codex_blender/resources/unity`; `unity_backend.install` copies it while preserving Unity meta GUIDs. Before installing changed C# code, let an active render reach a saved checkpoint. Resume only work this task paused; preserve explicit user pauses.

Read the Unity MCP project/info, editor/state and custom-tools resources before choosing tools. Verify changed Unity APIs with unity_reflect. After compilation check read_console before using new types. Keep generated scenes separate from the user's scene.

The validated JSON planner chooses existing assets and simple motion. Blender creates/cache-bakes reusable GLBs; Unity assembles, samples absolute shot-local time and renders. Keep authored aliases, rig axes, pivots, component recipes, approved shots and retained frames. For unsupported source geometry, repair the failed component or create a validated replacement in new files.

Mixamo uses user-imported FBX clips under Assets/FrameStudio/Library/animations/mixamo. Use only catalog clips whose human_motion is verified. Procedural rigs require an explicit Humanoid-role mapping to actual bones; preserve their joint geometry. Clip sampling uses manual Playables and disables root motion. Root trajectory remains placement animation. Avoid competing tracks on mapped bones; facial/prop keys can remain independent. Inspect planted feet, sitting, grip/release and transitions in real Unity frames.

Gemini is an optional texture helper. Both the service switch and project option gate generation. Missing keys, quota/network errors and UV/material failures fall back to the original assembly without stopping ordinary creation. Store secrets only in ignored server credentials; never return them in project JSON, browser state or logs. Texture images modify UV/materials on a new mesh variant; photogrammetry/splats keywords do not reconstruct geometry. Preserve rigs and source geometry, verify actual output pixel size, and report 8K model upsampling honestly.

Run the relevant Python suites, a real Blender UV/export check and real Unity frame samples for animation changes. Static previews do not prove continuous collision-free movement.
