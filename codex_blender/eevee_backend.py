"""Optional Blender Eevee backend for the same compiled scene packet Unity renders.

Unity stays the default renderer. This backend reads the canonical packet (unity-scene.json, produced by
unity_backend.compile_packet) so both renderers consume identical placements, keyframes, node tracks,
camera and lights. It measures wall time, peak RAM and VRAM for renderer benchmarks.
"""
import json
import subprocess
import threading
import time
from pathlib import Path

from . import config

SCRIPT = Path(__file__).with_name('eevee_render.py')


def _vram_mb():
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def encode(frames, fps, target):
    import imageio_ffmpeg
    command = [imageio_ffmpeg.get_ffmpeg_exe(), '-y', '-v', 'error', '-framerate', str(fps),
               '-i', str(Path(frames)/'frame_%04d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '18',
               str(target)]
    subprocess.run(command, check=True)
    return target


def render_packet(packet, output, assets_root=None, mode='video', samples=16, timeout=7200):
    """Render a compiled packet file with Eevee; returns the measured report."""
    import psutil
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    request = {'packet': str(Path(packet).resolve()), 'output': str(output.resolve()),
               'assets_root': str(Path(assets_root or config.assets_dir()).resolve()), 'mode': mode, 'samples': samples}
    request_path = output/'eevee-request.json'
    request_path.write_text(json.dumps(request), encoding='utf-8')
    peak = {'ram_mb': 0, 'vram_mb': 0}
    baseline = _vram_mb()
    log = (output/'eevee-render.log').open('w', encoding='utf-8')
    started = time.monotonic()
    process = subprocess.Popen(config.blender_command()+[str(SCRIPT), '--', str(request_path)],
                               stdout=log, stderr=subprocess.STDOUT)
    done = threading.Event()

    def watch():
        handle = psutil.Process(process.pid)
        while not done.is_set():
            try:
                rss = sum(p.memory_info().rss for p in [handle, *handle.children(recursive=True)])
                peak['ram_mb'] = max(peak['ram_mb'], round(rss/2**20))
            except psutil.Error:
                pass
            used = _vram_mb()
            if used is not None:
                peak['vram_mb'] = max(peak['vram_mb'], used)
            done.wait(1)

    threading.Thread(target=watch, daemon=True).start()
    try:
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        raise
    finally:
        done.set()
        log.close()
    elapsed = time.monotonic()-started
    if code != 0:
        tail = (output/'eevee-render.log').read_text(encoding='utf-8', errors='replace')[-2000:]
        raise RuntimeError('Eevee render failed:\n' + tail)
    report = json.loads((output/'eevee-report.json').read_text(encoding='utf-8'))
    report.update(wall_seconds=round(elapsed, 2), peak_ram_mb=peak['ram_mb'], peak_vram_mb=peak['vram_mb'],
                  baseline_vram_mb=baseline)
    if mode == 'video':
        fps = json.loads(Path(packet).read_text(encoding='utf-8'))['fps']
        encode(output/'frames', fps, output/'video.mp4')
        report['video'] = str(output/'video.mp4')
    (output/'eevee-report.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    return report


def render_scene(scene, output, assets_root=None, mode='video', samples=16):
    """Compile a planned SceneSpec exactly as the Unity backend does, then render it with Eevee."""
    from .unity_backend import compile_packet
    root = Path(assets_root or config.assets_dir())
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    packet = output/'eevee-packet.json'
    packet.write_text(json.dumps(compile_packet(scene, root), ensure_ascii=False), encoding='utf-8')
    return render_packet(packet, output, root, mode, samples)
