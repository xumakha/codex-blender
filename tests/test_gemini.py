import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
import urllib.error

from PIL import Image
from starlette.testclient import TestClient
from codex_blender import config,gemini,gemini_textures
from codex_blender.process_control import ProcessPaused,ProjectDeleted
from codex_blender.webapp import app
from tests.test_asset_recovery import glb


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config,'DATA',self.root/'data'))
        self.enterContext(patch.dict('os.environ',{'GEMINI_API_KEY':''}))

    def test_credential_is_separate_and_never_returned_to_browser(self):
        config.DATA.mkdir()
        other=config.DATA/'credentials.json';other.write_text('{"elevenlabs_api_key":"keep"}')
        value=gemini.configure({'api_key':'fake-gemini-secret','enabled':True,'resolution':'8K'})
        self.assertTrue(value['configured'])
        self.assertNotIn('secret',json.dumps(value))
        self.assertEqual(json.loads(other.read_text())['elevenlabs_api_key'],'keep')
        self.assertEqual(gemini.key(),'fake-gemini-secret')
        self.assertFalse(gemini.delete_key()['configured'])
        self.assertTrue(other.exists())

    def test_disabled_project_and_master_switch_skip_provider_and_blender(self):
        catalog={'model':{'asset':'original.glb'}}
        with patch.object(gemini,'settings') as settings,patch.object(gemini,'key') as key,patch.object(gemini_textures,'_worker') as worker:
            self.assertIs(gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=False),catalog)
            settings.assert_not_called();key.assert_not_called();worker.assert_not_called()
        with patch.object(gemini,'settings',return_value={'enabled':False}),patch.object(gemini,'key') as key:
            self.assertIs(gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=True),catalog)
            key.assert_not_called()
        self.assertFalse((self.root/'work').exists())

    def test_missing_or_corrupt_credentials_keep_the_old_pipeline_usable(self):
        gemini.configure({'enabled':True})
        catalog={'model':{'asset':'original.glb'}}
        self.assertIs(gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=True),catalog)
        (config.DATA/'gemini-settings.json').write_text('broken')
        self.assertIs(gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=True),catalog)

    def test_api_errors_do_not_expose_key_or_provider_body(self):
        gemini.configure({'api_key':'fake-gemini-secret'})
        error=urllib.error.HTTPError('https://example',403,'secret key fake-gemini-secret',{},io.BytesIO(b'fake-gemini-secret'))
        with patch.object(gemini.urllib.request,'urlopen',side_effect=error) as request:
            with self.assertRaises(gemini.GeminiUnavailable) as failure:gemini.check()
        self.assertNotIn('secret',str(failure.exception))
        req=request.call_args.args[0]
        self.assertNotIn('fake-gemini-secret',req.full_url)
        self.assertEqual(req.get_header('X-goog-api-key'),'fake-gemini-secret')

    def test_texture_uses_official_image_model_and_reports_actual_resolution(self):
        gemini.configure({'enabled':True})
        stream=io.BytesIO();Image.new('RGB',(512,512),'tan').save(stream,format='PNG')
        image=self.root/'guide.png';image.write_bytes(stream.getvalue())
        payload={'steps':[{'type':'model_output','content':[{'type':'image','data':base64.b64encode(stream.getvalue()).decode()}]}]}
        for mode in ('photogrammetry','splats'):
            with patch.object(gemini,'request',return_value=payload) as request:
                report=gemini.texture(image,image,'Wooden model',self.root/'texture.png',{'texture_mode':mode,'resolution':'8K'})
            body=request.call_args.args[1]
            self.assertEqual(body['model'],'gemini-nano-banana-3')
            self.assertEqual(body['response_format']['image_size'],'8K')
            self.assertIn(mode,body['input'][-1]['text'])
            self.assertEqual(report['width'],512)  # Do not falsely claim native 8K or resize it.
            self.assertTrue(report['eight_k_uses_model_upsampling'])

    def test_optional_worker_failure_returns_original_assets_and_pause_propagates(self):
        gemini.configure({'enabled':True,'api_key':'fake-gemini-secret'})
        path=self.root/'original.glb';glb(path)
        path.with_name('assembly.json').write_text('{"objects":[],"rigs":[]}',encoding='utf-8')
        catalog={'object':{'name':'Object','asset':'original.glb'}}
        with patch('codex_blender.unity_assets._run_bakes',side_effect=RuntimeError('Unavailable tool')) as worker:
            self.assertIs(gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=True),catalog)
            worker.assert_called_once()
        for error in (ProcessPaused(),ProjectDeleted('deleted')):
            with self.subTest(error=type(error).__name__),self.assertRaises(type(error)):
                gemini_textures.enhance(catalog,self.root,self.root/'work',enabled=True,checkpoint=Mock(side_effect=error))

    def test_settings_api_uses_same_origin_guards_and_never_returns_key(self):
        client=TestClient(app,headers={'X-Studio-Request':'1'});self.addCleanup(client.close)
        self.assertEqual(client.post('/api/gemini',json={'api_key':'fake-secret'},headers={'Origin':'https://evil.test'}).status_code,403)
        response=client.post('/api/gemini',json={'api_key':'fake-secret','enabled':False})
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn('fake-secret',response.text)
        self.assertFalse(response.json()['enabled'])


if __name__=='__main__':unittest.main()
