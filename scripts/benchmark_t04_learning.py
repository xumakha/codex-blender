"""Offline replay of saved project data; no model requests, renders or library edits.

Run from the repository root with --project <project-id>. Byte counts are UTF-8
compact JSON, not token estimates. Historical CLI usage is reported separately.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codex_blender import studio
from codex_blender.asset_preparation import AssetPreparation
from codex_blender.audio import voice_options
from codex_blender.config import assets_dir, ROOT
from codex_blender.jobs import write_json
from codex_blender.library import catalog
from codex_blender.planning import prompt_contract
from codex_blender.screenplay_planning import ScreenplaySession
from codex_blender.unity_motion_channels import compact_layout, expand_layout
from codex_blender.unity_planner import UnityLayouts


SOURCES = (
    'Production/rules/VIDEO_STANDARD.md',
    'Assets/TuLanh/Scripts/SetMotion.cs',
    'Assets/TuLanh/Scripts/GirlActions.cs',
    'Assets/TuLanh/Scripts/ShadowFit.cs',
    'Assets/BanTau/Scripts/BanTauSetMotion.cs',
    'Production/ban-tau-vu-tru/tools/make_audio.py',
)


def encoded(value):
    if hasattr(value, 'model_dump'):
        value = value.model_dump(mode='json')
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def comparison(before, after):
    old, new = len(encoded(before)), len(encoded(after))
    return {'before_bytes': old, 'after_bytes': new, 'saved_bytes': old-new,
            'reduction_percent': round(100*(old-new)/old, 2) if old else 0}


def benchmark(pid, reference):
    path = studio.project_path(pid)
    project = json.loads((path/'project.json').read_text(encoding='utf-8'))
    draft = studio.Draft.model_validate(project['draft'])
    raw = json.loads((path/'asset-preparation.json').read_text(encoding='utf-8'))
    preparation = AssetPreparation(requirements=raw['requirements'], constraints=raw.get('constraints', []))
    root = assets_dir()
    common = {'output_defaults': {'width': draft.width, 'height': draft.height, 'fps': draft.fps},
              'voices': [row for row in voice_options() if not row.get('disabled')],
              'prepared_constraints': preparation.constraints,
              'narration_override': draft.narration if draft.voice_mode == 'tts' else '',
              'support_assets': [{key: row[key] for key in ('path', 'kind', 'name')}
                                for row in catalog(root) if row['kind'] in ('font', 'audio')]}
    captured = {}

    class Captured(Exception):
        pass

    def capture(_pid, _draft, _root, _schema, task, *_args, **_kwargs):
        captured.update(task)
        raise Captured()

    # Isolate every project write. Reading this benchmark never changes the
    # actual video's checkpoint, reviewed layouts, assets, or frame folders.
    with tempfile.TemporaryDirectory(prefix='t04-replay-') as temporary, \
            patch.object(studio, 'DATA', Path(temporary)):
        temporary_pid = studio.create_project(draft)['id']
        session = ScreenplaySession(temporary_pid, draft, root, common, prompt_contract(draft.prompt),
                                   capture, lambda value: None, preparation)
        try:
            session.outline()
        except Captured:
            pass
    if not captured:
        raise ValueError('No outline task captured.')
    previous = {**deepcopy(captured), 'voices': common['voices'], 'support_assets': common['support_assets']}
    original = UnityLayouts.model_validate_json((path/'unity-layout.json').read_text(encoding='utf-8'))
    start = time.perf_counter()
    compact = compact_layout(original)
    restored = expand_layout(compact)
    replay_ms = (time.perf_counter()-start)*1000
    if restored != original:
        raise ValueError('Motion replay changed the saved layout.')
    sources = []
    for relative in SOURCES:
        source = reference/relative
        sources.append({'path': str(source), 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
    usage_file = path/'planner-usage.json'
    usage = json.loads(usage_file.read_text(encoding='utf-8')).get('summary') if usage_file.exists() else None
    return {
        'version': 1, 'project_id': pid, 'reference_project': str(reference),
        'method': 'Offline UTF-8 compact JSON replay. No new AI calls or Unity renders.',
        'outline_input': {**comparison(previous, captured),
                          'support_assets_before': len(previous['support_assets']),
                          'support_assets_after': len(captured['support_assets']),
                          'complete_prompt_preserved': previous['prompt'] == captured['prompt'],
                          'speech_preserved': previous['speech_catalog'] == captured['speech_catalog']},
        'unity_motion_output': {**comparison(original, compact),
                                'shots': len(original.shots), 'exact_linear_roundtrip': restored == original,
                                'layout_sha256': hashlib.sha256(encoded(restored)).hexdigest(),
                                'local_conversion_ms': round(replay_ms, 3)},
        'historical_usage': usage,
        'limitations': ['Byte savings are not measured token or API latency savings.',
                        'Historical usage includes retries and is not a clean A/B baseline.',
                        'Smooth easing is unit-tested; this replay uses lossless linear channels.',
                        'No new continuous-animation visual approval is inferred from this replay.'],
        'reference_sources': sources,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--reference-project', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT/'studio-data/t04-learning-benchmark.json')
    args = parser.parse_args()
    report = benchmark(args.project, args.reference_project)
    write_json(args.output, report)
    print(json.dumps({key: value for key, value in report.items()
                      if key in ('outline_input', 'unity_motion_output')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
