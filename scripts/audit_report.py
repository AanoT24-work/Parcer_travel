"""Structural and arithmetic audit for a generated parser workbook."""
from __future__ import annotations

import argparse
import math
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from openpyxl import load_workbook

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


COMPARISON_SHEETS = ("⚖️ Сравнение цен", "🚨 Требует проверки")
EXPECTED_SAMO_PARAMS = {"FREIGHT": "0", "TRANSFER": "0", "FILTER": "0", "CURRENCY": "2"}
def _same(left: float, right: float) -> bool:
    return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=0.011)


def audit(path: Path, adults: int = 2, children: int = 0) -> list[str]:
    workbook = load_workbook(path, data_only=False)
    errors: list[str] = []
    comparison_stats: dict[str, tuple[int, float]] = {}

    forbidden = {"Сводка", "KPI", "📊 Сводка и KPI"}
    present_forbidden = forbidden.intersection(workbook.sheetnames)
    if present_forbidden:
        errors.append(f"forbidden sheets: {sorted(present_forbidden)}")

    for sheet_name in COMPARISON_SHEETS:
        if sheet_name not in workbook.sheetnames:
            continue
        sheet = workbook[sheet_name]
        headers = {sheet.cell(6, column).value: column for column in range(1, sheet.max_column + 1)}
        required = ("USD", "Max Diff USD", "Min Diff %", "Max Diff %")
        missing = [header for header in required if header not in headers]
        if missing:
            errors.append(f"{sheet_name}: missing headers {missing}")
            continue

        emp_col = headers["USD"]
        max_diff_col = headers["Max Diff USD"]
        min_pct_col = headers["Min Diff %"]
        max_pct_col = headers["Max Diff %"]
        price_cols = [
            column
            for column in range(max_pct_col + 2, sheet.max_column + 1)
            if sheet.cell(6, column).value == "2 ADL"
        ]

        for column in (max_diff_col, min_pct_col, max_pct_col):
            letter = sheet.cell(6, column).column_letter
            if sheet.cell(6, column).fill.fgColor.rgb not in {"001F497D", "FF1F497D"}:
                errors.append(f"{sheet_name}: summary header {letter} is not blue")
            if sheet.column_dimensions[letter].hidden:
                errors.append(f"{sheet_name}: summary column {letter} is hidden")
            if (sheet.column_dimensions[letter].width or 0) < 14:
                errors.append(f"{sheet_name}: summary column {letter} is too narrow")

        for row in range(7, sheet.max_row + 1):
            employer = sheet.cell(row, emp_col).value
            prices = [sheet.cell(row, column).value for column in price_cols]
            prices = [float(value) for value in prices if isinstance(value, (int, float))]
            if not isinstance(employer, (int, float)) or not prices:
                continue
            percentages = [(price - employer) / employer for price in prices]
            expected = (max(prices) - employer, min(percentages), max(percentages))
            actual = (
                sheet.cell(row, max_diff_col).value,
                sheet.cell(row, min_pct_col).value,
                sheet.cell(row, max_pct_col).value,
            )
            if any(not isinstance(value, (int, float)) for value in actual):
                errors.append(f"{sheet_name}!{row}: non-numeric summary values {actual}")
            elif any(not _same(left, right) for left, right in zip(actual, expected)):
                errors.append(f"{sheet_name}!{row}: got {actual}, expected {expected}")

        if sheet_name == "⚖️ Сравнение цен":
            for row in range(7, sheet.max_row + 1):
                for column in (min_pct_col,):
                    value = sheet.cell(row, column).value
                    if isinstance(value, (int, float)) and abs(value) > 0.5000001:
                        errors.append(f"{sheet_name}!{row}: unisolated difference above 50%")
        numeric_percentages = [
            abs(sheet.cell(row, max_pct_col).value)
            for row in range(7, sheet.max_row + 1)
            if isinstance(sheet.cell(row, max_pct_col).value, (int, float))
        ]
        comparison_stats[sheet_name] = (
            max(0, sheet.max_row - 6),
            max(numeric_percentages, default=0.0),
        )

    offers_name = next((name for name in workbook.sheetnames if "Все предложения" in name), None)
    if not offers_name:
        errors.append("all-offers sheet is missing")
        return errors

    offers = workbook[offers_name]
    headers = {offers.cell(1, column).value: column for column in range(1, offers.max_column + 1)}
    operator_col = headers.get("Туроператор", 1)
    date_col = headers.get("Заезд", 6)
    nights_col = headers.get("Ночей", 7)
    price_col = headers.get("Цена", 11)
    link_col = headers.get("Ссылка", 12)
    counts: Counter[str] = Counter()

    for row in range(2, offers.max_row + 1):
        operator = str(offers.cell(row, operator_col).value or "")
        counts[operator] += 1
        if not isinstance(offers.cell(row, price_col).value, (int, float)):
            errors.append(f"{offers_name}!{row}: price is not numeric")
        if "USD" not in offers.cell(row, price_col).number_format:
            errors.append(f"{offers_name}!{row}: price format is not USD")

        cell = offers.cell(row, link_col)
        url = cell.hyperlink.target if cell.hyperlink else None
        if not url or not url.startswith("http"):
            errors.append(f"{offers_name}!{row}: missing HTTP hyperlink")
            continue
        parsed = urlparse(url)
        row_date = str(offers.cell(row, date_col).value)
        row_nights = int(offers.cell(row, nights_col).value)
        if "panteon.ru" in parsed.netloc:
            query = parse_qs(parsed.fragment.lstrip("/"))
            expected = {
                "dates": row_date,
                "durations": str(row_nights + 1),
                "adultCount": str(adults),
                "currency": "USD",
            }
            for key, expected_value in expected.items():
                if query.get(key) != [expected_value]:
                    errors.append(f"{offers_name}!{row}: Panteon {key} must be {expected_value}")
            if not query.get("tours"):
                errors.append(f"{offers_name}!{row}: Panteon land-only tours are missing")
        else:
            query = parse_qs(parsed.query)
            compact_date = "".join(reversed(row_date.split(".")))
            expected_search = {
                "CHECKIN_BEG": compact_date,
                "CHECKIN_END": compact_date,
                "NIGHTS_FROM": str(row_nights),
                "NIGHTS_TILL": str(row_nights),
                "ADULT": str(adults),
                "CHILD": str(children),
            }
            for key, expected_value in (EXPECTED_SAMO_PARAMS | expected_search).items():
                if query.get(key) != [expected_value]:
                    errors.append(f"{offers_name}!{row}: {key} must be {expected_value}")

    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and "=====" in cell.value:
                    errors.append(f"{sheet.title}!{cell.coordinate}: contains =====")
                if cell.value == "Открыть" and not cell.hyperlink:
                    errors.append(f"{sheet.title}!{cell.coordinate}: displayed link has no hyperlink")

    print(f"Workbook: {path}")
    print(f"Sheets: {workbook.sheetnames}")
    print(f"Offer counts: {dict(counts)}")
    print(f"Comparison rows / max absolute Max Diff %: {comparison_stats}")
    print(f"Errors: {len(errors)}")
    for error in errors[:50]:
        print(f"- {error}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--adults", type=int, default=2)
    parser.add_argument("--children", type=int, default=0)
    args = parser.parse_args()
    return 1 if audit(args.workbook, adults=args.adults, children=args.children) else 0


if __name__ == "__main__":
    raise SystemExit(main())
