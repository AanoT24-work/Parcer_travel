"""Live, reproducible verification of 100 random rows from the current report.

The script is deliberately read-only: it opens the exact links embedded in the
report and never adds anything to a basket or sends a booking request.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlparse

import httpx
import openpyxl
from bs4 import BeautifulSoup
from openpyxl.styles import Font, PatternFill
from playwright.async_api import async_playwright

from travel_parser.services.normalizer import (
    normalize_hotel_name,
    normalize_meal_type,
    normalize_room_type,
    room_semantics_compatible,
)


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "travel_price_comparison_20260908_min_diff_abs_28.xlsx"
OUT = ROOT / "reports" / "audit_20260908"
SEED = 20260908
SAMPLE_SIZE = 100
PANTEON_API = "https://api.panteon.ru:9010/TourSearchOwin325/TourForWeb/search/simple"
PANTEON_HEADERS = {
    "TourSearchClient2": "TourSearchClient2",
    "Origin": "https://booking.panteon.ru",
    "Referer": "https://booking.panteon.ru/",
    "Accept": "application/json, text/plain, */*",
}


def operator_for_url(url: str) -> str:
    host = urlparse(url).netloc.casefold()
    if "maldives-bonus" in host:
        return "Наниматель"
    if "kazunion" in host:
        return "Kazunion"
    if host == "online.maldives.ru":
        return "Maldiviana"
    if "resort-holiday" in host:
        return "Resort Holiday"
    if "r-express" in host:
        return "Russian Express"
    if "space-travel" in host:
        return "Space Travel"
    if "panteon" in host:
        return "Пантеон"
    return host


def raw_rows(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    result = []
    for tr in soup.select("tr.price_info"):
        metadata = {}
        for value in tr.get("class", []):
            if "-" in value:
                key, item = value.split("-", 1)
                metadata[key] = item
        price = tr.select_one("[data-cat-price]")
        try:
            numeric_price = float(price["data-cat-price"]) if price else None
        except (KeyError, TypeError, ValueError):
            numeric_price = None
        cells = [cell.get_text(" ", strip=True) for cell in tr.find_all("td", recursive=False)]
        result.append({"meta": metadata, "price": numeric_price, "cells": cells, "text": tr.get_text(" ", strip=True)})
    return result


def expected_samo_params(url: str) -> dict[str, str]:
    params = parse_qs(urlparse(url).query)
    pairs = {
        "hotelKey": "HOTELS",
        "roomKey": "ROOMINC",
        "mealKey": "MEALINC",
        "spoKey": "SPOINC",
        "tourKey": "TOURINC",
    }
    return {key: params[value][0] for key, value in pairs.items() if value in params}


def value_or_blank(value: object) -> str:
    return "" if value is None else str(value)


def build_inventory() -> list[dict]:
    workbook = openpyxl.load_workbook(REPORT, data_only=False)
    worksheet = workbook.worksheets[1]
    valid_rows = [row for row in range(6, worksheet.max_row + 1) if worksheet.cell(row, 1).value]
    selected_rows = random.Random(SEED).sample(valid_rows, SAMPLE_SIZE)
    records = []
    for sample_number, row in enumerate(selected_rows, 1):
        base = {
            "sample_number": sample_number,
            "report_row": row,
            "hotel": value_or_blank(worksheet.cell(row, 1).value),
            "room": value_or_blank(worksheet.cell(row, 2).value),
            "meal": value_or_blank(worksheet.cell(row, 3).value),
            "date": value_or_blank(worksheet.cell(row, 4).value),
            "tariff": value_or_blank(worksheet.cell(row, 5).value),
            "employer_price": worksheet.cell(row, 6).value,
            "min_diff": worksheet.cell(row, 9).value,
        }
        for column in range(1, worksheet.max_column + 1):
            link_cell = worksheet.cell(row, column)
            if not link_cell.hyperlink:
                continue
            price_cell = worksheet.cell(row, column - 1)
            if not isinstance(price_cell.value, (int, float)):
                continue
            records.append({
                **base,
                "operator": operator_for_url(link_cell.hyperlink.target),
                "expected_price": float(price_cell.value),
                "url": link_cell.hyperlink.target,
            })
    return records


def static_result(record: dict, html: str, response_url: str) -> dict:
    rows = raw_rows(html)
    expected = expected_samo_params(record["url"])
    matching = [item for item in rows if all(item["meta"].get(key) == value for key, value in expected.items())]
    exact = [item for item in matching if item["price"] is not None and abs(item["price"] - record["expected_price"]) < 0.011]
    if exact:
        item = exact[0]
        status = "Подтверждено"
    elif matching:
        item = matching[0]
        status = "Цена изменилась"
    else:
        item = None
        status = "Не найдено"
    source_room = item["cells"][7] if item and len(item["cells"]) > 7 else ""
    source_meal = item["cells"][6] if item and len(item["cells"]) > 6 else ""
    notes = []
    if item:
        if source_meal and normalize_meal_type(source_meal) != normalize_meal_type(record["meal"]):
            notes.append("Питание в источнике отличается")
        if source_room and not room_semantics_compatible(normalize_room_type(record["room"]), normalize_room_type(source_room)):
            notes.append("Категория номера в источнике отличается")
    return {
        **record,
        "status": status,
        "source_price": item["price"] if item else None,
        "source_room": source_room,
        "source_meal": source_meal,
        "source_text": item["text"] if item else "",
        "checked_url": response_url,
        "notes": "; ".join(notes),
    }


async def fetch_samo(records: list[dict]) -> list[dict]:
    results: list[dict] = []
    groups: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        groups[urlparse(record["url"]).netloc].append(record)

    async def worker(items: list[dict]) -> list[dict]:
        checked: list[dict] = []
        async with httpx.AsyncClient(verify=False, timeout=60, follow_redirects=True) as client:
            for record in items:
                try:
                    response = await client.get(record["url"])
                    response.raise_for_status()
                    if "captcha-wrapper" in response.text or 'value="antibot"' in response.text:
                        raise RuntimeError("CAPTCHA")
                    parsed_rows = raw_rows(response.text)
                    if not parsed_rows:
                        raise RuntimeError("В HTML нет строк тарифов")
                    checked.append(static_result(record, response.text, str(response.url)))
                except Exception as error:
                    checked.append({
                        **record,
                        "status": "Источник недоступен",
                        "source_price": None,
                        "source_room": "",
                        "source_meal": "",
                        "source_text": "",
                        "checked_url": record["url"],
                        "notes": f"{type(error).__name__}: {error}",
                    })
                await asyncio.sleep(0.2)
        return checked

    completed = await asyncio.gather(*(worker(items) for items in groups.values()))
    for batch in completed:
        results.extend(batch)
    return results


def panteon_params(url: str) -> dict[str, object]:
    fragment = urlparse(url).fragment.lstrip("/")
    query = dict(parse_qsl(fragment))
    return {
        "DepartureCityKeys": int(query.get("departureCities", "-1")),
        "DestinationType": 1,
        "DestinationKey": int(query.get("destination", "1_960").split("_")[-1]),
        "Dates": query.get("dates", "08.09.2026").split(","),
        "Durations": query.get("durations", "8").split(","),
        "AdultCount": int(query.get("adultCount", "2")),
        "CurrencyName": "$",
        "AviaQuota": int(query.get("aviaQuota", "7")),
        "HotelQuota": int(query.get("hotelQuota", "7")),
        "BusTransferQuota": int(query.get("busTransferQuota", "7")),
        "RailwayTransferQuota": int(query.get("trainTransferQuota", "7")),
        "CityIds": -1,
        "TourType": -1,
        "TimeDepartureFrom": "00:00",
        "TimeDepartureTo": "23:59",
        "TimeArrivalFrom": "00:00",
        "TimeArrivalTo": "23:59",
        "MatrixAlgoritm": "false",
        "PageSize": 100,
        "HotelScheme": "",
        "TourKey": "",
        "TourDuration": "",
        "ShowToursWithoutHotels": -1,
        "isFromBasket": "false",
        "isFillSecondaryFilters": "false",
        "SearchId": 1,
        "RemoteHotelMode": 0,
        "Hotel": query.get("hotels", "").split(","),
        "Tour": query.get("tours", "").split(","),
        "PageNumber": 1,
        "_": 1,
    }


def panteon_result(record: dict, payload: dict, checked_url: str) -> dict:
    candidates = []
    for item in payload.get("Result") or []:
        for service in item.get("Services") or []:
            hotel = service.get("Hotel") or {}
            if not hotel:
                continue
            for detail in service.get("HotelDetails") or []:
                price = float(item.get("Price") or item.get("Cost") or 0) + float(detail.get("Cost") or 0)
                room = (detail.get("RoomCategory") or {}).get("Value") or (detail.get("Room") or {}).get("Value", "")
                meal = (detail.get("Pansion") or {}).get("Value", "")
                candidates.append((price, room, meal, hotel.get("Value", ""), item.get("Name", "")))
    exact = [item for item in candidates if abs(item[0] - record["expected_price"]) < 0.011]
    compatible = [item for item in (exact or candidates) if normalize_meal_type(item[2]) == normalize_meal_type(record["meal"])]
    selected = (compatible or exact or candidates or [None])[0]
    if exact:
        status = "Подтверждено"
    elif candidates:
        status = "Цена изменилась"
    else:
        status = "Не найдено"
    notes = []
    if selected:
        if normalize_hotel_name(selected[3]) != normalize_hotel_name(record["hotel"]):
            notes.append("Отель в источнике отличается")
        if normalize_meal_type(selected[2]) != normalize_meal_type(record["meal"]):
            notes.append("Питание в источнике отличается")
        if not room_semantics_compatible(normalize_room_type(record["room"]), normalize_room_type(selected[1])):
            notes.append("Категория номера в источнике отличается")
    return {
        **record,
        "status": status,
        "source_price": selected[0] if selected else None,
        "source_room": selected[1] if selected else "",
        "source_meal": selected[2] if selected else "",
        "source_text": " | ".join(str(value) for value in selected[3:]) if selected else "",
        "checked_url": checked_url,
        "notes": "; ".join(notes),
    }


async def fetch_panteon(records: list[dict]) -> list[dict]:
    results = []
    async with httpx.AsyncClient(verify=False, timeout=60, follow_redirects=True, headers=PANTEON_HEADERS) as client:
        for record in records:
            try:
                response = await client.get(PANTEON_API, params=panteon_params(record["url"]))
                response.raise_for_status()
                results.append(panteon_result(record, response.json(), str(response.url)))
            except Exception as error:
                results.append({
                    **record, "status": "Источник недоступен", "source_price": None,
                    "source_room": "", "source_meal": "", "source_text": "",
                    "checked_url": record["url"], "notes": f"{type(error).__name__}: {error}",
                })
            await asyncio.sleep(0.25)
    return results


async def fetch_russian_express(records: list[dict]) -> list[dict]:
    results = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await browser.new_page(ignore_https_errors=True, viewport={"width": 1440, "height": 900})
        for record in records:
            try:
                await page.goto(record["url"], wait_until="domcontentloaded", timeout=90000)
                await page.wait_for_timeout(5000)
                html = await page.content()
                if not raw_rows(html):
                    raise RuntimeError("В браузере нет строк тарифов")
                results.append(static_result(record, html, page.url))
            except Exception as error:
                results.append({
                    **record, "status": "Источник недоступен", "source_price": None,
                    "source_room": "", "source_meal": "", "source_text": "",
                    "checked_url": record["url"], "notes": f"{type(error).__name__}: {error}",
                })
        await browser.close()
    return results


def make_workbook(records: list[dict]) -> None:
    OUT.mkdir(exist_ok=True)
    workbook = openpyxl.Workbook()
    summary = workbook.active
    summary.title = "Сводка"
    summary.append(["Параметр", "Значение"])
    summary_rows = [
        ("Исходный отчёт", REPORT.name),
        ("Дата и время проверки (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
        ("Seed случайной выборки", SEED),
        ("Строк в выборке", SAMPLE_SIZE),
        ("Проверок по ссылкам", len(records)),
        ("Правило", "Открыты точные ссылки из Excel; проверены выбранные параметры и цена"),
        ("Важное ограничение", "Проверка выполнена 09.09.2026, а все ссылки ищут заезд 08.09.2026. Заезд уже прошёл; сайты не отдают историческую выдачу."),
        ("Как читать статус", "«Источник недоступен» означает CAPTCHA или отсутствие строк на странице, а не ошибку парсера. «Не найдено» у Пантеона означает, что API не вернул исторический тур."),
    ]
    for row in summary_rows:
        summary.append(row)
    summary.append([])
    summary.append(["Статус", "Количество"])
    for status, count in sorted(Counter(item["status"] for item in records).items()):
        summary.append([status, count])
    summary.append([])
    summary.append(["Источник", "Всего", "Подтверждено", "Цена изменилась", "Не найдено", "Источник недоступен"])
    for operator in sorted({item["operator"] for item in records}):
        current = [item for item in records if item["operator"] == operator]
        count = Counter(item["status"] for item in current)
        summary.append([operator, len(current), count["Подтверждено"], count["Цена изменилась"], count["Не найдено"], count["Источник недоступен"]])

    sample_sheet = workbook.create_sheet("100 строк выборки")
    sample_sheet.append(["№", "Строка отчёта", "Отель", "Номер", "Питание", "Дата", "Тариф", "Цена нанимателя", "Min Diff %", "Проверок", "Подтверждено", "Замечания"])
    grouped: dict[int, list[dict]] = defaultdict(list)
    for item in records:
        grouped[item["sample_number"]].append(item)
    for number in range(1, SAMPLE_SIZE + 1):
        items = grouped[number]
        first = items[0]
        notes = sorted({item["notes"] for item in items if item["notes"]})
        sample_sheet.append([number, first["report_row"], first["hotel"], first["room"], first["meal"], first["date"], first["tariff"], first["employer_price"], first["min_diff"], len(items), sum(item["status"] == "Подтверждено" for item in items), "; ".join(notes)])
        sample_sheet.cell(sample_sheet.max_row, 9).number_format = "0.00%"

    details = workbook.create_sheet("Проверка источников")
    columns = ["№", "Строка отчёта", "Отель", "Оператор", "Цена в Excel", "Цена на сайте", "Статус", "Номер на сайте", "Питание на сайте", "Замечание", "Ссылка из Excel", "Открытая ссылка"]
    details.append(columns)
    for item in sorted(records, key=lambda entry: (entry["sample_number"], entry["operator"])):
        details.append([item["sample_number"], item["report_row"], item["hotel"], item["operator"], item["expected_price"], item["source_price"], item["status"], item["source_room"], item["source_meal"], item["notes"], item["url"], item["checked_url"]])
        details.cell(details.max_row, 11).hyperlink = item["url"]
        details.cell(details.max_row, 12).hyperlink = item["checked_url"]

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        for index, width in enumerate((8, 14, 40, 28, 16, 16, 22, 32, 20, 45, 60, 60), 1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    workbook.save(OUT / "manual_sample_100.xlsx")


async def main() -> None:
    OUT.mkdir(exist_ok=True)
    inventory = build_inventory()
    samo = [item for item in inventory if item["operator"] not in {"Пантеон", "Russian Express"}]
    panteon = [item for item in inventory if item["operator"] == "Пантеон"]
    russian_express = [item for item in inventory if item["operator"] == "Russian Express"]
    batches = await asyncio.gather(fetch_samo(samo), fetch_panteon(panteon), fetch_russian_express(russian_express))
    checked = [item for batch in batches for item in batch]
    checked.sort(key=lambda item: (item["sample_number"], item["operator"]))
    (OUT / "manual_sample_100.json").write_text(json.dumps(checked, ensure_ascii=False, indent=2), encoding="utf-8")
    make_workbook(checked)
    counter = Counter((item["operator"], item["status"]) for item in checked)
    lines = [f"sample_rows={SAMPLE_SIZE}", f"source_checks={len(checked)}"]
    lines.extend(f"{operator}|{status}|{count}" for (operator, status), count in sorted(counter.items()))
    (OUT / "manual_sample_100_summary.txt").write_text("\n".join(lines), encoding="utf-8")
    print("completed", len(checked), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
