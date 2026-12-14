"""Render a finished Unity job's exact packet (unity-scene.json) with the optional Eevee backend.

Usage: python scripts/render_eevee.py <unity job dir or id> [--mode preview|video] [--samples 16] [--output DIR]
Writes to outputs/eevee-<job id>/ by default; the Unity job and its frames are left untouched.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codex_blender import config  # noqa: E402
from codex_blender.eevee_backend import render_packet  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('job')
    parser.add_argument('--mode', choices=('preview', 'video'), default='video')
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--output')
    args = parser.parse_args()
    job = Path(args.job) if Path(args.job).is_dir() else config.OUTPUTS/args.job
    packet = job/'unity-scene.json'
    if not packet.is_file():
        raise SystemExit(f'No compiled Unity packet at {packet}')
    output = Path(args.output) if args.output else config.OUTPUTS/f'eevee-{job.name}'
    status = job/'status.json'
    root = json.loads(status.read_text(encoding='utf-8')).get('assets_directory') if status.is_file() else None
    report = render_packet(packet, output, root or config.assets_dir(), args.mode, args.samples)
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
