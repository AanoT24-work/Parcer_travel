"""Add the reliable Min/Max Diff filter table to an existing report."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo


def main() -> None:
    source = Path(sys.argv[1])
    target = Path(sys.argv[2])
    workbook = openpyxl.load_workbook(source)

    worksheet = workbook["⚖️ Сравнение цен"]
    min_diff_column = 9
    review_rows = 0
    if "🚨 Требует проверки" in workbook.sheetnames:
        review_sheet = workbook["🚨 Требует проверки"]
        review_rows = sum(1 for row in review_sheet.iter_rows(min_row=7, values_only=True) if row[0])

    retained_hyperlinks = []
    excluded_rows = 0
    for row in range(7, worksheet.max_row + 1):
        value = worksheet.cell(row=row, column=min_diff_column).value
        if isinstance(value, (int, float)) and abs(value) > 0.28:
            excluded_rows += 1
        else:
            retained_hyperlinks.append({
                column: cell.hyperlink.target
                for column in range(1, worksheet.max_column + 1)
                if (cell := worksheet.cell(row=row, column=column)).hyperlink
            })

    for row in range(worksheet.max_row, 6, -1):
        value = worksheet.cell(row=row, column=min_diff_column).value
        if isinstance(value, (int, float)) and abs(value) > 0.28:
            worksheet.delete_rows(row)

    # openpyxl does not move hyperlinks when rows are deleted. Restore them
    # against their new row positions so the report remains auditable.
    for row, hyperlinks in enumerate(retained_hyperlinks, start=7):
        for column, target_url in hyperlinks.items():
            worksheet.cell(row=row, column=column).hyperlink = target_url

    if "🚨 Требует проверки" in workbook.sheetnames:
        del workbook["🚨 Требует проверки"]

    for index, worksheet in enumerate((worksheet,), start=1):
        for name in list(worksheet.tables):
            del worksheet.tables[name]
        worksheet.auto_filter.ref = None
        last_row = worksheet.max_row
        table = Table(
            displayName=f"MetricsFilter{index}",
            ref=f"A6:J{last_row}",
        )
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=False,
            showColumnStripes=False,
        )
        worksheet.add_table(table)

    if "📊 Сводка" in workbook.sheetnames:
        del workbook["📊 Сводка"]
    summary = workbook.create_sheet("📊 Сводка", 0)
    summary["A1"] = "СВОДКА СРАВНЕНИЯ ЦЕН"
    summary["A1"].font = Font(name="Segoe UI", size=16, bold=True, color="1F497D")
    summary_rows = (
        ("Строк показано в сравнении", sum(1 for row in worksheet.iter_rows(min_row=7, values_only=True) if row[0])),
        ("Предложений всего", workbook["📋 Все предложения"].max_row - 1),
    )
    for row, (label, value) in enumerate(summary_rows, start=4):
        summary.cell(row=row, column=1, value=label).font = Font(bold=True)
        summary.cell(row=row, column=2, value=value)
    summary.cell(row=9, column=1, value="Источник").font = Font(bold=True, color="FFFFFF")
    summary.cell(row=9, column=2, value="Предложений").font = Font(bold=True, color="FFFFFF")
    for cell in (summary.cell(row=9, column=1), summary.cell(row=9, column=2)):
        cell.fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    source_sheet = workbook["📋 Все предложения"]
    counts = Counter(row[0] for row in source_sheet.iter_rows(min_row=2, values_only=True) if row[0])
    for row, (operator, count) in enumerate(sorted(counts.items()), start=10):
        summary.cell(row=row, column=1, value=operator)
        summary.cell(row=row, column=2, value=count)
    summary.column_dimensions["A"].width = 42
    summary.column_dimensions["B"].width = 28

    workbook.save(target)
    print(target)


if __name__ == "__main__":
    main()
