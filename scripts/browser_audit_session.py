"""Interactive local browser for read-only inspection of operator search pages."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parents[1] / 'reports/audit_20260908'


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(ignore_https_errors=True, viewport={'width':1500,'height':1000})
        async def response_received(response):
            if 'TourForWeb/search' in response.url:
                try:
                    data = await response.json()
                    (OUT / 'panteon_browser_response.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
                    print('PANTEON_RESPONSE',len(data.get('Result') or []),flush=True)
                except Exception:
                    pass
        page.on('response',response_received)
        while True:
            command = json.loads(await asyncio.to_thread(input))
            try:
                if command['action'] == 'goto':
                    await page.goto(command['url'],wait_until='domcontentloaded',timeout=60000)
                    await page.wait_for_timeout(3000)
                elif command['action'] == 'evaluate':
                    print(json.dumps(await page.evaluate(command['js']),ensure_ascii=False),flush=True)
                elif command['action'] == 'captcha':
                    await page.locator('#fcaptcha').fill(command['answer'])
                    await page.locator('.captcha-confirm-input').click()
                    await page.wait_for_timeout(3000)
                elif command['action'] == 'stop':
                    break
                await page.screenshot(path=str(OUT / 'browser_current.png'))
                body=await page.locator('body').inner_text()
                (OUT / 'browser_current.txt').write_text(body,encoding='utf-8')
                (OUT / 'browser_current.html').write_text(await page.content(),encoding='utf-8')
                print('PAGE',page.url,'TEXT',body[-5000:],flush=True)
            except Exception as exc:
                print('ERROR',str(exc),flush=True)
        await browser.close()


asyncio.run(main())
