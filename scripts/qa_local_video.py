"""Exercise the local JSON -> project -> production worker -> MP4 path without AI."""
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from codex_blender import studio, jobs, config, local_video


def main():
    root = config.assets_dir()
    folder = config.OUTPUTS / ('local-video-qa-' + str(time.time_ns()))
    folder.mkdir(parents=True)
    source = local_video.demo(root)
    source['scene']['duration'] = 2
    source['scene']['objects'][0]['keyframes'][-1]['time'] = 2
    source['scene']['objects'] += [
        {'name':'red_block', 'kind':'cube', 'location':[-1, 0, .2], 'scale':[.2, .2, .2], 'color':'#EA643F'},
        {'name':'blue_block', 'kind':'cube', 'location':[1, 0, .2], 'scale':[.2, .2, .2], 'color':'#398DB9'},
    ]
    draft = studio.Draft(generation_workflow='local', voice_mode='none',
                         prompt=json.dumps(source, ensure_ascii=False),
                         width=256, height=456, fps=6, samples=2)
    with patch.object(studio, 'DATA', folder/'data'), \
         patch.dict(os.environ, {'CODEX_PATH':str(folder/'codex-must-not-run.exe')}), \
         patch('codex_blender.director.call_planner', side_effect=AssertionError('Codex called')):
        project = studio.create_project(draft)
        studio.plan_scene(project['id'], draft, root, auto_render=True)
        project = studio.read_project(project['id'])
        assert project['state'] == 'ready', project.get('error')
        job_id = project['current_job']
        deadline = time.monotonic()+180
        while True:
            job = jobs.status(job_id)
            if job['state'] in {'completed', 'failed'}:
                break
            if time.monotonic() > deadline:
                raise TimeoutError('Local video render timed out: '+job_id)
            time.sleep(1)
        assert job['state'] == 'completed', job
        assert job['frames_rendered'] == 12, job
        report = {'project':project['id'], 'job':job_id, 'codex_calls':0,
                  'frames':job['frames_rendered'], 'artifacts':job['artifacts']}
        (folder/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
