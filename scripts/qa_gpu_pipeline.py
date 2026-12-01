"""Render one saved video frame and encode a short GPU sample without changing the job."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', required=True)
    parser.add_argument('--frame', type=int, default=10)
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(prefix='gpu-pipeline-qa-', dir=ROOT/'outputs'))
    cache = folder/'optix-cache'
    cache.mkdir()
    os.environ.setdefault('OPTIX_CACHE_PATH', str(cache))
    import bpy
    import imageio_ffmpeg
    from codex_blender.jobs import job_path, write_json
    from codex_blender.render_artifacts import complete_png
    from codex_blender.render_device import configure_cycles_device, render_still
    from codex_blender.video_encoding import encode_video_command, nvenc_support

    bpy.ops.wm.open_mainfile(filepath=str(job_path(args.job)/'scene.blend'), load_ui=False, use_scripts=False)
    scenes = sorted((scene for scene in bpy.data.scenes if scene.camera), key=lambda scene: scene.name)
    settings = {scene.name: configure_cycles_device(scene) for scene in scenes}
    assert all(value['device'] == 'GPU' and value['denoising_device'] == 'GPU' for value in settings.values()), settings
    scene = scenes[0]
    bpy.context.window.scene = scene
    scene.frame_set(min(max(args.frame, scene.frame_start), scene.frame_end))
    scene.render.filepath = str(folder/'gpu.png')
    start = time.perf_counter()
    render_still(scene)
    elapsed = time.perf_counter()-start
    assert scene.cycles.device == 'GPU' and scene.cycles.denoising_use_gpu
    assert complete_png(folder/'gpu.png')
    executable = imageio_ffmpeg.get_ffmpeg_exe()
    assert nvenc_support(executable)[0], nvenc_support(executable)
    encode_video_command([executable, '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1',
        '-i', str(folder/'gpu.png'), '-t', '0.2', '-r', '30', '-pix_fmt', 'yuv420p', str(folder/'gpu.mp4')], cwd=folder)
    subprocess.run([executable, '-v', 'error', '-xerror', '-i', str(folder/'gpu.mp4'),
                    '-frames:v', '1', '-f', 'null', '-'], check=True, timeout=30)
    report = {'job': args.job, 'blender': bpy.app.version_string, 'settings': settings,
              'frame': scene.frame_current, 'render_seconds': round(elapsed, 3),
              'encoding': 'h264_nvenc', 'sample': str(folder/'gpu.mp4'), 'preview': str(folder/'gpu.png')}
    write_json(folder/'report.json', report)
    print('GPU_PIPELINE_QA '+json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
