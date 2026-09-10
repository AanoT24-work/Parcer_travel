"""Read the exact endpoint used by Canary for each audited hotel."""
import asyncio
import json
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import httpx
from travel_parser.services.normalizer import is_hotel_match

OUT=Path(__file__).resolve().parents[1]/'reports/audit_20260908'


async def main():
    inventory=json.loads((OUT/'inventory.json').read_text(encoding='utf-8'))
    browser=json.loads((OUT/'panteon_responses.json').read_text(encoding='utf-8'))[-1]
    hotels=browser['data']['SecondaryFiltersResult']['Hotels']
    target_names=sorted({r['hotel'] for r in inventory['sample']+inventory['outliers']
                         if any('panteon' in l['url'] for l in r['links'])})
    params=parse_qs(urlparse(browser['url']).query)
    endpoint=browser['url'].split('?')[0]
    async with httpx.AsyncClient(verify=False,timeout=60,headers={
        'TourSearchClient2':'TourSearchClient2','Origin':'https://booking.panteon.ru',
        'Referer':'https://booking.panteon.ru/'}) as client:
        for target in target_names:
            candidates=[h for h in hotels if is_hotel_match(target,h['Name'])]
            reviewed_names = {
                'Emerald Maldives': 'Emerald Maldives Resort & Spa',
                'Robinson Club Maldives': 'ROBINSON Maldives',
                'The Residence Maldives at Dhigurah': 'The Residence Maldives at Dhigurah',
            }
            for prefix, name in reviewed_names.items():
                if target.startswith(prefix):
                    candidates = [h for h in hotels if h['Name'] == name]
            if len(candidates)!=1:
                print('AMBIGUOUS',target,[h['Name'] for h in candidates],flush=True)
                continue
            hotel=candidates[0]
            dest=OUT/f'panteon_hotel_{hotel["Key"]}.json'
            if dest.exists():
                continue
            query={**params,'Hotel':[str(hotel['Key'])]}
            response=await client.get(endpoint,params=query)
            response.raise_for_status()
            data=response.json()
            dest.write_text(json.dumps(dict(target=target,hotel=hotel,url=str(response.url),data=data),ensure_ascii=False),encoding='utf-8')
            print(target,hotel['Name'],len(data.get('Result') or []),flush=True)
            await asyncio.sleep(.8)


asyncio.run(main())
