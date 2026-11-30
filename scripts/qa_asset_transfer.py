"""Exercise library ZIP download/import in an isolated Studio using an existing model."""
import asyncio
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codex_blender.config import ROOT, assets_dir
from codex_blender.library import catalog
from playwright.async_api import async_playwright


async def main():
    source_root = assets_dir()
    models = [item for item in catalog(source_root) if item['kind'] == 'model' and not item['internal']]
    if len(models) < 2:
        raise RuntimeError('QA needs two existing library models; it never builds the library.')
    folder = ROOT / 'outputs' / ('asset-transfer-ui-' + str(time.time_ns()))
    source, destination = folder / 'source', folder / 'destination'
    source.mkdir(parents=True); destination.mkdir()
    shutil.copy2(source_root / models[0]['path'], source / 'model.glb')
    meta = {'asset_id': 'transfer-qa-model', 'name': 'Model kiểm thử', 'description': 'Asset dùng lại từ thư viện'}
    if models[0].get('preview') and (source_root / models[0]['preview']).is_file():
        shutil.copy2(source_root / models[0]['preview'], source / 'preview.png')
        meta['preview'] = 'preview.png'
    (source / 'model.asset.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0)); port = listener.getsockname()[1]
    code = (
        'from pathlib import Path; from codex_blender import config,studio,library; '
        f'config.DATA=studio.DATA=library.DATA=Path({str(folder / "data")!r}); '
        f'config.ASSETS=library.ASSETS=Path({str(source)!r}); '
        f'config.OUTPUTS=Path({str(folder / "renders")!r}); '
        'from codex_blender.webapp import app; import uvicorn; '
        f'uvicorn.run(app,host="127.0.0.1",port={port})')
    with (folder / 'server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([sys.executable, '-c', code], cwd=ROOT, stdout=log, stderr=log)
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
                try:
                    page = await browser.new_page(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
                    errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
                    for attempt in range(60):
                        try:
                            await page.goto(f'http://127.0.0.1:{port}/#library', wait_until='networkidle'); break
                        except Exception:
                            if server.poll() is not None or attempt == 59:
                                raise
                            await asyncio.sleep(.25)
                    await page.wait_for_selector('#library-export:visible')
                    await page.locator('[data-page="studio"]').click()
                    await page.locator('[data-tab="output"]').click()
                    assert await page.locator('#font').count() == 0
                    assert await page.locator('#upload-font').count() == 0
                    assert await page.locator('#subtitles').is_visible()
                    assert 'Montserrat Black' in await page.locator('#tab-output').inner_text()
                    await page.screenshot(path=str(folder / 'caption-controls.png'), full_page=True)
                    await page.locator('[data-page="library"]').click()
                    async with page.expect_download() as event:
                        await page.locator('#library-export').click()
                    download = await event.value
                    archive = folder / download.suggested_filename
                    await download.save_as(str(archive))
                    assert archive.stat().st_size > 0
                    await page.locator('[data-page="settings"]').click()
                    await page.locator('#assets-directory').fill(str(destination))
                    await page.locator('#save-settings').click()
                    await page.wait_for_function('(path)=>document.querySelector("#library-path").textContent===path', arg=str(destination))
                    await page.locator('[data-page="library"]').click()
                    for expected in (1, 1):
                        async with page.expect_file_chooser() as chooser:
                            await page.locator('#library-import').click()
                        await (await chooser.value).set_files(str(archive))
                        await page.wait_for_function('''()=>{
                            const status=document.querySelector('#library-transfer-status');
                            return !status.hasAttribute('aria-busy') && status.textContent.startsWith('Đã nhập');
                        }''')
                        assert await page.locator('#library-grid .asset-card').count() == expected
                    assert 'Đã nhập 0 file' in await page.locator('#library-transfer-status').inner_text()
                    # Keep a conflicting version in this test library, then import the original again.
                    (destination / 'model.glb').write_bytes((source_root / models[1]['path']).read_bytes())
                    await page.locator('#library-import-input').set_input_files(str(archive))
                    await page.wait_for_function("()=>document.querySelector('#library-transfer-status').textContent.includes('phiên bản')")
                    assert await page.locator('#library-grid .asset-card').count() == 2
                    await page.screenshot(path=str(folder / 'desktop.png'), full_page=True)
                    await page.set_viewport_size({'width': 430, 'height': 900})
                    for name in ('library-export', 'library-import', 'library-upload'):
                        bounds = await page.locator('#' + name).bounding_box()
                        assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= 430, (name, bounds)
                    await page.screenshot(path=str(folder / 'mobile.png'), full_page=True)
                    await page.locator('#library-import-input').set_input_files({
                        'name': 'broken.zip', 'mimeType': 'application/zip', 'buffer': b'not a zip'})
                    await page.wait_for_function("()=>document.querySelector('#library-transfer-status').textContent.includes('bị hỏng')")
                    assert await page.locator('#library-import').is_enabled()
                    assert await page.locator('#library-export').is_enabled()
                    assert not errors, errors
                    print(json.dumps({'result': 'PASS', 'checks': ['ZIP download', 'folder switch', 'import',
                        'reimport', 'conflict preservation', 'mobile buttons', 'invalid ZIP recovery'],
                        'artifacts': str(folder)}, ensure_ascii=False, indent=2))
                finally:
                    await browser.close()
        finally:
            server.terminate(); server.wait(timeout=15)


if __name__ == '__main__':
    asyncio.run(main())
