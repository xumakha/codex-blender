"""Create a Unity trial from a project's saved assets/storyboard, preserving its progress."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codex_blender import studio, config
from codex_blender.asset_preparation import AssetPreparation
from codex_blender.models import VideoPlan
from codex_blender.unity_planner import plan_prepared
from codex_blender.jobs import write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--trial')
    parser.add_argument('--mode', choices=['plan', 'preview', 'video'], default='preview')
    args = parser.parse_args()
    original = studio.project_path(args.project)
    source = json.loads((original / 'project.json').read_text(encoding='utf-8'))
    plan = VideoPlan.model_validate_json((original / 'screenplay.json').read_text(encoding='utf-8'))
    prepared = json.loads((original / 'asset-preparation.json').read_text(encoding='utf-8'))
    preparation = AssetPreparation.model_validate({key: prepared[key] for key in ('requirements', 'constraints')})
    if args.trial:
        trial = studio.read_project(args.trial)
        draft = studio.Draft.model_validate(trial['draft'])
    else:
        draft = studio.Draft.model_validate(source['draft']).model_copy(update={
            'renderer': 'unity', 'title': source['draft']['title'] + ' · UNITY', 'scene': None})
        trial = studio.create_project(draft)
        path = studio.project_path(trial['id'])
        for filename in ('screenplay.json', 'asset-preparation.json', 'asset-preflight.json'):
            if (original / filename).is_file():
                shutil.copy2(original / filename, path / filename)
        write_json(path / 'trial-source.json', {'project_id': args.project, 'renderer': 'unity'})
    print('UNITY_TRIAL_PROJECT=' + trial['id'], flush=True)
    studio.save_project(trial['id'], state='planning', pause_requested=False, error=None,
                        planning_owner=None)
    scene = plan_prepared(trial['id'], draft, config.assets_dir(), plan, preparation, prepared)
    if args.mode != 'plan':
        result = studio.render_project(trial['id'], args.mode)
        print(json.dumps({'trial_project': trial['id'], 'job': result.get('current_job'),
                          'state': result.get('state')}, ensure_ascii=True), flush=True)
    return trial['id']


if __name__ == '__main__':
    main()
