"""Capture the public Canary search and its own search response."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parents[1] / 'reports/audit_20260908'


async def main():
    inventory=json.loads((OUT/'inventory.json').read_text(encoding='utf-8'))
    url=next(l['url'] for r in inventory['sample'] for l in r['links'] if 'panteon' in l['url'])
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        page=await browser.new_page(ignore_https_errors=True,viewport={'width':1500,'height':1000})
        responses=[]
        async def capture(response):
            if 'TourForWeb/search' in response.url:
                try:
                    data=await response.json()
                    responses.append(dict(url=response.url,data=data))
                    (OUT/'panteon_responses.json').write_text(json.dumps(responses,ensure_ascii=False),encoding='utf-8')
                    print('response',response.status,list(data),len(data.get('Result') or []),flush=True)
                except Exception as exc:
                    print(str(exc),flush=True)
        page.on('response',capture)
        await page.goto(url,wait_until='domcontentloaded',timeout=60000)
        await page.wait_for_timeout(20000)
        (OUT/'panteon_browser.txt').write_text(await page.locator('body').inner_text(),encoding='utf-8')
        (OUT/'panteon_browser.html').write_text(await page.content(),encoding='utf-8')
        await page.screenshot(path=str(OUT/'panteon_browser.png'))
        print((await page.locator('body').inner_text())[-10000:],flush=True)
        await browser.close()


asyncio.run(main())
