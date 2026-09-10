"""Measure Panteon differences before and after its itemised transfer service."""
import json
import statistics
from collections import Counter
from pathlib import Path

import openpyxl

from rebuild_audited_report import OUT, employer_offers
from travel_parser.domain.models import TourOffer
from travel_parser.services.comparator import TourPriceComparator


def transfer_cost(offer, multiply_by_pax=True):
    value=0.0
    labels=[]
    for service in offer.raw_metadata.get('Services',[]):
        name=str(service.get('ServiceName',''))
        if not any(term in name.casefold() for term in ('transfer','трансфер')):
            continue
        for detail in service.get('Details') or []:
            cost=float(detail.get('Cost') or 0)
            if multiply_by_pax and detail.get('ByPax'):
                cost*=2
            value+=cost
            label=(detail.get('SubCode1') or {}).get('Value')
            if label:
                labels.append(label)
    return value,', '.join(sorted(set(labels)))


def describe(values):
    values=[abs(v) for v in values]
    return {
        'count':len(values),
        'median_abs_pct':round(statistics.median(values)*100,2),
        'mean_abs_pct':round(statistics.mean(values)*100,2),
        'abs_ge_15':sum(v>=.15 for v in values),
        'abs_ge_40':sum(v>=.40 for v in values),
        'abs_gt_50':sum(v>.50 for v in values),
    }


def main():
    employer=employer_offers('employer_complete_raw.json')
    panteon=[TourOffer.model_validate(x) for x in json.loads((OUT/'refreshed_panteon.json').read_text(encoding='utf-8'))]
    rows,_=TourPriceComparator().compare(employer+panteon)
    raw=[]
    adjusted_one=[]
    adjusted_pax=[]
    examples=[]
    hotels_40=Counter()
    signs_40=Counter()
    for row in rows:
        offers=row.competitors_all_offers.get('Пантеон (Panteon)')
        if not row.employer_all_offers or not offers:
            continue
        emp=min(row.employer_all_offers,key=lambda o:o.price_rub)
        comp=min(offers,key=lambda o:o.price_rub)
        cost_one,labels=transfer_cost(comp,False)
        cost_pax,_=transfer_cost(comp,True)
        raw_diff=(comp.price-emp.price)/emp.price
        raw.append(raw_diff)
        if comp.price>cost_one:
            adjusted_one.append(((comp.price-cost_one)-emp.price)/emp.price)
        if comp.price>cost_pax:
            adjusted_pax.append(((comp.price-cost_pax)-emp.price)/emp.price)
        if abs(raw_diff)>=.40:
            hotels_40[row.hotel_name]+=1
            signs_40['Пантеон дороже' if raw_diff>0 else 'Пантеон дешевле']+=1
            examples.append((abs(raw_diff),row.hotel_name,emp.room_type,comp.room_type,emp.meal_type,
                             emp.price,comp.price,cost_one,cost_pax,labels,raw_diff,emp.url,comp.url))
    print('RAW',describe(raw))
    print('ADJUSTED_COST_AS_TOTAL',describe(adjusted_one))
    print('ADJUSTED_BYPAX_X2',describe(adjusted_pax))
    print('SIGNS_GE40',signs_40)
    print('HOTELS_GE40',hotels_40.most_common(20))
    print('EXAMPLES')
    for item in sorted(examples,reverse=True)[:25]:
        print(item)
    wb=openpyxl.Workbook()
    ws=wb.active
    ws.title='Пантеон от 40%'
    ws.append(['Абсолютная разница','Отель','Номер нанимателя','Номер Пантеона','Питание',
               'Цена нанимателя','Цена Пантеона','Стоимость трансфера API','Стоимость ×2 при ByPax',
               'Вид трансфера','Знаковая разница','Ссылка нанимателя','Ссылка Пантеона'])
    for item in sorted(examples,reverse=True):
        ws.append(item)
        ws.cell(ws.max_row,1).number_format='0.00%'
        ws.cell(ws.max_row,11).number_format='0.00%'
    ws.freeze_panes='A2'
    ws.auto_filter.ref=ws.dimensions
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width=min(60,max(14,max(len(str(c.value or '')) for c in col)+2))
    dest=OUT/'panteon_40pct_audit.xlsx'
    wb.save(dest)
    print('FILE',dest)


if __name__=='__main__':
    main()
