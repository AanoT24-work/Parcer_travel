"""Генератор аналитических отчетов Excel с использованием OpenPyXL с форматированием и KPI-дашбордами."""
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse
from uuid import uuid4
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter

from travel_parser.domain.enums import ComparisonWinner, OperatorRole
from travel_parser.domain.models import (
    ComparisonSummary,
    PriceComparisonRow,
    SearchCriteria,
    TourOffer,
)
from travel_parser.utils.logger import logger


# Определение стилей оформления
NAVY_HEADER_FILL = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
HEADER_FONT = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")

KPI_TITLE_FONT = Font(name="Segoe UI", size=10, bold=False, color="595959")
KPI_VALUE_FONT = Font(name="Segoe UI", size=18, bold=True, color="1F497D")

TITLE_FONT = Font(name="Segoe UI", size=16, bold=True, color="1F497D")
SUBTITLE_FONT = Font(name="Segoe UI", size=10, italic=True, color="7F7F7F")
REGULAR_FONT = Font(name="Segoe UI", size=10, color="000000")
BOLD_FONT = Font(name="Segoe UI", size=10, bold=True, color="000000")

# Заливки и шрифты для статусов
GREEN_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
GREEN_FONT = Font(name="Segoe UI", size=10, bold=True, color="276A3C")

RED_FILL = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
RED_FONT = Font(name="Segoe UI", size=10, bold=True, color="C00000")

YELLOW_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
YELLOW_FONT = Font(name="Segoe UI", size=10, bold=True, color="7F6000")

BLUE_FILL = PatternFill(start_color="DCE6F1", end_color="DCE6F1", fill_type="solid")
BLUE_FONT = Font(name="Segoe UI", size=10, bold=True, color="1F497D")

GREY_FILL = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
GREY_FONT = Font(name="Segoe UI", size=10, bold=True, color="595959")

ZEBRA_FILL = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)

