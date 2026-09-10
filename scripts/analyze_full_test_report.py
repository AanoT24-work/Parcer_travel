"""Print reproducible statistics for a generated comparison workbook."""

from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

import openpyxl


def main() -> None:
    path = Path(sys.argv[1])
    # Normal mode makes repeated cell access fast enough for the formatted sheets.
    wb = openpyxl.load_workbook(path, data_only=True)
    sheets = ("⚖️ Сравнение цен", "🚨 Требует проверки")
    operator_values: dict[str, list[float]] = {}
    rows: list[dict[str, object]] = []
    sheet_counts: dict[str, int] = {}

    for sheet_name in sheets:
        ws = wb[sheet_name]
        headers = {ws.cell(6, col).value: col for col in range(1, 11)}
        diff_columns: list[tuple[str, int]] = []
        for col in range(11, ws.max_column + 1):
            if ws.cell(6, col).value == "Dif_%":
                operator = ws.cell(5, col - 1).value
                diff_columns.append((operator, col))

        count = 0
        for row in range(7, ws.max_row + 1):
            hotel = ws.cell(row, 1).value
            if not hotel:
                continue
            count += 1
            min_diff_raw = ws.cell(row, headers["Min Diff %"]).value
            min_diff = float(min_diff_raw) * 100 if isinstance(min_diff_raw, (int, float)) else None
            item = {
                "sheet": sheet_name,
                "row": row,
                "hotel": hotel,
                "room": ws.cell(row, 2).value,
                "meal": ws.cell(row, 3).value,
                "employer_usd": ws.cell(row, 6).value,
                "min_diff_pct": min_diff,
                "min_operator": None,
            }
            row_operator_values: dict[str, float] = {}
            for operator, col in diff_columns:
                value = ws.cell(row, col).value
                if isinstance(value, (int, float)):
                    pct = float(value) * 100
                    operator_values.setdefault(operator, []).append(pct)
                    row_operator_values[operator] = pct
            if row_operator_values:
                item["min_operator"] = min(row_operator_values, key=row_operator_values.get)
            rows.append(item)
        sheet_counts[sheet_name] = count

    def describe(values: list[float]) -> dict[str, float | int]:
        absolute = [abs(v) for v in values]
        return {
            "matches": len(values),
            "median_abs_pct": round(statistics.median(absolute), 2),
            "mean_abs_pct": round(statistics.mean(absolute), 2),
            "abs_ge_15": sum(v >= 15 for v in absolute),
            "abs_ge_40": sum(v >= 40 for v in absolute),
            "abs_gt_50": sum(v > 50 for v in absolute),
            "competitor_higher": sum(v > 0 for v in values),
            "competitor_lower": sum(v < 0 for v in values),
        }

    min_rows = [r for r in rows if isinstance(r["min_diff_pct"], float)]
    outliers = [r for r in min_rows if abs(r["min_diff_pct"]) >= 15]
    review = [r for r in rows if r["sheet"] == "🚨 Требует проверки"]
    normal = [r for r in rows if r["sheet"] == "⚖️ Сравнение цен"]
    result = {
        "workbook": str(path),
        "sheet_rows": sheet_counts,
        "matched_rows": len(min_rows),
        "min_diff_abs_ge_15": len(outliers),
        "min_diff_abs_ge_40": sum(abs(r["min_diff_pct"]) >= 40 for r in min_rows),
        "min_diff_abs_gt_50": sum(abs(r["min_diff_pct"]) > 50 for r in min_rows),
        "min_diff_ge_15": sum(r["min_diff_pct"] >= 15 for r in min_rows),
        "min_diff_le_minus_15": sum(r["min_diff_pct"] <= -15 for r in min_rows),
        "outliers_by_min_operator": Counter(r["min_operator"] for r in outliers).most_common(),
        "review_rule_ok": all(
            isinstance(r["min_diff_pct"], float) and abs(r["min_diff_pct"]) > 50
            for r in review
        ) and all(
            not isinstance(r["min_diff_pct"], float) or abs(r["min_diff_pct"]) <= 50
            for r in normal
        ),
        "operators": {name: describe(values) for name, values in operator_values.items()},
        "top_outlier_hotels": Counter(r["hotel"] for r in outliers).most_common(15),
        "largest_min_diff_rows": sorted(
            min_rows, key=lambda r: abs(r["min_diff_pct"]), reverse=True
        )[:15],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
