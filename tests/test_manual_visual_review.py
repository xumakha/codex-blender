import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from codex_blender.manual_visual_review import decide, list_reviews, record_path


class ManualVisualReviewTests(unittest.TestCase):
    def test_current_list_hides_decisions_whose_sheet_was_replaced_but_keeps_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            project=Path(temporary);reviews=project/'visual-review';reviews.mkdir()
            image=project/'sheet.jpg';image.write_bytes(b'new sheet')
            for name,raw in [('old',b'old sheet'),('current',b'new sheet')]:
                (reviews/(name+'.json')).write_text(json.dumps({'status':'failed',
                    'images':[{'path':str(image),'sha256':hashlib.sha256(raw).hexdigest()}]}))
            self.assertEqual(len(list_reviews(project)),2)
            current=list_reviews(project,current=True)
            self.assertEqual([row['record'] for row in current],['visual-review/current.json'])
    def test_new_decision_retains_ai_notes_and_supersedes_cached_whole_video_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            project=Path(temporary)
            folder=project/'unity-quality'/'key'
            reviews=folder/'shot-01'/'visual-review';reviews.mkdir(parents=True)
            image=folder/'frame.png';image.write_bytes(b'actual fixture frame')
            record=reviews/'decision.json'
            record.write_text(json.dumps({'status':'failed','reviewer':'vision-model',
                'review':{'issues':['Original AI issue'],'warnings':[]},
                'images':[{'path':str(image),'sha256':hashlib.sha256(image.read_bytes()).hexdigest()}]}))
            approval=folder/'approved.json';approval.write_text('{"revision":7,"visual_key":"key"}')
            relative=record.relative_to(project).as_posix()
            decide(project,project,relative,True,'I reviewed these frames')
            saved=json.loads(record.read_text())
            self.assertEqual(saved['reviewer'],'human')
            self.assertEqual(saved['original_decision']['review']['issues'],['Original AI issue'])
            self.assertEqual(json.loads(approval.read_text())['superseded_by'],relative)
            self.assertEqual(json.loads(approval.read_text())['visual_key'],'key')
    def test_current_results_exclude_historical_decisions_and_follow_the_active_preview(self):
        from unittest.mock import patch
        from starlette.testclient import TestClient
        from codex_blender import studio
        from codex_blender.webapp import app
        with tempfile.TemporaryDirectory() as temporary, patch.object(studio, 'DATA', Path(temporary)):
            project = studio.create_project(studio.Draft(prompt='Automatic review'))
            folder = studio.project_path(project['id'])
            for name in ('old', 'current'):
                review = folder/'unity-quality'/name/'shot-01/visual-review'
                review.mkdir(parents=True)
                (review/'decision.json').write_text(json.dumps({
                    'status': 'approved' if name == 'current' else 'failed', 'reviewer': 'vision-model',
                    'task': {'shot_index': 0, 'brief': {'title': name}}, 'images': [],
                }))
                (review.parents[1]/'preview-job.json').write_text(json.dumps({'id': name}))
            studio.save_project(project['id'], unity_quality={
                'report': str(folder/'unity-quality/current/review.json')})
            base = f"/api/projects/{project['id']}/visual-reviews"
            with TestClient(app) as client:
                self.assertEqual(len(client.get(base).json()), 2)
                rows = client.get(base+'?current=1').json()
                self.assertEqual([(row['label'], row['status']) for row in rows], [('current', 'approved')])
                studio.save_project(project['id'], quality_job='old')
                rows = client.get(base+'?current=1').json()
                self.assertEqual([(row['label'], row['status']) for row in rows], [('old', 'failed')])

    def test_local_api_serves_only_matching_project_evidence_and_requires_explicit_decision(self):
        from unittest.mock import patch
        from starlette.testclient import TestClient
        from codex_blender import studio
        from codex_blender.webapp import app
        with tempfile.TemporaryDirectory() as temporary:
            data=Path(temporary)
            with patch.object(studio,'DATA',data),patch('codex_blender.webapp.assets_dir',return_value=data):
                project=studio.create_project(studio.Draft(prompt='Review fixture'))
                folder=studio.project_path(project['id']);reviews=folder/'visual-review';reviews.mkdir()
                image=folder/'frame.png';image.write_bytes(b'fixture png bytes')
                record=reviews/'decision.json';record.write_text(json.dumps({'status':'pending',
                    'images':[{'path':str(image),'sha256':hashlib.sha256(image.read_bytes()).hexdigest()}]}))
                base=f"/api/projects/{project['id']}/visual-reviews"
                with TestClient(app) as client:
                    self.assertEqual(client.get(base).json()[0]['status'],'pending')
                    self.assertEqual(client.get(base+'/image',params={'record':'visual-review/decision.json','index':0}).content,image.read_bytes())
                    self.assertEqual(client.get(base+'/image',params={'record':'../secret.json'}).status_code,400)
                    body={'record':'visual-review/decision.json','approve':True}
                    self.assertEqual(client.post(base,json=body).status_code,403)
                    self.assertEqual(client.post(base,json=body,headers={'X-Studio-Request':'1'}).json()['reviewer'],'human')

    def test_human_approval_is_distinct_and_stale_or_escaped_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            project=Path(temporary)/'project';folder=project/'shot'/'visual-review';folder.mkdir(parents=True)
            image=project/'frame.png';image.write_bytes(b'render fixture')
            record=folder/'decision.json'
            record.write_text(json.dumps({'status':'pending','images':[{'path':str(image),
                'sha256':hashlib.sha256(image.read_bytes()).hexdigest()}]}))
            relative=record.relative_to(project).as_posix()
            self.assertEqual(decide(project,project,relative,True,'Checked contact')['reviewer'],'human')
            self.assertEqual(list_reviews(project)[0]['status'],'approved')
            with self.assertRaises(ValueError):record_path(project,'../private.json')
            image.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'thay đổi'):
                decide(project,project,relative,True,'')
