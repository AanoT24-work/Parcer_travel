"""Audit price outliers using complete source data and comparable tariff scope."""
import json
from collections import Counter
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

from rebuild_audited_report import OUT, employer_offers
from travel_parser.domain.models import TourOffer
from travel_parser.services.comparator import TourPriceComparator
from travel_parser.services.normalizer import normalize_room_type, room_similarity


ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/'reports/audit_20260908/detailed_tariff_audit.xlsx'
FILES={
    'Russian Express':'refreshed_russian_express.json',
    'Resort Holiday':'refreshed_resort_holiday.json',
    'Space Travel':'refreshed_space_travel.json',
    'Kazunion Touroperator':'refreshed_kazunion.json',
    'Пантеон (Panteon)':'refreshed_panteon.json',
}


def load_offers(path):
    return [TourOffer.model_validate(item) for item in json.loads(path.read_text(encoding='utf-8'))]


def has_transport(offer):
    if offer.includes_transfer is True:
        return True
    return any(
        any(term in str(service.get('ServiceName','')).casefold() for term in ('transfer','трансфер'))
        for service in offer.raw_metadata.get('Services',[])
    )


def reason(emp,comp):
    er=normalize_room_type(emp.room_type)
    cr=normalize_room_type(comp.room_type)
    if comp.includes_transfer is True:
        return 'В тариф конкурента включён трансфер/лодка/внутренний перелёт'
    if er != cr:
        return f'Нечёткое сопоставление названий номера (сходство {room_similarity(er,cr):.2f})'
    eraw=str(emp.raw_metadata.get('raw_meal') or emp.meal_type)
    craw=str(comp.raw_metadata.get('raw_meal') or comp.meal_type)
    if eraw.casefold() != craw.casefold():
        return 'Номер совпадает; питание эквивалентно после перевода; различие тарифа/контракта'
    return 'Названия номера и питания совпадают; различие самого тарифа/контракта'


def main():
    employer=employer_offers('employer_complete_raw.json')
    competitors=[]
    counts=[]
    excluded=[]
    for operator,filename in FILES.items():
        offers=load_offers(OUT/filename)
        transport=[o for o in offers if has_transport(o)]
        eligible=[o for o in offers if not has_transport(o)]
        competitors.extend(eligible)
        excluded.extend(transport)
        counts.append((operator,len(offers),len(eligible),len(transport)))

    rows,_=TourPriceComparator().compare(employer+competitors)
    audit=[]
    reasons=Counter()
    operators=Counter()
    for row in rows:
        if not row.employer_all_offers:
            continue
        emp=min(row.employer_all_offers,key=lambda o:o.price_rub)
        for operator,offers in row.competitors_all_offers.items():
            comp=min(offers,key=lambda o:o.price_rub)
            diff=(comp.price_rub-emp.price_rub)/emp.price_rub if emp.price_rub else 0
            if abs(diff)<.15:
                continue
            why=reason(emp,comp)
            reasons[why.split(' (')[0]]+=1
            operators[operator]+=1
            audit.append([
                row.hotel_name,emp.room_type,comp.room_type,emp.meal_type,
                emp.raw_metadata.get('raw_meal'),comp.raw_metadata.get('raw_meal'),
                emp.price,comp.price,diff,operator,why,emp.tour_name,comp.tour_name,
                emp.price_type,comp.price_type,emp.url,comp.url,
            ])
    audit.sort(key=lambda r:abs(r[8]),reverse=True)

    wb=openpyxl.Workbook()
    ws=wb.active
    ws.title='Сводка'
    ws.append(['Источник','Всего получено','Сопоставимо без транспорта','Исключено: транспорт'])
    for item in counts:
        ws.append(item)
    ws.append([])
    ws.append(['Причина отклонения >=15%','Количество сравнений'])
    for item in reasons.most_common():
        ws.append(item)
    ws.append([])
    ws.append(['Оператор','Отклонений >=15%'])
    for item in operators.most_common():
        ws.append(item)

    wa=wb.create_sheet('Отклонения от 15%')
    headers=['Отель','Номер нанимателя','Номер конкурента','Питание','Исходное питание нанимателя',
             'Исходное питание конкурента','Цена нанимателя','Цена конкурента','Разница %','Конкурент',
             'Предварительная причина','Программа нанимателя','Программа конкурента','SPO нанимателя',
             'SPO конкурента','Ссылка нанимателя','Ссылка конкурента']
    wa.append(headers)
    for item in audit:
        wa.append(item)
        wa.cell(wa.max_row,9).number_format='0.00%'

    we=wb.create_sheet('Исключён транспорт')
    we.append(['Оператор','Отель','Номер','Питание','Цена','Программа','SPO','Состав транспорта','Стоимость транспорта из API','Ссылка'])
    for o in excluded:
        service_labels=[]
        service_cost=0.0
        for service in o.raw_metadata.get('Services',[]):
            if any(term in str(service.get('ServiceName','')).casefold() for term in ('transfer','трансфер')):
                for detail in service.get('Details') or []:
                    label=(detail.get('SubCode1') or {}).get('Value')
                    if label:
                        service_labels.append(str(label))
                    service_cost+=float(detail.get('Cost') or 0)*(2 if detail.get('ByPax') else 1)
        if not service_labels:
            service_labels=[str(o.price_type or o.tour_name)]
        we.append([o.operator_name,o.hotel_name,o.room_type,o.meal_type,o.price,o.tour_name,
                   o.price_type,', '.join(sorted(set(service_labels))),service_cost or None,o.url])

    for sheet in wb.worksheets:
        sheet.freeze_panes='A2'
        sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:
            cell.font=Font(bold=True)
        for column in sheet.columns:
            letter=column[0].column_letter
            sheet.column_dimensions[letter].width=min(60,max(12,max(len(str(c.value or '')) for c in column)+2))
    wb.save(DEST)
    print('COUNTS',counts)
    print('OUTLIERS',len(audit),operators)
    print('REASONS',reasons)
    print('FILE',DEST)


if __name__=='__main__':
    main()
