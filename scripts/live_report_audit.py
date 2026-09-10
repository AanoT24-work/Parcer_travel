"""Read-only audit evidence for the September 8 report; never submits bookings."""
import asyncio
import json
import random
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode
from urllib.parse import urlparse, parse_qs, urlunparse
import httpx
from bs4 import BeautifulSoup
import hashlib
import re
from copy import copy
import csv

import openpyxl
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports' / 'audit_20260908'
OUT.mkdir(exist_ok=True)


def inventory():
    wb = openpyxl.load_workbook(ROOT / 'reports/travel_price_comparison_20260908.xlsx')
    rows = []
    for sheet in wb.worksheets[:2]:
        for cells in sheet.iter_rows(min_row=7):
            values = [c.value for c in cells]
            links = [{'operator': 'Employer' if c.column == 7 else sheet.cell(5, c.column - 1).value,
                      'price': sheet.cell(c.row, c.column - 1).value,
                      'url': c.hyperlink.target} for c in cells if c.hyperlink]
            rows.append(dict(sheet=sheet.title, row=cells[0].row, hotel=values[0], room=values[1],
                             meal=values[2], date=values[3], min_diff=values[8], max_diff=values[9], links=links))
    sample = random.Random(20260908).sample(rows, 50)
    outliers = [r for r in rows if isinstance(r['min_diff'], (float, int)) and abs(r['min_diff']) >= .15]
    counts = Counter(r[0] for r in wb.worksheets[-1].iter_rows(min_row=2, values_only=True))
    data = dict(counts=dict(counts), comparison_rows=len(rows), outlier_count=len(outliers),
                sample_seed=20260908, sample=sample, outliers=outliers)
    (OUT / 'inventory.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in data.items() if k not in ('sample','outliers')}, ensure_ascii=False), flush=True)


def reclassify():
    wb = openpyxl.load_workbook(ROOT / 'reports/travel_price_comparison_20260908.xlsx')
    normal, review = wb.worksheets[:2]
    if [c.value for c in normal[6]] != [c.value for c in review[6]]:
        raise ValueError('Different columns; cannot move rows safely')
    batches = [[], []]
    for sheet in (normal, review):
        for cells in sheet.iter_rows(min_row=7):
            pct = cells[8].value
            target = int(isinstance(pct, (float, int)) and abs(pct) > .5)
            batches[target].append([(c.value, copy(c._style), c.hyperlink.target if c.hyperlink else None) for c in cells])
    for sheet, batch in zip((normal, review), batches):
        sheet.delete_rows(7, sheet.max_row)
        for number, row in enumerate(batch, 7):
            for column, (value, style, link) in enumerate(row, 1):
                cell = sheet.cell(number, column, value)
                cell._style = style
                if link:
                    cell.hyperlink = link
        sheet.auto_filter.ref = f'A6:{openpyxl.utils.get_column_letter(sheet.max_column)}{sheet.max_row}'
    dest = ROOT / 'reports/travel_price_comparison_20260908_min_diff_fixed.xlsx'
    wb.save(dest)
    print('RECLASSIFIED', [len(b) for b in batches], dest, flush=True)


async def browser_probe():
    params = dict(DOLOAD=1, STATEINC=50, CHECKIN_BEG=20260908, CHECKIN_END=20260908,
                  NIGHTS_FROM=7, NIGHTS_TILL=7, ADULT=2, CHILD=0, FILTER=0,
                  CURRENCY=2, FREIGHT=0, TRANSFER=0, TOURINC=69)
    url = 'https://online.maldives-bonus.ru/search_hotel?' + urlencode(params)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(ignore_https_errors=True, viewport={'width':1600,'height':1000})
        await page.goto(url, wait_until='domcontentloaded', timeout=60000)
        await page.wait_for_timeout(4000)
        body = await page.locator('body').inner_text()
        (OUT / 'employer_browser.txt').write_text(body, encoding='utf-8')
        (OUT / 'employer_browser.html').write_text(await page.content(), encoding='utf-8')
        await page.screenshot(path=str(OUT / 'employer_browser.png'), full_page=True)
        print(body[-12000:], flush=True)
        await browser.close()


def raw_rows(html):
    soup = BeautifulSoup(html, 'html.parser')
    rows = []
    for tr in soup.select('tr.price_info'):
        meta = dict(x.split('-', 1) for x in tr.get('class', []) if '-' in x)
        price = tr.select_one('[data-cat-price]')
        rows.append(dict(meta=meta, price=float(price['data-cat-price']) if price else None,
                         cells=[c.get_text(' ', strip=True) for c in tr.find_all('td', recursive=False)],
                         text=tr.get_text(' ', strip=True)))
    return rows


async def count_employer():
    base = dict(DOLOAD=1, STATEINC=50, CHECKIN_BEG=20260908, CHECKIN_END=20260908,
                NIGHTS_FROM=7, NIGHTS_TILL=7, ADULT=2, CHILD=0, FILTER=0,
                CURRENCY=2, FREIGHT=0, TRANSFER=0, TOURINC=69)
    result = []
    async with httpx.AsyncClient(verify=False, timeout=60) as client:
        for page in range(1, 101):
            params = {**base, 'PRICEPAGE': page}
            response = await client.get('https://online.maldives-bonus.ru/search_hotel', params=params)
            response.raise_for_status()
            (OUT / f'employer_page_{page:03}.html').write_text(response.text, encoding='utf-8')
            batch = raw_rows(response.text)
            if 'captcha-wrapper' in response.text:
                raise RuntimeError('CAPTCHA: count incomplete')
            print('EMPLOYER_PAGE', page, len(batch), flush=True)
            if not batch:
                break
            result.extend(batch)
            await asyncio.sleep(1.5)
    (OUT / 'employer_raw.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    print('EMPLOYER_RAW_COUNT', len(result), flush=True)


async def source_pages():
    data = json.loads((OUT / 'inventory.json').read_text(encoding='utf-8'))
    groups = {}
    for row in data['outliers'] + data['sample']:
        for link in row['links']:
            parsed = urlparse(link['url'])
            if 'panteon' in parsed.netloc:
                continue
            params = parse_qs(parsed.query)
            for key in ('SPOINC', 'ROOMINC', 'MEALINC', 'COSTMIN', 'COSTMAX', 'PRICEPAGE'):
                params.pop(key, None)
            url = urlunparse(parsed._replace(query=urlencode(params, doseq=True)))
            groups.setdefault(url, []).append(dict(row=row['row'], sheet=row['sheet'], **link))
    (OUT / 'source_groups.json').write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding='utf-8')
    print('SOURCE_GROUPS', len(groups), flush=True)
    domains = {}
    for url, targets in groups.items():
        domains.setdefault(urlparse(url).netloc, []).append((url, targets))

    async def domain_worker(domain, jobs):
        async with httpx.AsyncClient(verify=False, timeout=60, follow_redirects=True) as client:
            for url, targets in jobs:
                key = hashlib.sha256(url.encode()).hexdigest()[:16]
                dest = OUT / f'source_{key}.json'
                if dest.exists():
                    continue
                record = dict(url=url, targets=targets, rows=[], status='ok')
                try:
                    for page in range(1, 101):
                        response = await client.get(url + '&PRICEPAGE=' + str(page))
                        response.raise_for_status()
                        (OUT / f'source_{key}_{page}.html').write_text(response.text, encoding='utf-8')
                        if 'captcha-wrapper' in response.text or 'value="antibot"' in response.text:
                            raise RuntimeError('CAPTCHA')
                        rows = raw_rows(response.text)
                        if rows and record['rows'][-len(rows):] == rows:
                            record['status'] = 'repeated_page'
                            break
                        record['rows'].extend(rows)
                        if len(rows) < 100:
                            break
                        await asyncio.sleep(1.5)
                except Exception as exc:
                    record['status'] = str(exc)
                dest.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
                print(domain, key, len(record['rows']), record['status'], flush=True)
                if record['status'] == 'CAPTCHA':
                    print('DOMAIN_BLOCKED', domain, flush=True)
                    return
                await asyncio.sleep(1.5)
    await asyncio.gather(*(domain_worker(d,j) for d,j in domains.items()))


def evaluate_sources():
    inventory = json.loads((OUT / 'inventory.json').read_text(encoding='utf-8'))
    records = {}
    for path in OUT.glob('source_*.json'):
        if path.name == 'source_groups.json':
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        for target in data['targets']:
            records[target['url']] = data
    employer_path = OUT / 'employer_complete_raw.json'
    if employer_path.exists():
        employer_rows = json.loads(employer_path.read_text(encoding='utf-8'))
        for r in employer_rows:
            r['text'] = ' '.join(r['cells'])
        for row in inventory['outliers'] + inventory['sample']:
            for link in row['links']:
                if link['operator'] == 'Employer':
                    records[link['url']] = dict(status='ok',rows=employer_rows)
    findings = []
    for selection in ('outliers', 'sample'):
        for row in inventory[selection]:
            for link in row['links']:
                data = records.get(link['url'])
                params = parse_qs(urlparse(link['url']).query)
                expected = {key:params[param][0] for key,param in (
                    ('hotelKey','HOTELS'),('roomKey','ROOMINC'),('mealKey','MEALINC'),
                    ('spoKey','SPOINC'),('tourKey','TOURINC'),('adult','ADULT'),
                    ('child','CHILD'),('checkIn','CHECKIN_BEG'),('nights','NIGHTS_FROM')) if param in params}
                matches = [r for r in (data or {}).get('rows', []) if all(r['meta'].get(k)==v for k,v in expected.items())]
                exact = [r for r in matches if r['price'] is not None and abs(r['price']-link['price']) < .011]
                status = ('price_and_keys_match' if exact else 'price_changed' if matches else 'not_found') if data and data['status']=='ok' else (data or {}).get('status','not_checked')
                findings.append(dict(selection=selection, sheet=row['sheet'], row=row['row'],
                    hotel=row['hotel'], employer_room=row['room'], meal=row['meal'],
                    min_diff=row['min_diff'], operator=link['operator'], excel_price=link['price'],
                    status=status, source_prices=';'.join(str(r['price']) for r in matches),
                    source_text=' || '.join(r['text'] for r in (exact or matches)),url=link['url']))
    (OUT / 'findings.json').write_text(json.dumps(findings,ensure_ascii=False,indent=2),encoding='utf-8')
    with (OUT / 'findings.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(findings[0]))
        writer.writeheader()
        writer.writerows(findings)
    print(Counter((r['operator'],r['status']) for r in findings),flush=True)


def compare_count():
    raw=json.loads((OUT/'employer_complete_raw.json').read_text(encoding='utf-8'))
    fields=(('hotelKey','HOTELS'),('roomKey','ROOMINC'),('mealKey','MEALINC'),('spoKey','SPOINC'),('tourKey','TOURINC'))
    live={tuple(r['meta'].get(k) for k,_ in fields)+(r['price'],):r for r in raw}
    wb=openpyxl.load_workbook(ROOT/'reports/travel_price_comparison_20260908.xlsx')
    excel={}
    for cells in wb.worksheets[-1].iter_rows(min_row=2):
        if cells[1].value != 'Наниматель':
            continue
        params=parse_qs(urlparse(cells[11].hyperlink.target).query)
        key=tuple(params.get(p,[None])[0] for _,p in fields)+(cells[10].value,)
        excel[key]=[c.value for c in cells]
    missing=[v for k,v in live.items() if k not in excel]
    absent=[v for k,v in excel.items() if k not in live]
    data=dict(raw_rows=len(raw),unique_live=len(live),excel=len(excel),missing=missing,absent=absent)
    (OUT/'count_comparison.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(data,ensure_ascii=False,indent=2),flush=True)


if __name__ == '__main__':
    import sys
    if '--inventory' in sys.argv:
        inventory()
    elif '--count' in sys.argv:
        asyncio.run(count_employer())
    elif '--sources' in sys.argv:
        asyncio.run(source_pages())
    elif '--reclassify' in sys.argv:
        reclassify()
    elif '--evaluate' in sys.argv:
        evaluate_sources()
    elif '--compare-count' in sys.argv:
        compare_count()
    else:
        asyncio.run(browser_probe())
