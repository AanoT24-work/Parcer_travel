"""Assemble source evidence and a per-row audit workbook."""
import json
from collections import defaultdict, Counter
from pathlib import Path
import openpyxl
from travel_parser.services.normalizer import normalize_hotel_name, normalize_meal_type, normalize_room_type, room_semantics_compatible, room_similarity
from travel_parser.services.validator import looks_like_transfer, looks_like_promo

OUT=Path(__file__).resolve().parents[1]/'reports/audit_20260908'


def main():
    findings=json.loads((OUT/'findings.json').read_text(encoding='utf-8'))
    original=openpyxl.load_workbook(OUT.parent/'travel_price_comparison_20260908.xlsx',read_only=True)
    panteon_original=defaultdict(list)
    for row in original.worksheets[-1].iter_rows(min_row=2,values_only=True):
        if row[0]=='Пантеон (Panteon)':
            panteon_original[(normalize_hotel_name(row[2]),float(row[10]))].append(row)
    panteon={}
    for path in OUT.glob('panteon_hotel_*.json'):
        data=json.loads(path.read_text(encoding='utf-8'))
        panteon[data['target']]=data
    sources={}
    for path in OUT.glob('source_*.json'):
        if path.name=='source_groups.json':
            continue
        data=json.loads(path.read_text(encoding='utf-8'))
        for t in data['targets']:
            sources[t['url']]=data
    raw=json.loads((OUT/'employer_complete_raw.json').read_text(encoding='utf-8'))
    for f in findings:
        f['notes']=[]
        f['source_room']=''
        f['source_meal']=''
        if f['operator']=='Пантеон (Panteon)':
            data=panteon.get(f['hotel'])
            expected=panteon_original.get((normalize_hotel_name(data['hotel']['Name'] if data else f['hotel']),f['excel_price']),[])
            expected=[r for r in expected if r[7]==f['meal']]
            matches=[]
            if data:
                for item in data['data'].get('Result',[]):
                    for svc in item.get('Services',[]):
                        if not svc.get('Hotel'):
                            continue
                        for detail in svc.get('HotelDetails',[]):
                            price=float(item.get('Price') or item.get('Cost') or 0)+float(detail.get('Cost') or 0)
                            room=(detail.get('RoomCategory') or {}).get('Value') or (detail.get('Room') or {}).get('Value','')
                            if abs(price-f['excel_price'])<.011 and any(r[8]==room for r in expected):
                                matches.append((item,svc,detail,price,room))
            if matches:
                matches.sort(key=lambda m:(
                    room_similarity(normalize_room_type(f['employer_room']),normalize_room_type(m[4])),
                    normalize_meal_type((m[2].get('Pansion') or {}).get('Value',''))==f['meal'],
                ),reverse=True)
                item,svc,detail,price,room=matches[0]
                f['status']='price_and_room_match'
                f['source_prices']=str(price)
                f['source_room']=room
                f['source_meal']=(detail.get('Pansion') or {}).get('Value','')
                f['source_text']=f"{svc['Hotel']['Value']} | {room} | {f['source_meal']} | {item['StartDate']} | {item.get('DurationInNight')} nights | {price} USD | {item['Name']}"
                f['source_url']=data['url']
                if any(looks_like_transfer(s.get('ServiceName')) and not s.get('IsDeleted') and not s.get('IsNotCalculate') for s in item.get('Services',[])):
                    f['notes'].append('В составе пакета Пантеона есть активная услуга трансфера')
                accommodation=detail.get('AccomodationType') or {}
                if accommodation.get('AdultCount')!=2 or accommodation.get('ChildCount')!=0:
                    f['notes'].append('Не подтверждено размещение 2 взрослых без детей')
            else:
                f['status']='not_found' if data else 'not_checked'
                f['notes'].append('Цена и категория номера не подтверждены')
        else:
            from urllib.parse import parse_qs,urlparse
            params=parse_qs(urlparse(f['url']).query)
            rows=raw if f['operator']=='Employer' else sources.get(f['url'],{}).get('rows',[])
            pairs=(('hotelKey','HOTELS'),('roomKey','ROOMINC'),('mealKey','MEALINC'),('spoKey','SPOINC'),('tourKey','TOURINC'))
            matches=[r for r in rows if all(r['meta'].get(k)==params.get(q,[None])[0] for k,q in pairs)
                     and r['price'] is not None and abs(r['price']-f['excel_price'])<.011]
            if matches:
                r=matches[0]
                cells=r['cells']
                # Read the site's actual column order, independent of parser.
                if f['operator']=='Russian Express':
                    f['source_room']=next((c for c in cells if '/ 2Adult' in c),'')
                    room_index=cells.index(f['source_room']) if f['source_room'] else -1
                    f['source_meal']=cells[room_index+1] if room_index>=0 else ''
                else:
                    f['source_meal']=cells[6]
                    f['source_room']=cells[7]
                if looks_like_transfer(f['source_text']):
                    f['notes'].append('В тарифе/питании указан трансфер или лодка')
                import re
                if looks_like_promo(re.sub(r'_promo\b','',f['source_text'],flags=re.I)):
                    f['notes'].append('В названии/тарифе указан EB или промо')
        if f['source_meal'] and normalize_meal_type(f['source_meal'])!=f['meal']:
            f['notes'].append('Исходное питание отличается от обобщенного кода Excel: '+normalize_meal_type(f['source_meal']))
        named_villa = 'St. Regis' in f['hotel'] and any(
            f['employer_room'].startswith(name) and f['source_room'].startswith(name)
            for name in ('Knickerbocker Villa','Cesar Balsa Villa'))
        if f['source_room'] and not named_villa and not room_semantics_compatible(normalize_room_type(f['employer_room']),normalize_room_type(f['source_room'])):
            f['notes'].append('Значимые признаки категории номера не совпадают')
    (OUT/'reviewed_findings.json').write_text(json.dumps(findings,ensure_ascii=False,indent=2),encoding='utf-8')
    print('SOURCE_CHECKS',Counter((f['operator'],f['status']) for f in findings))
    print('NOTES',Counter(note for f in findings for note in f['notes']))
    wb=openpyxl.Workbook()
    wb.remove(wb.active)
    for selection,title in [('outliers','Отклонения от 15 процентов'),('sample','Случайные 50')]:
        ws=wb.create_sheet(title)
        ws.append(['Исходный лист','Строка','Отель','Номер нанимателя','Питание Excel','Min Diff %','Проверено цен','Всего цен','Замечания'])
        groups=defaultdict(list)
        for f in findings:
            if f['selection']==selection:
                groups[(f['sheet'],f['row'])].append(f)
        for (sheet,row),items in groups.items():
            f=items[0]
            notes=sorted({n for i in items for n in i['notes']})
            verified=sum(i['status'] in ('price_and_keys_match','price_and_room_match') for i in items)
            ws.append([sheet,row,f['hotel'],f['employer_room'],f['meal'],f['min_diff'],verified,len(items),'; '.join(notes) or 'Цена и параметры в доступной выдаче совпадают'])
            ws.cell(ws.max_row,6).number_format='0.00%'
    ws=wb.create_sheet('Подтверждения по источникам')
    ws.append(['Выборка','Лист','Строка','Отель','Оператор','Цена Excel','Цена источника','Статус','Номер источника','Питание источника','Замечания','Текст источника','Ссылка'])
    for f in findings:
        ws.append([f['selection'],f['sheet'],f['row'],f['hotel'],f['operator'],f['excel_price'],f['source_prices'],f['status'],f['source_room'],f['source_meal'],'; '.join(f['notes']),f['source_text'],f.get('source_url',f['url'])])
        ws.cell(ws.max_row,13).hyperlink=f.get('source_url',f['url'])
    for ws in wb:
        ws.freeze_panes='A2'
        ws.auto_filter.ref=ws.dimensions
        for c in ws[1]:
            c.font=openpyxl.styles.Font(bold=True,color='FFFFFF')
            c.fill=openpyxl.styles.PatternFill('solid',fgColor='1F497D')
        for column in range(1,ws.max_column+1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(column)].width=25 if column<4 else 40
    wb.save(OUT/'audit_results.xlsx')


if __name__=='__main__':
    main()
