"""Exercise naming and deletion in an isolated Studio with no user projects."""
import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from codex_blender.config import ROOT
from playwright.async_api import async_playwright


async def main():
    folder=ROOT/'outputs'/('project-controls-'+str(time.time_ns()))
    folder.mkdir(parents=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    code=(
        'from pathlib import Path; from codex_blender import config,studio,library; '
        f'config.DATA=studio.DATA=library.DATA=Path({str(folder/"data")!r}); '
        f'config.OUTPUTS=Path({str(folder/"renders")!r}); '
        'from codex_blender.webapp import app; import uvicorn; '
        f'uvicorn.run(app,host="127.0.0.1",port={port})')
    with (folder/'server.log').open('w',encoding='utf-8') as log:
        server=subprocess.Popen([sys.executable,'-c',code],cwd=ROOT,stdout=log,stderr=log)
        try:
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
                try:
                    page=await browser.new_page(viewport={'width':1440,'height':1000})
                    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                    for attempt in range(60):
                        try:
                            await page.goto(f'http://127.0.0.1:{port}/',wait_until='networkidle');break
                        except Exception:
                            if server.poll() is not None or attempt==59:raise
                            await asyncio.sleep(.25)
                    await page.wait_for_selector('[data-project]')
                    initial=await page.locator('[data-project]').count()
                    await page.locator('#new-project').click()
                    assert await page.locator('#new-project-dialog').is_visible()
                    assert await page.locator('[data-project]').count()==initial
                    await page.locator('#cancel-new-project').click()
                    assert await page.locator('[data-project]').count()==initial
                    await page.locator('#new-project').click()
                    await page.locator('#new-project-name').fill('  Dự án kiểm thử  ')
                    await page.locator('#confirm-new-project').click()
                    await page.wait_for_function("document.querySelector('#title').value==='Dự án kiểm thử'")
                    assert await page.locator('[data-project]').count()==initial+1
                    button=page.locator('[data-project].active')
                    pid=await button.get_attribute('data-project')
                    record=folder/'data'/'projects'/pid/'project.json'
                    data=json.loads(record.read_text(encoding='utf-8'))
                    data['state']='planning'
                    record.write_text(json.dumps(data),encoding='utf-8')
                    page.once('dialog',lambda dialog:dialog.accept())
                    await page.locator(f'[data-delete-project="{pid}"]').click()
                    await page.wait_for_function('(id)=>!document.querySelector(`[data-project="${id}"]`)',arg=pid)
                    assert await page.locator('[data-project]').count()==initial
                    assert (folder/'data'/'deleted-projects'/pid/'.deleted').exists()
                    assert not errors,errors
                    await page.screenshot(path=str(folder/'project-controls.png'))
                    print('Passed: name before creation, cancel without creating, trim name, delete planning project; no browser errors.')
                finally:
                    await browser.close()
        finally:
            server.terminate();server.wait(timeout=15)


if __name__=='__main__':
    asyncio.run(main())
