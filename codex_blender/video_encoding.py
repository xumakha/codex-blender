"""Use a verified hardware H.264 encoder while keeping the video/audio filter pipeline."""
from functools import lru_cache
import os
import subprocess
import sys


NVENC_OPTIONS = ['-c:v', 'h264_nvenc', '-preset', 'p4', '-rc', 'vbr', '-cq', '18', '-b:v', '0']
CPU_OPTIONS = ['-c:v', 'libx264']
HARDWARE_ERRORS = ('nvenc:', 'cuda error', 'cuda_error', 'cannot load nv', 'no nvenc capable devices',
                   'openencodesessionex failed', 'driver does not support', 'out of memory',
                   'device not available', 'device unavailable')


@lru_cache(maxsize=4)
def nvenc_support(executable):
    """Listing an encoder does not prove that this driver/GPU can initialize it."""
    command = [executable, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
               'color=c=black:s=64x64:r=1', '-frames:v', '1', '-an', *NVENC_OPTIONS, '-f', 'null', '-']
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return result.returncode == 0, str(result.stderr or '').strip()[-1500:]


def encode_video_command(command, *, cwd, timeout=1800):
    """Insert the encoder before the output; preserve all inputs, maps, filters and timing."""
    requested = os.environ.get('CODEX_BLENDER_VIDEO_ENCODER', 'AUTO').strip().upper()
    if requested not in {'AUTO', 'CPU', 'NVENC'}:
        raise ValueError('CODEX_BLENDER_VIDEO_ENCODER must be AUTO, CPU, or NVENC')
    capable, reason = (False, 'selected by CODEX_BLENDER_VIDEO_ENCODER') if requested == 'CPU' else nvenc_support(command[0])
    if not capable:
        if requested == 'NVENC':
            raise RuntimeError('NVENC GPU encoding unavailable: '+reason)
        print('Video encoding device: CPU / libx264 ('+reason+')', flush=True)
        subprocess.run([*command[:-1], *CPU_OPTIONS, command[-1]], cwd=cwd, check=True, timeout=timeout)
        return
    print('Video encoding device: GPU / NVIDIA NVENC (h264_nvenc)', flush=True)
    try:
        result = subprocess.run([*command[:-1], *NVENC_OPTIONS, command[-1]], cwd=cwd,
                                check=True, timeout=timeout, stderr=subprocess.PIPE, text=True,
                                encoding='utf-8', errors='replace')
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr or ''
        if detail:
            sys.stderr.write(detail)
        if requested != 'AUTO' or not any(token in detail.casefold() for token in HARDWARE_ERRORS):
            raise
        print('WARNING: NVENC GPU encoding failed; retrying with CPU / libx264', flush=True)
        subprocess.run([*command[:-1], *CPU_OPTIONS, command[-1]], cwd=cwd, check=True, timeout=timeout)
    else:
        if isinstance(result.stderr, str) and result.stderr:
            sys.stderr.write(result.stderr)
