"""Inspect GPU eligibility using the same Blender runtime as the video worker."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    if '--probe' not in sys.argv:
        from codex_blender.config import blender_command
        return subprocess.run(blender_command() + [str(Path(__file__).resolve()), '--', '--probe'],
                              cwd=ROOT, check=False).returncode
    import bpy
    from codex_blender.render_device import configure_cycles_device
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    result = configure_cycles_device(scene)
    print(json.dumps({'blender': bpy.app.version_string, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
