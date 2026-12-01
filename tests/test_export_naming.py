import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from codex_blender import config, jobs, studio
from codex_blender.export_naming import job_project_name, publish_video_alias, video_filename
from codex_blender.webapp import app


class ExportNamingTests(unittest.TestCase):
    def test_vietnamese_names_are_portable_ascii_slugs(self):
        cases = {'CẦU TREO': 'cau-treo.mp4', 'KHINH KHÍ CẦU': 'khinh-khi-cau.mp4',
                 'ĐỘNG CƠ ĐIỆN': 'dong-co-dien.mp4', '  Nhà / Tháp: tầng 10! ': 'nha-thap-tang-10.mp4',
                 '../CẦU TREO\r\n': 'cau-treo.mp4', '': 'video.mp4', 'CON': 'con-video.mp4'}
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(video_filename(name), expected)
                self.assertEqual(Path(video_filename(name)).name, video_filename(name))

    def test_alias_preserves_canonical_and_refreshes_after_new_encode(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / 'video.mp4'
            source.write_bytes(b'original encoded video')
            alias = publish_video_alias(folder, 'CẦU TREO')
            self.assertEqual(alias.name, 'cau-treo.mp4')
            self.assertEqual(source.read_bytes(), alias.read_bytes())
            # Successful encoders may atomically replace their final artifact.
            replacement = folder / 'encoded.tmp'
            replacement.write_bytes(b'updated encoded video')
            replacement.replace(source)
            publish_video_alias(folder, 'CẦU TREO')
            self.assertEqual(alias.read_bytes(), b'updated encoded video')
            self.assertTrue(source.is_file())
            self.assertEqual(list(folder.glob('.video-name-*')), [])

    def test_copy_fallback_is_complete_and_empty_video_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / 'video.mp4'
            source.write_bytes(b'video data')
            with patch('codex_blender.export_naming.os.link', side_effect=OSError('hard links unavailable')):
                alias = publish_video_alias(folder, 'ĐỘNG CƠ')
            self.assertEqual(alias.read_bytes(), source.read_bytes())
            source.write_bytes(b'')
            with self.assertRaisesRegex(ValueError, 'chưa sẵn sàng'):
                publish_video_alias(folder, 'ĐỘNG CƠ')

    def test_current_project_name_wins_over_stale_job_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            projects = Path(directory)
            folder = projects / ('a' * 32)
            folder.mkdir()
            data = {'id': folder.name, 'draft': {'title': 'CẦU TREO'}, 'jobs': ['f' * 32],
                    'current_job': 'f' * 32, 'updated': '2026-12-01'}
            (folder / 'project.json').write_text(json.dumps(data), encoding='utf-8')
            metadata = {'project_name': 'Tên cũ', 'title': 'Chúc mừng bạn đã phát minh ra cầu treo'}
            self.assertEqual(job_project_name('f' * 32, metadata, projects), 'CẦU TREO')
            (folder / '.deleted').touch()
            self.assertEqual(job_project_name('f' * 32, metadata, projects), 'Tên cũ')
            self.assertEqual(job_project_name('f' * 32, {'title': 'Chúc mừng, bạn đã phát minh ra cầu treo!'}, projects), 'CẦU TREO')

    def test_download_uses_live_project_name_without_renaming_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            job_id = 'f' * 32
            folder = root / 'outputs' / job_id
            folder.mkdir(parents=True)
            (folder / 'video.mp4').write_bytes(b'unchanged MP4')
            metadata = {'id': job_id, 'state': 'encoding', 'mode': 'video',
                        'frames_total': 3173, 'title': 'A long video title', 'project_name': 'Old name'}
            (folder / 'status.json').write_text(json.dumps(metadata), encoding='utf-8')
            project_folder = root / 'data' / 'projects' / ('a' * 32)
            project_folder.mkdir(parents=True)
            project = {'id': project_folder.name, 'draft': {'title': 'CẦU TREO'},
                       'current_job': job_id, 'jobs': [job_id]}
            project_path = project_folder / 'project.json'
            project_path.write_text(json.dumps(project), encoding='utf-8')
            # The app lifespan reads studio.DATA directly; isolate it before starting TestClient.
            with patch.object(jobs, 'OUTPUTS', root / 'outputs'), \
                 patch.object(config, 'DATA', root / 'data'), \
                 patch.object(studio, 'DATA', root / 'data'), TestClient(app) as client:
                self.assertEqual(jobs.status(job_id)['video_filename'], 'cau-treo.mp4')
                url = f'/api/jobs/{job_id}/video.mp4'
                response = client.get(url + '?download=1')
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers['content-disposition'], 'attachment; filename="cau-treo.mp4"')
                self.assertEqual(response.content, b'unchanged MP4')
                self.assertEqual(client.get(f'/api/jobs/{job_id}/cau-treo.mp4?download=1').content, response.content)
                self.assertNotIn('content-disposition', client.get(url).headers)
                self.assertEqual(client.get(f'/api/jobs/{job_id}/arbitrary.mp4?download=1').status_code, 400)
                project['draft']['title'] = 'ĐỘNG CƠ'
                project_path.write_text(json.dumps(project), encoding='utf-8')
                renamed = client.get(url + '?download=1')
                self.assertEqual(renamed.headers['content-disposition'], 'attachment; filename="dong-co.mp4"')
                self.assertEqual(renamed.content, response.content)
            self.assertEqual((folder / 'video.mp4').read_bytes(), b'unchanged MP4')
