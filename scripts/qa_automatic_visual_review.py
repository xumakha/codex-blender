"""Verify the live AI-results page and its pending state without changing a project."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:8765')
    parser.add_argument('--channel', help='Use an installed browser, for example msedge or chrome')
    parser.add_argument('--output', default='studio-data/validation/automatic-review-live-page.png')
    args = parser.parse_args()
    project_url = f'{args.base_url}/api/projects/{args.project}'
    review_url = project_url+'/visual-reviews?current=1'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=args.channel, args=['--disable-gpu'])
        try:
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            writes, errors = [], []
            page.on('request', lambda request: writes.append(request.url)
                    if request.method not in ('GET', 'HEAD') else None)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'{args.base_url}/visual-review.html?project={args.project}', wait_until='domcontentloaded')
            page.wait_for_function("document.querySelector('#message').textContent.length > 0")
            assert page.locator('button, textarea').count() == 0, 'A manual decision control is still present'
            assert not writes, 'Viewing review results must not submit an approval'
            assert not errors, errors
            print('Live status:', page.locator('#message').inner_text())
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(output), full_page=False)
            print('Read-only results page screenshot:', output)
            # A controlled browser fixture checks the waiting UI; it is never sent to the server.
            page.route(lambda url: url == review_url, lambda route: route.fulfill(json=[{
                'status': 'pending', 'image_count': 0, 'reviewer': 'vision-model', 'label': 'Pending AI fixture'}]))
            page.route(lambda url: url == project_url, lambda route: route.fulfill(json={
                'state': 'error', 'automatic_visual_review': {'status': 'waiting'}}))
            page.reload(wait_until='domcontentloaded')
            page.wait_for_function("document.querySelector('#message').textContent.includes('AI đang tự')")
            assert page.locator('button, textarea').count() == 0
            assert not writes
            assert not errors, errors
            print('Pending automatic review requires no human decision')
            page.route(lambda url: url == project_url, lambda route: route.fulfill(json={
                'state': 'paused', 'automatic_visual_review': {'status': 'running'}}))
            page.reload(wait_until='domcontentloaded')
            page.wait_for_function("document.querySelector('#message').textContent.includes('tạm dừng theo yêu cầu')")
            assert not writes
            assert not errors, errors
            print('A saved user pause takes priority over an interrupted AI review')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
