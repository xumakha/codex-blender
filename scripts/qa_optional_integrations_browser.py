"""Chrome UI checks with isolated APIs; never sends credentials to a real provider."""
import json
from pathlib import Path
import sys
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from playwright.sync_api import sync_playwright
from codex_blender.studio import Draft


def main():
    draft=Draft(title='Optional integrations QA',voice_mode='none').model_dump(mode='json')
    project={'id':'a'*32,'draft':draft,'state':'idle','jobs':[],'scene_current':False}
    preferences={'video':dict(draft),'ui':{}}
    settings={'enabled':True,'configured':True,'saved':True,'model':'gemini-nano-banana-3','resolution':'2K','texture_mode':'photogrammetry'}
    clips=[];calls=[];errors=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        page=browser.new_page(viewport={'width':1440,'height':1000});page.on('pageerror',lambda e:errors.append(str(e)))
        def route(r):
            request=r.request;path=urlparse(request.url).path;calls.append((request.method,path))
            if path=='/api/gemini':
                if request.method=='POST':
                    body=request.post_data_json
                    if body.get('api_key'):
                        assert body.pop('api_key')=='test-secret-key';settings.update(configured=True,saved=True)
                    settings.update(body)
                elif request.method=='DELETE':settings.update(configured=False,saved=False)
                r.fulfill(json=settings)
            elif path=='/api/gemini/check':r.fulfill(json={'reachable':False,'message':'Gemini đã hết hạn mức hoặc đang giới hạn yêu cầu.'})
            elif path=='/api/animations/mixamo':
                if request.method=='POST':
                    clips.append({'id':'b'*24,'name':'QA Walk','clip_name':'Walk','length':2,'human_motion':True})
                    r.fulfill(status=202,json={'message':'Unity đang nhập FBX và kiểm tra Humanoid Avatar.'})
                else:r.fulfill(json={'clips':clips,'ready':True,'message':'' if clips else 'Nhập FBX tải từ Mixamo để thêm chuyển động.'})
            elif path=='/api/codex/account':r.fulfill(json={'available':True,'authenticated':True,'login':{'state':'idle'}})
            elif path=='/api/credentials/elevenlabs':r.fulfill(json={'configured':False})
            elif path=='/api/preferences':
                if request.method=='POST':
                    for key,value in request.post_data_json.items():preferences[key].update(value)
                r.fulfill(json=preferences)
            elif path=='/api/bootstrap':r.fulfill(json={'assets':[],'projects':[{'id':project['id'],'title':draft['title']}],
                'settings':{'assets_directory':'QA'},'voices':[],'blender_ready':True,'codex_available':True,
                'capabilities':['optional_integrations','codex_account','delete_project','shutdown_server']})
            elif path=='/api/library':r.fulfill(json={'assets':[],'settings':{'assets_directory':'QA'}})
            elif path=='/api/projects':r.fulfill(json=[{'id':project['id'],'title':draft['title']}])
            elif path=='/api/projects/'+project['id']:r.fulfill(json=project)
            elif not path.startswith('/api/'):
                file=ROOT/'codex_blender/web'/(path.lstrip('/') or 'index.html')
                if file.is_file():r.fulfill(body=file.read_bytes(),content_type={'.html':'text/html','.js':'text/javascript','.css':'text/css'}.get(file.suffix,'application/octet-stream'))
                else:r.fulfill(status=404,body='')
            else:raise AssertionError('Unexpected API '+path)
        page.route('**/*',route)
        page.goto('http://127.0.0.1:8769/#settings',wait_until='networkidle')
        page.locator('#gemini-service-enabled').uncheck()
        page.wait_for_function("!document.querySelector('#gemini-service-enabled').checked")
        page.wait_for_timeout(200);assert not settings['enabled']
        page.locator('#gemini-texture-mode').select_option('splats');page.locator('#gemini-resolution').select_option('8K')
        page.locator('#gemini-api-key').fill('test-secret-key');page.locator('#gemini-save').click()
        page.wait_for_function("document.querySelector('#gemini-api-key').value===''")
        assert settings['texture_mode']=='splats' and settings['resolution']=='8K'
        page.locator('#gemini-check').click()
        page.wait_for_function("document.querySelector('#gemini-status').textContent.includes('hạn mức')")
        page.locator('#mixamo-file').set_input_files({'name':'Walking.fbx','mimeType':'application/octet-stream','buffer':b'Kaydara FBX Binary fixture'})
        page.locator('#mixamo-refresh').click()
        page.wait_for_function("document.querySelector('#mixamo-clips').textContent.includes('QA Walk')")
        page.locator('#gemini-delete-key').click()
        page.wait_for_function("document.querySelector('#gemini-status').textContent.includes('Chưa có key')")
        page.reload(wait_until='networkidle');assert not page.locator('#gemini-service-enabled').is_checked()
        assert 'test-secret-key' not in page.content()
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        output=ROOT/'outputs/optional-integrations-browser-qa';output.mkdir(exist_ok=True)
        page.locator('#gemini-settings-card').scroll_into_view_if_needed();page.screenshot(path=str(output/'mobile.png'),full_page=True)
        assert not errors,errors
        assert not any(path.endswith('/plan') or path.endswith('/render') for _,path in calls)
        report={'passed':True,'master_off_persisted':True,'secret_cleared':True,'resolution_and_mode':True,
            'quota_message':True,'fbx_upload_and_catalog':True,'mobile':True,'page_errors':errors}
        (output/'report.json').write_text(json.dumps(report,indent=2));print(json.dumps(report));browser.close()


if __name__=='__main__':main()
