"""Test the local workflow in an isolated Studio, leaving saved projects untouched."""
import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from codex_blender.config import ROOT
from playwright.async_api import async_playwright


async def main():
    folder = ROOT/'outputs'/('local-video-ui-'+str(time.time_ns()))
    folder.mkdir(parents=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    code = (
        'from pathlib import Path; from codex_blender import studio,library,config; '
        f'config.DATA=studio.DATA=library.DATA=Path({str(folder / "data")!r}); '
        'from codex_blender.webapp import app; import uvicorn; '
        f'uvicorn.run(app,host="127.0.0.1",port={port})')
    with (folder/'server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([sys.executable, '-c', code], cwd=ROOT, stdout=log, stderr=log)
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',
                    headless=True, args=['--disable-gpu'])
                try:
                    page = await browser.new_page(viewport={'width':1440, 'height':1100},
                                                  permissions=['clipboard-read', 'clipboard-write'])
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    for attempt in range(60):
                        try:
                            await page.goto(f'http://127.0.0.1:{port}/', wait_until='networkidle')
                            break
                        except Exception:
                            if server.poll() is not None or attempt == 59:
                                raise
                            await asyncio.sleep(.25)
                    await page.locator('#asset-generation-settings summary').click()
                    await page.locator('#generation-workflow').select_option('local')
                    assert await page.locator('#local-video-controls').is_visible()
                    assert await page.locator('#asset-generation-mode').is_disabled()
                    await page.locator('#copy-local-prompt').click()
                    await page.wait_for_function("document.querySelector('#toast').textContent.includes('schema')")
                    prompt = await page.evaluate('navigator.clipboard.readText()')
                    assert 'SCENE_JSON_SCHEMA:' in prompt and 'CURRENT_LIBRARY:' in prompt
                    await page.locator('#load-local-demo').click()
                    await page.wait_for_function("document.querySelector('#prompt').value.includes('local-video-v1')")
                    payload = json.loads(await page.locator('#prompt').input_value())
                    assert payload['format'] == 'local-video-v1'
                    assert await page.locator('#generation-workflow').input_value() == 'local'
                    assert await page.locator('#voice-modes [data-voice="none"]').get_attribute('class') == 'active'
                    # Validate through the real UI/API queue; production rendering is covered separately.
                    await page.route('**/api/projects/*/plan', lambda route: route.continue_(post_data='{"auto_render":false}'))
                    await page.locator('#generate').click()
                    await page.wait_for_function("document.querySelector('#scene-json').value.includes('fridge')", timeout=30000)
                    await page.screenshot(path=str(folder/'local-workflow.png'), full_page=True)
                    assert not errors, errors
                    (folder/'report.json').write_text(json.dumps({'passed':True, 'page_errors':errors,
                        'prompt_characters':len(prompt), 'demo_validated':True}), encoding='utf-8')
                    print(str(folder/'report.json'))
                finally:
                    await browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)


if __name__ == '__main__':
    asyncio.run(main())
