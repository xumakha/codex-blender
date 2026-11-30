"""Exercise asset/scene model routing; --live makes two bounded authenticated Codex requests."""
import argparse
import json
import os
import subprocess
import time
from unittest.mock import patch

from codex_blender import config, director, studio
from codex_blender.models import SceneSpec, ShotDesign


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    folder = config.OUTPUTS/f'planner-routing-qa-{time.time_ns()}'
    root = folder/'assets'
    root.mkdir(parents=True)
    box = ShotDesign(ground=False, objects=[{'name': 'box', 'kind': 'cube', 'location': [0, 0, .5],
                                            'scale': [.5, .5, .5], 'color': '#E48245'}])
    arm = ShotDesign(ground=False, objects=[
        {'name': 'root', 'kind': 'empty', 'location': [0, 0, 0]},
        {'name': 'arm', 'kind': 'cube', 'location': [.5, 0, 1], 'scale': [.5, .1, .1], 'parent': 'root'}],
        rigs=[{'name': 'ArmRig', 'root': 'root', 'bones': [
            {'name': 'shoulder', 'head': [0, 0, 1], 'tail': [1, 0, 1], 'objects': ['arm']}]}])
    cases = [
        ('generate-box', {'prompt': 'Make one readable orange block.',
            'requirement': {'label': 'Box', 'missing': 'One plain box', 'source': 'An orange block'}}, box),
        ('shot-01', {'prompt': 'Stage the existing arm assembly. Keep its root and skeleton unchanged.',
            'shot': {'title': 'Arm', 'actions': ['Show the existing arm']},
            'rigs': [rig.model_dump(mode='json') for rig in arm.rigs],
            'existing_objects': [obj.model_dump(mode='json') for obj in arm.objects]}, arm),
    ]
    current = {}

    def fake_run(command, **kwargs):
        output = current['design'].model_dump_json()
        from pathlib import Path
        Path(command[command.index('-o')+1]).write_text(output, encoding='utf-8')
        kwargs['stdout'].write(json.dumps({'type': 'turn.completed', 'usage': {
            'input_tokens': 1000, 'cached_input_tokens': 0, 'output_tokens': 500}})+'\n')
        return subprocess.CompletedProcess(command, 0)

    with patch.object(studio, 'DATA', folder/'data'), patch.dict(os.environ, {'CODEX_PLANNER_TIMEOUT_SECONDS': '90'}):
        draft = studio.Draft(prompt='Routing QA fixtures', voice_mode='none', max_repair_attempts=0)
        pid = studio.create_project(draft)['id']
        studio.save_project(pid, state='planning')
        results = []
        for stage, task, expected in cases:
            current['design'] = expected
            def valid(value):
                SceneSpec(duration=1, ground=False, objects=value.objects, rigs=value.rigs)
                assert {obj.name for obj in value.objects} == {obj.name for obj in expected.objects}
                if expected.rigs:
                    assert value.rigs and value.rigs[0].name == expected.rigs[0].name
            instructions = ('Return the requested minimal ShotDesign JSON. ground=false; no decorative parts or extra objects. '
                            'For the box use name=box, kind=cube, location=[0,0,0.5], scale=[0.5,0.5,0.5], '
                            'color=#E48245. For the arm copy existing_objects and rigs exactly. No animation keys.')
            print('PLANNING', stage, 'live' if args.live else 'mock', flush=True)
            if args.live:
                design = director.call_planner(pid, draft, root, ShotDesign, task, instructions, stage, valid, attempts=1)
            else:
                with patch.object(director.subprocess, 'run', side_effect=fake_run):
                    design = director.call_planner(pid, draft, root, ShotDesign, task, instructions, stage, valid, attempts=1)
            valid(design)
            results.append(studio.read_project(pid)['planner_current'])
        ledger = json.loads((studio.project_path(pid)/'planner-usage.json').read_text(encoding='utf-8'))
        report = {'passed': True, 'live_codex': args.live, 'routing': results, 'usage': ledger['summary']}
        (folder/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'folder': str(folder), **report}, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
