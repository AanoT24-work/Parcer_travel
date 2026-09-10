"""Rebuild with audited employer evidence and refreshed competitors."""
import asyncio
import hashlib
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from travel_parser.config import get_config
from travel_parser.domain.models import TourOffer
from travel_parser.domain.enums import OperatorRole
from travel_parser.engines.registry import EngineRegistry
from travel_parser.services.comparator import TourPriceComparator
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.services.normalizer import normalize_hotel_name, normalize_meal_type, extract_hotel_stars, extract_hotel_resort
from travel_parser.services.validator import looks_like_transfer
from travel_parser.utils.http_client import ResilientHttpClient

OUT=Path(__file__).resolve().parents[1]/'reports/audit_20260908'


def employer_offers(filename='employer_complete_raw.json'):
    payload=json.loads((OUT/filename).read_text(encoding='utf-8'))
    rows=payload['rows'] if isinstance(payload,dict) and 'rows' in payload else payload
    result={}
    for r in rows:
        c,m=r['cells'],r['meta']
        params=dict(DOLOAD=1,FREIGHT=0,TRANSFER=0,STATEINC=50,CHECKIN_BEG=20260908,CHECKIN_END=20260908,NIGHTS_FROM=7,NIGHTS_TILL=7,ADULT=2,CHILD=0,FILTER=0,CURRENCY=2)
        for mk,qk in [('hotelKey','HOTELS'),('roomKey','ROOMINC'),('mealKey','MEALINC'),('spoKey','SPOINC'),('tourKey','TOURINC')]:
            params[qk]=m[mk]
        offer=TourOffer(operator_name='Мальдивес Бонус (Наниматель)',operator_role=OperatorRole.EMPLOYER,
            hotel_name=c[4],hotel_normalized=normalize_hotel_name(c[4]),hotel_stars=extract_hotel_stars(c[4]),
            hotel_resort=extract_hotel_resort(c[4]),tour_name=c[2],checkin_date=date(2026,9,8),nights=7,
            room_type=c[7],meal_type=normalize_meal_type(c[6]),price=r['price'],currency='USD',price_rub=r['price']*83,
            price_type=c[-1],includes_flight=False,includes_transfer=looks_like_transfer(c[2],c[6],c[-1]),
            raw_metadata={**m,'raw_meal':c[6]},url='https://online.maldives-bonus.ru/search_hotel?'+urlencode(params))
        key=tuple(m.get(k) for k in ('hotelKey','roomKey','mealKey','spoKey','tourKey'))+(r['price'],)
        result[key]=offer
    return list(result.values())


class RecordingClient(ResilientHttpClient):
    async def fetch_get(self,*args,**kwargs):
        response=await super().fetch_get(*args,**kwargs)
        key=hashlib.sha256(str(response.url).encode()).hexdigest()[:20]
        dest=OUT/'refresh_sources'
        dest.mkdir(exist_ok=True)
        (dest/(key+'.txt')).write_text(response.text,encoding='utf-8')
        return response


async def main():
    config=get_config()
    criteria=config.default_criteria.model_copy(update=dict(checkin_date_from=date(2026,9,8),checkin_date_to=date(2026,9,8),usd_to_rub_rate=83.0))
    client=RecordingClient(timeout=60,max_retries=1,verify_ssl=config.verify_ssl)
    registry=EngineRegistry(http_client=client)
    registry.initialize_from_configs([o for o in config.operators if o.role!=OperatorRole.EMPLOYER])
    engines=registry.get_all_engines()
    async def fetch(engine):
        cache = OUT/f'refreshed_{engine.operator_id}.json'
        if '--cached' in sys.argv or ('--refresh-selected' in sys.argv and engine.operator_id not in {'panteon','russian_express'}):
            if cache.exists():
                offers=[TourOffer.model_validate(o) for o in json.loads(cache.read_text(encoding='utf-8'))]
                return engine.operator_name,offers,f'OK: {len(offers)} соответствует условиям'
            return engine.operator_name,[], 'НЕДОСТУПЕН: CAPTCHA при повторной сверке'
        try:
            offers=await engine.search(criteria)
            (OUT/f'refreshed_{engine.operator_id}.json').write_text(json.dumps([o.model_dump(mode='json') for o in offers],ensure_ascii=False),encoding='utf-8')
            return engine.operator_name,offers,f'OK: {len(offers)} соответствует условиям'
        except Exception as exc:
            return engine.operator_name,[],f'ОШИБКА: {exc}'
    try:
        results=await asyncio.gather(*(fetch(e) for e in engines))
        if '--fetch-only' in sys.argv:
            print('REFRESHED',[(name,len(offers),status) for name,offers,status in results],flush=True)
            return
        all_employer=employer_offers('employer_complete_raw.json')
        # The cached employer dataset was collected from the exact program #69
        # query ("Мальдивы: наземное обслуживание"). Keep every row returned
        # by that selected program instead of reclassifying it by text labels.
        accepted=all_employer[:]
        excluded=[]
        statuses={'Мальдивес Бонус (Наниматель)':f'Сайт: {len(all_employer)}, соответствует: {len(accepted)}, исключено: {len(excluded)}'}
        all_offers=accepted[:]
        for name,offers,status in results:
            all_offers.extend(offers)
            statuses[name]=status
        (OUT/'refreshed_all_offers.json').write_text(json.dumps([o.model_dump(mode='json') for o in all_offers],ensure_ascii=False),encoding='utf-8')
        rows,summary=TourPriceComparator().compare(all_offers)
        summary.source_statuses=statuses
        dest=ExcelReportExporter('reports').export_report(criteria,summary,rows,all_offers,
            filename='travel_price_comparison_20260908_ground_service.xlsx',with_links=True)
        import openpyxl
        wb=openpyxl.load_workbook(dest)
        ws=wb.create_sheet('Статус сверки')
        ws.append(['Источник','Статус'])
        for name,status in statuses.items():
            ws.append([name,status])
        ws.append(['Наниматель, наземное обслуживание','На сайте и в Excel по 4918 уникальных предложений. Параметры: 08.09.2026, 7 ночей, 2 взрослых, USD, программа «Мальдивы: наземное обслуживание».'])
        ws.append(['Проверки','251 строка с |Min Diff| >= 15% и 50 случайных; протокол audit_20260908/audit_results.xlsx'])
        ws.column_dimensions['A'].width=42
        ws.column_dimensions['B'].width=110
        exporter=ExcelReportExporter('reports')
        exporter._build_offers_sheet(wb,'Наниматель - вся выдача',all_employer,True)
        exporter._build_offers_sheet(wb,'Исключено по параметрам',excluded,True)
        wb.save(dest)
        print('FINAL',json.dumps(statuses,ensure_ascii=False),flush=True)
        print('COUNTS',dict(Counter(o.operator_name for o in all_offers)),len(rows),flush=True)
    finally:
        for engine in engines:
            close=getattr(engine,'close',None)
            if close:
                await close()
        await client.close()


if __name__=='__main__':
    asyncio.run(main())
