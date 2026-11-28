"""Headless local UI check with isolated project/preferences data; no paid AI or speech calls."""
import socket
import tempfile
import threading
import time
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from unittest.mock import patch
import uvicorn
from playwright.sync_api import sync_playwright
from codex_blender import config,studio,library
from codex_blender.webapp import app


def main():
    output=config.ROOT/'outputs/voice-restoration';output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=config.ROOT/'outputs') as temporary:
        data=Path(temporary)/'data'
        with patch.object(config,'DATA',data),patch.object(studio,'DATA',data),patch.object(library,'DATA',data):
            project=studio.create_project()
            # Bind an OS-selected port instead of touching a running user server.
            listener=socket.socket();listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning'))
            thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
            deadline=time.monotonic()+15
            while not server.started and time.monotonic()<deadline:time.sleep(.05)
            errors=[]
            try:
                with sync_playwright() as playwright:
                    browser=playwright.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
                    page=browser.new_page(viewport={'width':1440,'height':1100})
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.goto(f'http://127.0.0.1:{port}',wait_until='networkidle')
                    page.wait_for_function("document.querySelector('#title').value.length>0")
                    page.locator('[data-tab="audio"]').click()
                    assert page.locator('#muted-voice-controls').is_visible()
                    assert not page.locator('#background-only-note').is_visible()
                    page.locator('[data-voice="tts"]').click()
                    assert page.locator('#narration').is_visible()
                    assert page.locator('#voice-id option').count()>0
                    page.locator('#narration').fill('Xin chao, day la loi doc cua video.')
                    page.locator('#save-project').click()
                    page.wait_for_function("document.querySelector('#save-state').textContent.includes('Đã lưu')")
                    saved=studio.read_project(project['id'])
                    assert saved['draft']['voice_mode']=='tts'
                    page.screenshot(path=str(output/'voice-controls.png'),full_page=True)
                    studio.save_project(project['id'],state='planning',progress_stage='assets',progress={
                        'inventory':{'completed':1,'total':1,'state':'completed'},
                        'assets':{'completed':3,'total':6,'state':'running','detail':'Shared reusable parts'}})
                    page.wait_for_function("document.querySelector('#pipeline-progress').textContent.includes('3/6')")
                    assert page.locator('#pause-render').is_visible()
                    page.screenshot(path=str(output/'pipeline-progress.png'),full_page=True)
                    assert not errors,errors
                    browser.close()
                    print('Voice controls, saved TTS, live stage counts, pause button and browser errors: passed')
            finally:
                server.should_exit=True;thread.join(10);listener.close()


if __name__=='__main__':main()
