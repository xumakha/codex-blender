"""Inject an asset failure, repair through a mock planner, then export/render in real Blender."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

from codex_blender import asset_recovery, config, studio
from codex_blender.asset_generation import GeneratedAssembly, generate_missing
from codex_blender.asset_preparation import PreparedRequirement, model_inventory
from codex_blender.library import catalog
from codex_blender.models import BoneKeyframe, SceneSpec


def main():
    folder = config.OUTPUTS/f'asset-recovery-qa-{time.time_ns()}'
    assets = folder/'assets'
    assets.mkdir(parents=True)
    source = config.assets_dir()
    models = model_inventory(catalog(source), source)
    reference = next((m['path'] for m in models if 'core-cube' in m['path']), models[0]['path'])
    target = assets/reference
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(config.asset_path(reference, source), target)
    models = [{'path': reference, 'name': 'Existing library reference'}]
    design = GeneratedAssembly(reference_assets=[reference], description='Modular arm with curved handle',
        ground=False, objects=[
            {'name': 'assembly_root', 'kind': 'empty', 'location': [0, 0, 0]},
            {'name': 'body', 'kind': 'cube', 'parent': 'assembly_root',
             'location': [0, 0, .35], 'scale': [.25, .2, .35], 'color': '#E6BA62'},
            {'name': 'arm', 'kind': 'cube', 'parent': 'assembly_root',
             'location': [.45, 0, .8], 'scale': [.45, .09, .09], 'color': '#E48245'},
            {'name': 'handle', 'kind': 'curve', 'location': [0, 0, 0], 'parent': 'assembly_root', 'color': '#6D9C99',
             'curve': {'points': [[0, -.22, .45], [-.08, -.28, .65], [.08, -.28, .85]],
                       'mode': 'bezier', 'radius': .025}},
            {'name': 'foot', 'kind': 'mesh', 'location': [0, 0, 0], 'parent': 'assembly_root', 'color': '#735F50',
             'mesh': {'vertices': [[-.3, -.25, .02], [.3, -.25, .02], [.3, .25, .02], [-.3, .25, .02]],
                      'faces': [[0, 1, 2, 3]], 'solidify': .04}},
        ], rigs=[{'name': 'ArmRig', 'root': 'assembly_root', 'bones': [
            {'name': 'shoulder', 'head': [0, 0, .8], 'tail': [.9, 0, .8], 'objects': ['arm']}]}])
    fixed = design.model_copy(deep=True)
    fixed.objects[3].curve.mode = 'poly'
    planner = Mock(side_effect=[design, fixed])
    draft = studio.Draft(prompt='A modular arm with curved handle', voice_mode='none')
    requirement = PreparedRequirement(id='arm', label='Modular arm', source=draft.prompt,
        role='prop', reason='Exercise movable assembly and curve/mesh export', missing='Create missing assembly')
    real_export = asset_recovery._run_export
    exports = []

    def flaky_export(options, work, pid, **kwargs):
        exports.append(options)
        if len(exports) == 1:
            message = 'ValueError: injected curve export failure for recovery QA'
            (work/'blender.log').write_text(message, encoding='utf-8')
            raise asset_recovery.AssetExportError(message, message)
        return real_export(options, work, pid, **kwargs)

    with patch.object(studio, 'DATA', folder/'data'):
        pid = studio.create_project(draft)['id']
        studio.save_project(pid, state='planning')
        with patch('codex_blender.asset_generation.generation_context', return_value=(models, [])), \
             patch.object(asset_recovery, '_run_export', side_effect=flaky_export):
            generate_missing(pid, draft, assets, requirement, models, planner)
        assert requirement.missing == '' and planner.call_count == 2
        feedback = planner.call_args.args[4]['repair_feedback']
        assert 'injected curve export failure' in feedback['blender_log']
        assert requirement.rigs and next(o for o in requirement.objects if o.name == 'handle').kind == 'model'
        assert not any(asset_recovery.STAGING in a['path'] for a in catalog(assets))
        state = json.loads(next((studio.project_path(pid)/'asset-repairs').glob('*/state.json')).read_text(encoding='utf-8'))
        assert state['state'] == 'completed' and len(state['history']) == 1

        rigs = [rig.model_copy(deep=True) for rig in requirement.rigs]
        rigs[0].bones[0].keyframes = [BoneKeyframe(time=1, rotation=[0, 0, 70])]
        spec = SceneSpec(title='Recovered asset animation', duration=1, fps=2, width=256, height=256,
            samples=4, ground=False, objects=requirement.objects, rigs=rigs,
            camera={'location': [2.5, -4, 2.2], 'target': [.35, 0, .55]})
        render = folder/'render'
        render.mkdir()
        spec_path = render/'scene.json'
        spec_path.write_text(spec.model_dump_json(indent=2), encoding='utf-8')
        env = os.environ.copy()
        env['BLENDER_USER_RESOURCES'] = str(studio.project_path(pid)/'blender-user')
        env['PYTHONIOENCODING'] = 'utf-8'
        with (render/'render.log').open('w', encoding='utf-8') as log:
            subprocess.run(config.blender_command()+[str(config.ROOT/'codex_blender/render_scene.py'), '--',
                str(spec_path.resolve()), str(assets.resolve()), 'video'], cwd=config.ROOT, env=env,
                stdout=log, stderr=log, timeout=180, check=True)
        frames = sorted((render/'frames').glob('frame_*.png'))
        assert len(frames) == 2
        difference = ImageChops.difference(Image.open(frames[0]).convert('RGB'), Image.open(frames[1]).convert('RGB'))
        assert difference.getbbox(), 'Recovered rig did not move in the actual renderer'
        before = planner.call_count
        requirement.missing = 'Create missing assembly'
        requirement.objects = []
        with patch.object(asset_recovery, '_run_export') as worker:
            generate_missing(pid, draft, assets, requirement, models, planner)
            worker.assert_not_called()
        assert planner.call_count == before and requirement.missing == ''
    report = {'passed': True, 'planner_mocked': True, 'repair_attempts': 1,
              'real_blender_export': True, 'animated_rig_frames': len(frames),
              'completed_asset_reused': True, 'preview': str(assets/state['output']/'preview.png')}
    (folder/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'folder': str(folder), **report}, indent=2), flush=True)


if __name__ == '__main__':
    main()
