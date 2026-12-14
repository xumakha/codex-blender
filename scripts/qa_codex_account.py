"""Exercise account switching in real Chrome with isolated, simulated API responses.

Never launches Codex login, writes user projects, or replaces real credentials.
"""
import json
from pathlib import Path
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright
from codex_blender.studio import Draft


def main():
    draft = Draft(title='Codex account QA', prompt='Saved work', voice_mode='none').model_dump(mode='json')
    project = {'id':'a'*32, 'draft':draft, 'state':'error', 'jobs':[], 'scene_current':False,
               'error':'Codex đã chạm giới hạn usage. Checkpoint đã lưu.'}
    preferences = {'video':dict(draft), 'ui':{}}
    account = {'available':True, 'authenticated':True, 'method':'chatgpt', 'email':'old@example.test',
               'login':{'state':'idle', 'url':None, 'error':None}}
    calls, errors = [], []
    supports_account = True
    output = ROOT/'outputs/codex-account-qa'
    output.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',
                                     headless=True, args=['--disable-gpu'])
        page = browser.new_page(viewport={'width':1440,'height':1050})
        page.on('pageerror', lambda error:errors.append(str(error)))

        def respond(route):
            request = route.request
            path = urlparse(request.url).path
            calls.append((request.method,path))
            if path == '/api/codex/account':
                if request.method == 'POST':
                    assert request.headers['x-studio-request'] == '1'
                    account['login'] = {'state':'waiting',
                        'url':'https://auth.openai.com/oauth/authorize?client_id=qa&state=qa', 'error':None}
                elif request.method == 'DELETE':
                    account.update(authenticated=False, email=None,
                                   login={'state':'cancelled','url':None,'error':None})
                route.fulfill(status=202 if request.method=='POST' else 200, json=account)
            elif path == '/api/codex/usage':
                assert request.method=='POST' and request.headers['x-studio-request']=='1'
                route.fulfill(json={'five_hour':{'used_percent':34 if account['email']=='old@example.test' else 87,
                                                'resets_at':1797238050},
                                    'weekly':{'used_percent':5,'resets_at':1797824850}})
            elif path == '/api/preferences':
                if request.method == 'POST':
                    for section,value in request.post_data_json.items():
                        preferences[section].update(value)
                route.fulfill(json=preferences)
            elif path == '/api/credentials/elevenlabs':
                route.fulfill(json={'configured':False})
            elif path == '/api/bootstrap':
                route.fulfill(json={'assets':[], 'projects':[{'id':project['id'],'title':draft['title']}],
                    'settings':{'assets_directory':'QA'}, 'voices':[], 'blender_ready':True,'codex_available':True,
                    'capabilities':(['codex_account','codex_usage'] if supports_account else [])+['delete_project','shutdown_server']})
            elif path == '/api/library':
                route.fulfill(json={'assets':[],'settings':{'assets_directory':'QA'}})
            elif path == '/api/projects':
                assert request.method == 'GET'
                route.fulfill(json=[{'id':project['id'],'title':draft['title']}])
            elif path == '/api/projects/'+project['id']:
                assert request.method == 'GET', 'Account switching must not save or restart the project'
                route.fulfill(json=project)
            elif not path.startswith('/api/'):
                file = ROOT/'codex_blender/web'/(path.lstrip('/') or 'index.html')
                if file.is_file():
                    route.fulfill(body=file.read_bytes(), content_type={'.html':'text/html','.js':'text/javascript',
                        '.css':'text/css'}.get(file.suffix,'application/octet-stream'))
                else:
                    route.fulfill(status=404,body='')
            else:
                raise AssertionError('Unexpected API: '+path)

        page.route('**/*', respond)
        page.goto('http://127.0.0.1:8769/#settings', wait_until='networkidle')
        status = page.locator('#codex-account-status')
        assert 'old@example.test' in status.inner_text()
        assert page.locator('#codex-five-hour progress').get_attribute('value')=='34'
        assert page.locator('#codex-weekly progress').get_attribute('value')=='5'
        assert 'Đặt lại' in page.locator('#codex-weekly small').inner_text()
        switch = page.locator('#codex-switch-account')
        switch.click()
        link = page.locator('#codex-login-link')
        link.wait_for(state='visible')
        assert page.locator('#codex-usage').is_hidden()
        assert switch.is_disabled()
        assert link.get_attribute('href').startswith('https://auth.openai.com/oauth/authorize?')
        assert link.get_attribute('rel') == 'noopener noreferrer'
        # A page reload must reconnect to the pending server-side login.
        page.reload(wait_until='networkidle')
        link.wait_for(state='visible')
        assert sum(method=='POST' and path=='/api/codex/account' for method,path in calls) == 1
        page.locator('#codex-cancel-login').click()
        page.wait_for_function("document.querySelector('#codex-login-status').textContent.includes('Đã hủy')")
        assert link.is_hidden()
        assert not switch.is_disabled()
        switch.click()
        link.wait_for(state='visible')
        account.update(email='new@example.test', authenticated=True, login={'state':'completed','url':None,'error':None})
        page.wait_for_function("document.querySelector('#codex-account-status').textContent.includes('new@example.test')")
        page.wait_for_function("document.querySelector('#codex-five-hour progress').value===87")
        assert link.is_hidden()
        assert page.locator('#codex-cancel-login').is_hidden()
        assert not switch.is_disabled()
        page.locator('#codex-account-card').scroll_into_view_if_needed()
        page.screenshot(path=str(output/'desktop.png'), full_page=True)
        page.locator('#codex-account-card').screenshot(path=str(output/'usage.png'))
        # Failed and timed-out attempts remain recoverable.
        switch.click()
        link.wait_for(state='visible')
        account['login'] = {'state':'failed','url':None,'error':'Đăng nhập chưa thành công. Hãy thử lại.'}
        page.locator('#codex-refresh-account').click()
        page.wait_for_function("document.querySelector('#codex-login-status').classList.contains('login-error')")
        assert not switch.is_disabled()
        switch.click()
        link.wait_for(state='visible')
        account['login'] = {'state':'expired','url':None,'error':None}
        page.locator('#codex-refresh-account').click()
        page.wait_for_function("document.querySelector('#codex-login-status').textContent.includes('hết thời gian')")
        assert not switch.is_disabled()
        page.set_viewport_size({'width':390,'height':844})
        page.locator('#codex-account-card').scroll_into_view_if_needed()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        page.screenshot(path=str(output/'mobile.png'), full_page=True)
        supports_account = False
        before = sum(path=='/api/codex/account' for _,path in calls)
        page.reload(wait_until='networkidle')
        assert 'start-studio.cmd' in status.inner_text()
        assert switch.is_disabled()
        assert sum(path=='/api/codex/account' for _,path in calls) == before
        assert not errors, errors
        report = {'passed':True,'browser_login_link':True,'cancel':True,'reload_pending_login':True,
                  'account_updated':True,'failure_and_timeout_recovery':True,'mobile_layout':True,
                  'older_server_guidance':True,'user_projects_untouched':True,'page_errors':errors}
        (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report))
        browser.close()


if __name__ == '__main__':
    main()