KPI_BORDER = Border(
    left=Side(style="medium", color="1F497D"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)


class ExcelReportExporter:
    """Экспорт спарсенных предложений и сравнительной аналитики в форматированную книгу Excel."""

    def __init__(self, output_dir: str = "reports") -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def export_report(
        self,
        criteria: SearchCriteria,
        summary: ComparisonSummary,
        comparisons: List[PriceComparisonRow],
        all_offers: List[TourOffer],
        filename: Optional[str] = None,
        with_links: bool = True,
    ) -> Path:
        """Создание многостраничной книги отчета Excel и сохранение ее на диск."""
        if not filename:
            date_str = criteria.checkin_date_from.strftime("%Y%m%d")
            file_path = self.output_dir / f"travel_price_comparison_{date_str}_{uuid4().hex}.xlsx"
        else:
            p = Path(filename)
            file_path = p if p.is_absolute() or len(p.parts) > 1 else self.output_dir / filename

        file_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"Generating Excel comparison report: {file_path}")

        wb = openpyxl.Workbook()
        # Удаление стандартного листа
        wb.remove(wb.active)

        # 1. Матрица сравнения — главный лист, идёт первым
        if comparisons:
            # В отчёт не попадают строки с минимальной разницей вне ±28%.
            filtered_comparisons = [
                c for c in comparisons
                if c.employer_price is not None
                and (
                    (min_diff := self._min_displayed_difference(c)) is None
                    or abs(min_diff) <= 0.28
                )
            ]
            excluded_comparisons = [
                c for c in comparisons
                if c.employer_price is not None
                and (min_diff := self._min_displayed_difference(c)) is not None
                and abs(min_diff) > 0.28
            ]
            self._build_filtered_summary_sheet(
                wb, criteria, summary, len(filtered_comparisons), len(excluded_comparisons)
            )
            if filtered_comparisons:
                self._build_comparison_sheet(wb, filtered_comparisons, "⚖️ Сравнение цен", with_links=with_links)

        # 2. Лист со всеми предложениями
        all_offers_sorted = sorted(
            all_offers,
            key=lambda x: (x.hotel_name, x.checkin_date, x.price_rub)
        )
        self._build_offers_sheet(wb, "📋 Все предложения", all_offers_sorted, with_links=with_links)

        wb.save(file_path)
        logger.info(f"Excel report successfully written to {file_path}")
        return file_path

    @staticmethod
    def _min_displayed_difference(row: PriceComparisonRow) -> Optional[float]:
        """Minimum per-operator difference in the same form as Excel Min Diff %."""
        employer = row.employer_offer
        if employer is None or employer.price <= 0:
            return None

        differences = []
        for offers in row.competitors_all_offers.values():
            if offers:
                best = min(offers, key=lambda offer: offer.price_rub)
                differences.append((best.price - employer.price) / employer.price)
        return min(differences) if differences else None

    def _build_filtered_summary_sheet(
        self,
        wb: openpyxl.Workbook,
        criteria: SearchCriteria,
        summary: ComparisonSummary,
        shown_rows: int,
        excluded_rows: int,
    ) -> None:
        """Create the first-sheet summary for the ±28% comparison report."""
        ws = wb.create_sheet("📊 Сводка")
        ws["A1"] = "СВОДКА СРАВНЕНИЯ ЦЕН"
        ws["A1"].font = TITLE_FONT
        ws["A2"] = (
            f"{criteria.destination_country} · заезд {criteria.checkin_date_from:%d.%m.%Y} · "
            f"{criteria.nights_from} ночей · {criteria.adults} взрослых"
        )
        ws["A2"].font = SUBTITLE_FONT

        rows = [
            ("Строк показано в сравнении", shown_rows),
            ("Всего предложений собрано", summary.total_offers_parsed),
            ("Предложений нанимателя", summary.total_employer_offers),
            ("Предложений конкурентов", summary.total_competitor_offers),
        ]
        for row_index, (label, value) in enumerate(rows, start=4):
            ws.cell(row=row_index, column=1, value=label)
            ws.cell(row=row_index, column=2, value=value)
            ws.cell(row=row_index, column=1).font = BOLD_FONT

        header_row = 12
        for column, value in enumerate(("Источник", "Предложений"), start=1):
            cell = ws.cell(row=header_row, column=column, value=value)
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
        for row_index, (operator, count) in enumerate(
            sorted(summary.operators_offer_counts.items()), start=header_row + 1
        ):
            ws.cell(row=row_index, column=1, value=operator)
            ws.cell(row=row_index, column=2, value=count)

        ws.column_dimensions["A"].width = 42
        ws.column_dimensions["B"].width = 28

    def _build_summary_sheet(
        self,
        wb: openpyxl.Workbook,
        criteria: SearchCriteria,
        summary: ComparisonSummary,
        comparisons: List[PriceComparisonRow],
    ) -> None:
        """Построение вкладки сводного дашборда с карточками KPI и статистикой по операторам."""
        ws = wb.create_sheet(title="📊 Сводка и KPI")
        ws.views.sheetView[0].showGridLines = True

        # Заголовок отчета
        ws["A1"] = "СВОДНЫЙ АНАЛИТИЧЕСКИЙ ОТЧЕТ СРАВНЕНИЯ ЦЕН НА ТУРЫ"
        ws["A1"].font = TITLE_FONT
        ws["A2"] = (
            f"Направление: {criteria.destination_country} | Заезд: {criteria.checkin_date_from.strftime('%d.%m.%Y')} "
            f"| Ночей: {criteria.nights_from} | Туристов: {criteria.adults} взр. "
            f"| Сформировано: {summary.generated_at.strftime('%d.%m.%Y %H:%M')}"
        )
        ws["A2"].font = SUBTITLE_FONT

        # Карточки метрик KPI
        kpis = [
            ("Всего предложений собрано", f"{summary.total_offers_parsed:,}"),
            ("Уникальных отелей совпало", f"{summary.matched_unique_hotels} из {summary.employer_unique_hotels}"),
            ("Наниматель дешевле (Выиграно)", f"{summary.employer_cheaper_count:,}"),
            ("Конкурент дешевле (Проиграно)", f"{summary.competitor_cheaper_count:,}"),
            ("Доля лидерства нанимателя", f"{summary.employer_advantage_percent:.1f}%"),
            ("Средняя экономия клиента", f"{summary.average_discount_rub / criteria.usd_to_rub_rate:,.2f} USD"),
        ]

        # Отрисовка блоков KPI в 2 строки по 3 колонки
        card_coords = [("A4", "B4"), ("C4", "D4"), ("E4", "F4"), ("A7", "B7"), ("C7", "D7"), ("E7", "F7")]

        for idx, (title, val) in enumerate(kpis):
            c_top_left, c_bottom_right = card_coords[idx]
            tl_col = c_top_left[0]
            tl_row = int(c_top_left[1:])

            # Ячейка заголовка карточки
            ws[f"{tl_col}{tl_row}"] = title
            ws[f"{tl_col}{tl_row}"].font = KPI_TITLE_FONT
            ws[f"{tl_col}{tl_row}"].fill = ZEBRA_FILL
            ws[f"{tl_col}{tl_row}"].border = KPI_BORDER

            # Ячейка значения карточки
            val_cell = ws[f"{tl_col}{tl_row + 1}"]
            val_cell.value = val
            val_cell.font = KPI_VALUE_FONT
            val_cell.fill = ZEBRA_FILL
            val_cell.border = KPI_BORDER
            val_cell.alignment = Alignment(vertical="center")

        # Таблица статистики по туроператорам
        start_row = 11
        ws[f"A{start_row}"] = "СТАТИСТИКА СБОРА ПО ТУРОПЕРАТОРАМ"
        ws[f"A{start_row}"].font = Font(name="Segoe UI", size=12, bold=True, color="1F497D")

        op_headers = ["Туроператор", "Роль", "Статус", "Собрано туров", "Доля в выборке"]
        for col_idx, h in enumerate(op_headers, start=1):
            cell = ws.cell(row=start_row + 1, column=col_idx, value=h)
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center")

        total_cnt = max(summary.total_offers_parsed, 1)
        cur_row = start_row + 2
        operator_names = list(summary.source_statuses) or list(summary.operators_offer_counts)
        for op_name in operator_names:
            count = summary.operators_offer_counts.get(op_name, 0)
            role_label = "Наниматель" if "Наниматель" in op_name or "Бонус" in op_name else "Конкурент"
            pct = count / total_cnt

            ws.cell(row=cur_row, column=1, value=op_name).font = BOLD_FONT
            ws.cell(row=cur_row, column=2, value=role_label).font = REGULAR_FONT
            ws.cell(row=cur_row, column=3, value=summary.source_statuses.get(op_name, "OK"))
            cnt_cell = ws.cell(row=cur_row, column=4, value=count)
            cnt_cell.font = REGULAR_FONT
            cnt_cell.number_format = "#,##0"
            cnt_cell.alignment = Alignment(horizontal="right")

            pct_cell = ws.cell(row=cur_row, column=5, value=pct)
            pct_cell.font = REGULAR_FONT
            pct_cell.number_format = "0.0%"
            pct_cell.alignment = Alignment(horizontal="right")

            for c in range(1, 6):
                ws.cell(row=cur_row, column=c).border = THIN_BORDER

            cur_row += 1

        # Топ-5 самых выгодных отелей Нанимателя
        cur_row += 2
        ws[f"A{cur_row}"] = "ТОП-5 САМЫХ ВЫГОДНЫХ ОТЕЛЕЙ НАНИМАТЕЛЯ"
        ws[f"A{cur_row}"].font = Font(name="Segoe UI", size=12, bold=True, color="276A3C")

        top_headers = ["Отель", "Номер", "Питание", "Лучший конкурент", "Выгода (USD)", "Выгода (%)"]
        for col_idx, h in enumerate(top_headers, start=1):
            cell = ws.cell(row=cur_row + 1, column=col_idx, value=h)
            cell.font = HEADER_FONT
            cell.fill = GREEN_FILL
            cell.font = GREEN_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="center", vertical="center")

        employer_wins = [c for c in comparisons if c.winner == ComparisonWinner.EMPLOYER_CHEAPER and c.difference_rub is not None]
        # difference_rub is negative when employer is cheaper (employer_price - competitor_price)
        top_5 = sorted(employer_wins, key=lambda x: x.difference_rub)[:5]

        cur_row += 2
        if not top_5:
            ws.cell(row=cur_row, column=1, value="Нет данных для топа").font = REGULAR_FONT
            cur_row += 1
        else:
            for c_idx, comp in enumerate(top_5):
                r_idx = cur_row + c_idx
                ws.cell(row=r_idx, column=1, value=comp.hotel_name).font = BOLD_FONT
                ws.cell(row=r_idx, column=2, value=comp.room_type_employer or "-").alignment = Alignment(horizontal="center")
                ws.cell(row=r_idx, column=3, value=comp.meal_type).alignment = Alignment(horizontal="center")
                ws.cell(row=r_idx, column=4, value=comp.competitor_best_operator or "-")
                
                diff_rub_cell = ws.cell(
                    row=r_idx,
                    column=5,
                    value=abs(comp.difference_rub) / criteria.usd_to_rub_rate,
                )
                diff_rub_cell.number_format = '#,##0.00 "USD"'
                diff_rub_cell.font = GREEN_FONT
                diff_rub_cell.alignment = Alignment(horizontal="right")
                
                pct_cell = ws.cell(row=r_idx, column=6, value=abs(comp.difference_percent) / 100.0)
                pct_cell.number_format = "0.0%"
                pct_cell.font = GREEN_FONT
                pct_cell.alignment = Alignment(horizontal="right")
                
                for c in range(1, 7):
                    ws.cell(row=r_idx, column=c).border = THIN_BORDER
                    
        self._auto_fit_columns(ws)

    def _build_comparison_sheet(
        self,
        wb: openpyxl.Workbook,
        comparisons: List[PriceComparisonRow],
        title: str = "⚖️ Сравнение цен",
        with_links: bool = False,
    ) -> None:
        """Построение вкладки 'Сравнение цен' с сопоставлением бок о бок и цветовой разметкой (Матричный B2B макет)."""
        ws = wb.create_sheet(title=title)
        ws.views.sheetView[0].showGridLines = True
        ws.freeze_panes = "F7"

        # Легенда
        ws["B1"] = "Our rates are higher of the best rate"
        ws["B1"].fill = RED_FILL
        ws["B1"].border = THIN_BORDER
        
        ws["B2"] = "Our rates are lower of the best rate"
        ws["B2"].fill = GREEN_FILL
        ws["B2"].border = THIN_BORDER
        
        ws["B3"] = "Our rates are equal the best rate"
        ws["B3"].fill = GREY_FILL
        ws["B3"].border = THIN_BORDER

        ws["E1"] = "Best price"
        ws["E1"].fill = YELLOW_FILL
        ws["E1"].border = THIN_BORDER

        # Извлекаем всех уникальных конкурентов из строк сопоставления
        competitor_names = set()
        for row in comparisons:
            competitor_names.update(row.competitors_all_offers.keys())
        competitor_names = sorted(list(competitor_names))
        
        # Строим заголовки
        # Строка 5: Группы (WE, TO1, TO2... и Разницы)
        if with_links:
            ws.merge_cells("B5:F5")
        else:
            ws.merge_cells("B5:E5")
        ws["B5"] = "WE"
        ws["B5"].font = BOLD_FONT
        ws["B5"].alignment = Alignment(horizontal="center")
        
        # Строка 6: Заголовки колонок
        headers_left = ["HOTEL", "ROOM", "MEAL", "DATE", "USD"]
        if with_links:
            headers_left.append("Link")
            
        for col_idx, h in enumerate(headers_left, start=1):
            cell = ws.cell(row=6, column=col_idx, value=h)
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        current_col = len(headers_left) + 1

        # Итоговые показатели размещаем рядом с базовой ценой, а не в самом
        # конце широкой матрицы операторов. Так они видны сразу при открытии.
        max_dif_col = current_col
        min_pct_col = current_col + 1
        max_pct_col = current_col + 2
        summary_headers = (
            (max_dif_col, "Max Diff USD"),
            (min_pct_col, "Min Diff %"),
            (max_pct_col, "Max Diff %"),
        )
        for col_idx, title_text in summary_headers:
            cell = ws.cell(row=6, column=col_idx, value=title_text)
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        current_col += 3

        # Визуальный отступ перед блоками конкурентов.
        ws.column_dimensions[get_column_letter(current_col)].width = 2
        current_col += 1
        
        # Записываем маппинг колонок конкурентов (где начинается их группа цен)
        comp_price_cols = {}
        for name in competitor_names:
            start_col = current_col
            
            ws.cell(row=5, column=current_col, value=name).font = BOLD_FONT
            ws.cell(row=5, column=current_col).alignment = Alignment(horizontal="center")
            # Если есть ссылки, объединяем ячейки наверху
            if with_links:
                ws.merge_cells(start_row=5, start_column=current_col, end_row=5, end_column=current_col+1)
                
            cell = ws.cell(row=6, column=current_col, value="2 ADL")
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            comp_price_cols[name] = current_col
            current_col += 1
            
            if with_links:
                cell_link = ws.cell(row=6, column=current_col, value="Link")
                cell_link.font = HEADER_FONT
                cell_link.fill = NAVY_HEADER_FILL
                cell_link.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                # Группируем колонку со ссылкой (чтобы можно было свернуть)
                ws.column_dimensions[get_column_letter(current_col)].outlineLevel = 1
                current_col += 1

        # Отступ между ценами и разницами
        ws.column_dimensions[get_column_letter(current_col)].width = 2
        current_col += 1

        diff_start_col = current_col
        comp_diff_cols = {}
        for name in competitor_names:
            ws.merge_cells(start_row=5, start_column=current_col, end_row=5, end_column=current_col+1)
            ws.cell(row=5, column=current_col, value=name).font = BOLD_FONT
            ws.cell(row=5, column=current_col).alignment = Alignment(horizontal="center")
            
            # Названия должны быть уникальными: Excel и LibreOffice иначе
            # некорректно применяют автофильтр к повторяющимся полям Dif_%.
            c_dif = ws.cell(row=6, column=current_col, value=f"{name} Dif_USD")
            c_dif.font = HEADER_FONT
            c_dif.fill = NAVY_HEADER_FILL
            c_dif.alignment = Alignment(horizontal="center", vertical="center")
            
            # Процентная разница для конкретного оператора.
            c_pct = ws.cell(row=6, column=current_col+1, value=f"{name} Dif_%")
            c_pct.font = HEADER_FONT
            c_pct.fill = NAVY_HEADER_FILL
            c_pct.alignment = Alignment(horizontal="center", vertical="center")
            
            comp_diff_cols[name] = current_col
            current_col += 2

        total_cols = current_col - 1

        # Заполнение строк
        for row_idx, row_data in enumerate(comparisons, start=7):
            fill_style = ZEBRA_FILL if row_idx % 2 != 0 else PatternFill(fill_type=None)
            
            # 1. HOTEL
            c1 = ws.cell(row=row_idx, column=1, value=row_data.hotel_name)
            c1.font = BOLD_FONT
            
            # 2. ROOM
            c2 = ws.cell(row=row_idx, column=2, value=row_data.room_type_employer or "-")
            
            # 3. MEAL
            c3 = ws.cell(row=row_idx, column=3, value=row_data.meal_type)
            c3.alignment = Alignment(horizontal="center")
            
            # 4. DATE
            c4 = ws.cell(row=row_idx, column=4, value=row_data.checkin_date.strftime("%d.%m.%Y"))
            c4.alignment = Alignment(horizontal="center")
            
            # 5. Цена нанимателя в USD
            c5 = ws.cell(row=row_idx, column=5)
            if row_data.employer_all_offers:
                emp_best_offer = min(row_data.employer_all_offers, key=lambda o: o.price_rub)
                emp_worst_offer = max(row_data.employer_all_offers, key=lambda o: o.price_rub)
                emp_price = emp_best_offer.price
                emp_max = emp_worst_offer.price
            else:
                emp_price = 0.0
                emp_max = 0.0
            
            if row_data.employer_offer:
                c5.value = emp_price
                c5.number_format = '#,##0.00 "USD"'
                c5.font = BOLD_FONT
            else:
                c5.value = "-"

            # 6. Ссылка Нанимателя (если включено)
            if with_links:
                c_link_emp = ws.cell(row=row_idx, column=6)
                if row_data.employer_offer and row_data.employer_offer.url:
                    self._set_hyperlink(c_link_emp, row_data.employer_offer.url)
                else:
                    c_link_emp.value = "-"
                    c_link_emp.alignment = Alignment(horizontal="center")

            # Установка цвета для цены нанимателя
            if row_data.winner == ComparisonWinner.EMPLOYER_CHEAPER:
                c5.fill = GREEN_FILL
            elif row_data.winner == ComparisonWinner.COMPETITOR_CHEAPER:
                c5.fill = RED_FILL
            elif row_data.winner == ComparisonWinner.EQUAL:
                c5.fill = GREY_FILL

            # Максимум среди показанных в таблице лучших цен операторов.
            # Итоговые Min/Max должны считаться по тому же видимому набору,
            # а не по скрытым дорогим тарифам внутри каждого оператора.
            global_comp_max = None
            competitor_diff_percentages = []

            # Заполнение цен конкурентов и разницы
            for name in competitor_names:
                p_col = comp_price_cols[name]
                c_price = ws.cell(row=row_idx, column=p_col)
                offers_list = row_data.competitors_all_offers.get(name, [])
                
                if offers_list:
                    # Лучшее предложение (по рублям, но выводим в оригинальной валюте)
                    best_offer = min(offers_list, key=lambda o: o.price_rub)
                    comp_price = best_offer.price

                    if global_comp_max is None or comp_price > global_comp_max:
                        global_comp_max = comp_price
                    
                    c_price.value = comp_price
                    c_price.number_format = '#,##0.00 "USD"'
                        
                    # Если это лучший оператор - красим желтым
                    if row_data.competitor_best_operator == name:
                        c_price.fill = YELLOW_FILL
                        c_price.font = BOLD_FONT
                        
                    if with_links:
                        c_link = ws.cell(row=row_idx, column=p_col+1)
                        if best_offer.url:
                            self._set_hyperlink(c_link, best_offer.url)
                        else:
                            c_link.value = "-"
                            
                    # Вычисление разницы
                    if emp_price > 0:
                        dif_val = comp_price - emp_price
                        dif_pct = (dif_val / emp_price) if emp_price > 0 else 0
                        competitor_diff_percentages.append(dif_pct)
                        
                        d_col = comp_diff_cols[name]
                        c_d_val = ws.cell(row=row_idx, column=d_col)
                        c_d_pct = ws.cell(row=row_idx, column=d_col+1)
                        
                        c_d_val.value = dif_val
                        c_d_val.number_format = '+#,##0.00;-#,##0.00;0.00'
                        c_d_pct.value = dif_pct
                        c_d_pct.number_format = '+0.0%;-0.0%;0.0%'
                            
                        # Раскраска разницы (зелёный = конкурент дороже нас, красный = конкурент дешевле)
                        if dif_val > 0:
                            c_d_val.fill = GREEN_FILL
                            c_d_pct.fill = GREEN_FILL
                        elif dif_val < 0:
                            c_d_val.fill = RED_FILL
                            c_d_pct.fill = RED_FILL
                        else:
                            c_d_val.fill = GREY_FILL
                            c_d_pct.fill = GREY_FILL
                else:
                    c_price.value = "-"
                    c_price.alignment = Alignment(horizontal="center")
                    if with_links:
                        ws.cell(row=row_idx, column=p_col+1, value="-").alignment = Alignment(horizontal="center")
                    
                    # Пустые разницы
                    d_col = comp_diff_cols[name]
                    ws.cell(row=row_idx, column=d_col, value="-").alignment = Alignment(horizontal="center")
                    ws.cell(row=row_idx, column=d_col+1, value="-").alignment = Alignment(horizontal="center")

            # Заполнение Max Dif и Max %
            c_max_dif_cell = ws.cell(row=row_idx, column=max_dif_col)
            c_min_pct_cell = ws.cell(row=row_idx, column=min_pct_col)
            c_max_pct_cell = ws.cell(row=row_idx, column=max_pct_col)

            # Чёрный шрифт на светлом фоне одинаково отображается в Excel,
            # LibreOffice, WPS и предпросмотрщиках Telegram. Полупрозрачный
            # чёрный фон с белым шрифтом некоторые просмотрщики игнорировали,
            # поэтому числовые значения визуально пропадали.
            visible_summary_fill = PatternFill(
                start_color="FFFFFF99", end_color="FFFFFF99", fill_type="solid"
            )
            visible_summary_font = Font(
                name="Segoe UI", size=10, bold=True, color="FF000000"
            )
            for summary_cell in (c_max_dif_cell, c_min_pct_cell, c_max_pct_cell):
                summary_cell.font = visible_summary_font
                summary_cell.fill = visible_summary_fill
                summary_cell.alignment = Alignment(horizontal="center")
            
            # Max Diff = максимальная из ВИДИМЫХ лучших цен операторов
            # минус показанная лучшая цена нанимателя.
            if global_comp_max is not None and emp_price > 0:
                max_dif_val = global_comp_max - emp_price
                c_max_dif_cell.value = max_dif_val
                c_max_dif_cell.number_format = '+#,##0.00;-#,##0.00;0.00'
            else:
                c_max_dif_cell.value = "-"
            
            # Числовые проценты в отдельных колонках — иначе Excel не умеет
            # ни сортировать, ни фильтровать по этому полю.
            if competitor_diff_percentages:
                c_min_pct_cell.value = min(competitor_diff_percentages)
                c_min_pct_cell.number_format = '+0.00%;-0.00%;0.00%'
                c_max_pct_cell.value = max(competitor_diff_percentages)
                c_max_pct_cell.number_format = '+0.00%;-0.00%;0.00%'
                for percentage_cell in (c_min_pct_cell, c_max_pct_cell):
                    if percentage_cell.value > 0:
                        percentage_cell.fill = GREEN_FILL
                    elif percentage_cell.value < 0:
                        percentage_cell.fill = RED_FILL
                    else:
                        percentage_cell.fill = GREY_FILL
            else:
                c_min_pct_cell.value = "-"
                c_max_pct_cell.value = "-"

            # Применение базовых стилей (бордеры, зебра)
            for c in range(1, total_cols + 1):
                cell_item = ws.cell(row=row_idx, column=c)
                cell_item.border = THIN_BORDER
                # Не перезаписываем цветные ячейки
                if cell_item.fill.fill_type is None and fill_style.fill_type:
                    cell_item.fill = fill_style

        # Excel Table даёт надёжные числовые фильтры для итоговых Min/Max Diff.
        # Обычный AutoFilter в широкой матрице с объединёнными шапками иногда
        # игнорируется Excel/LibreOffice для этих колонок.
        if comparisons:
            last_row = len(comparisons) + 6
            metrics_table = Table(
                displayName=f"MetricsFilter{len(wb.worksheets)}",
                ref=f"A6:{get_column_letter(max_pct_col)}{last_row}",
            )
            metrics_table.tableStyleInfo = TableStyleInfo(
                name="TableStyleMedium2",
                showFirstColumn=False,
                showLastColumn=False,
                showRowStripes=False,
                showColumnStripes=False,
            )
            ws.add_table(metrics_table)

        self._auto_fit_columns(ws)
        # Excel отображает #######, когда форматированная цена не помещается.
        # Строковое автоопределение не учитывает разделители тысяч и суффикс USD,
        # поэтому числовым колонкам задаём безопасную минимальную ширину.
        employer_price_letter = get_column_letter(5)
        ws.column_dimensions[employer_price_letter].width = max(
            ws.column_dimensions[employer_price_letter].width, 18
        )
        for price_col in comp_price_cols.values():
            letter = get_column_letter(price_col)
            ws.column_dimensions[letter].width = max(ws.column_dimensions[letter].width, 18)
        for diff_col in comp_diff_cols.values():
            diff_letter = get_column_letter(diff_col)
            pct_letter = get_column_letter(diff_col + 1)
            ws.column_dimensions[diff_letter].width = max(ws.column_dimensions[diff_letter].width, 18)
            ws.column_dimensions[pct_letter].width = max(ws.column_dimensions[pct_letter].width, 16)
        ws.column_dimensions[get_column_letter(max_dif_col)].width = 20
        ws.column_dimensions[get_column_letter(min_pct_col)].width = 18
        ws.column_dimensions[get_column_letter(max_pct_col)].width = 18

    def _build_offers_sheet(
        self,
        wb: openpyxl.Workbook,
        title: str,
        offers: List[TourOffer],
        with_links: bool = True,
    ) -> None:
        """Построение вкладки со списком предложений в виде плоской таблицы с автофильтром."""
        ws = wb.create_sheet(title=title)
        ws.views.sheetView[0].showGridLines = True
        ws.freeze_panes = "A2"

        headers = [
            "Туроператор",
            "Роль",
            "Отель",
            "★",
            "Курорт / Регион",
            "Заезд",
            "Ночей",
            "Питание",
            "Категория номера",
            "Программа / Тур",
            "Цена",
            "Ссылка",
            "Наличие мест",
            "Время парсинга",
        ]

        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = HEADER_FONT
            cell.fill = NAVY_HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center")

        row_idx = 2

        for offer in offers:
            fill_style = ZEBRA_FILL if row_idx % 2 == 0 else PatternFill(fill_type=None)
            role_str = "Наниматель" if offer.operator_role == OperatorRole.EMPLOYER else "Конкурент"

            ws.cell(row=row_idx, column=1, value=offer.operator_name).font = BOLD_FONT
            ws.cell(row=row_idx, column=2, value=role_str)
            ws.cell(row=row_idx, column=3, value=offer.hotel_name).font = BOLD_FONT
            ws.cell(row=row_idx, column=4, value=offer.hotel_stars or "-").alignment = Alignment(horizontal="center")
            ws.cell(row=row_idx, column=5, value=offer.hotel_resort or "-")
            ws.cell(row=row_idx, column=6, value=offer.checkin_date.strftime("%d.%m.%Y")).alignment = Alignment(horizontal="center")
            ws.cell(row=row_idx, column=7, value=offer.nights).alignment = Alignment(horizontal="center")
            ws.cell(row=row_idx, column=8, value=offer.meal_type).alignment = Alignment(horizontal="center")
            ws.cell(row=row_idx, column=9, value=offer.room_type)
            ws.cell(row=row_idx, column=10, value=offer.tour_name)

            p_cell = ws.cell(row=row_idx, column=11, value=offer.price)
            p_cell.number_format = f'#,##0.00 "{offer.currency}"'
            p_cell.font = BOLD_FONT

            link_cell = ws.cell(row=row_idx, column=12)
            if offer.url and with_links:
                self._set_hyperlink(link_cell, offer.url)
            else:
                link_cell.value = "-"
            link_cell.alignment = Alignment(horizontal="center")

            ws.cell(row=row_idx, column=13, value=offer.places_status or "-")
            ws.cell(row=row_idx, column=14, value=offer.parsed_at.strftime("%H:%M:%S")).alignment = Alignment(horizontal="center")

            for c in range(1, 15):
                cell_item = ws.cell(row=row_idx, column=c)
                cell_item.border = THIN_BORDER
                if fill_style.fill_type:
                    cell_item.fill = fill_style

            row_idx += 1

        # Автофильтр по всем колонкам
        if row_idx > 2:
            ws.auto_filter.ref = f"A1:N{row_idx - 1}"

        self._auto_fit_columns(ws)
        ws.column_dimensions["K"].width = max(ws.column_dimensions["K"].width, 18)

    @staticmethod
    def _set_hyperlink(cell, url: str) -> None:
        """Создаёт настоящий внешний hyperlink relationship вместо формулы Excel."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            cell.value = "-"
            return
        cell.value = "Открыть"
        cell.hyperlink = url
        cell.style = "Hyperlink"

    def _auto_fit_columns(self, ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
        """Динамическая автоподгонка ширины колонок по максимальной длине содержимого."""
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val_str = str(cell.value or "")
                if len(val_str) > max_len and len(val_str) < 40:
                    max_len = len(val_str)
            ws.column_dimensions[col_letter].width = max(max_len + 4, 12)
