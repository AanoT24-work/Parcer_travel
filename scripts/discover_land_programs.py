"""Inspect currently offered transfer-free search programs."""
import asyncio,json
from pathlib import Path
from urllib.parse import urlparse,parse_qs
import httpx

OUT=Path(__file__).resolve().parents[1]/'reports/audit_20260908'
async def main():
    d=json.loads((OUT/'panteon_responses.json').read_text(encoding='utf-8'))[-1]
    params=parse_qs(urlparse(d['url']).query)
    params.pop('Tour',None)
    async with httpx.AsyncClient(verify=False,timeout=60,headers={'TourSearchClient2':'TourSearchClient2','Origin':'https://booking.panteon.ru','Referer':'https://booking.panteon.ru/'}) as client:
        response=await client.get(d['url'].split('?')[0],params=params)
        data=response.json()
        (OUT/'panteon_all_programs.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        print([(p['Key'],p['Name']) for p in data['SecondaryFiltersResult']['TourPrograms']],flush=True)
asyncio.run(main())
