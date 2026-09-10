"""Живая сверка негруппированной выдачи Ellaidhoo с итоговым Excel."""
import asyncio
from collections import Counter
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from travel_parser.config import get_config
from travel_parser.domain.enums import Currency
from travel_parser.engines.registry import EngineRegistry
from travel_parser.services.comparator import TourPriceComparator
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.utils.currency import get_cbr_rate
from travel_parser.utils.http_client import ResilientHttpClient


HOTEL_IDS = {
    "maldives_bonus": "75",
    "maldiviana": "132",
    "russian_express": "3493",
    "resort_holiday": "51",
    "space_travel": "1403",
    "kazunion": "7368",
}


async def main() -> int:
    config = get_config()
    usd_rate = get_cbr_rate("USD", fallback=config.usd_to_rub_rate)
    criteria = config.default_criteria.model_copy(
        update={
            "checkin_date_from": date(2026, 9, 6),
            "checkin_date_to": date(2026, 9, 6),
            "nights_from": 7,
            "nights_to": 7,
            "adults": 2,
            "children": 0,
            "currency": Currency.USD,
            "hotel_name_filter": "Ellaidhoo Maldives by Cinnamon 4*",
            "usd_to_rub_rate": usd_rate,
            "max_pages": 100,
        }
    )
    client = ResilientHttpClient(timeout=120, max_retries=2, verify_ssl=config.verify_ssl)
    registry = EngineRegistry(http_client=client)
    registry.initialize_from_configs(config.operators)
    engines = registry.get_all_engines()
    semaphore = asyncio.Semaphore(config.max_concurrency)

    async def fetch(engine):
        extra = {"HOTELS": HOTEL_IDS[engine.operator_id]} if engine.operator_id in HOTEL_IDS else {}
        source_criteria = criteria.model_copy(update={"extra_params": extra})
        async with semaphore:
            try:
                offers = await engine.search(source_criteria)
                return engine, offers, None
            except Exception as exc:
                return engine, [], str(exc)

    try:
        results = await asyncio.gather(*(fetch(engine) for engine in engines))
        offers = []
        statuses = {}
        site_counts = {}
        for engine, batch, error in results:
            site_counts[engine.operator_name] = len(batch)
            if error:
                statuses[engine.operator_name] = f"ОШИБКА: {error}"
            else:
                statuses[engine.operator_name] = f"OK: {len(batch)} предложений"
                offers.extend(batch)
            print(f"SITE  {engine.operator_name}: {len(batch)}" + (f" | {error}" if error else ""))

        comparisons, summary = TourPriceComparator().compare(offers)
        summary.source_statuses = statuses
        summary.usd_to_rub_rate = usd_rate
        output = ExcelReportExporter(config.reports_dir).export_report(
            criteria=criteria,
            summary=summary,
            comparisons=comparisons,
            all_offers=offers,
            filename="ellaidhoo_ungrouped_audit.xlsx",
            with_links=True,
        )

        workbook = load_workbook(output, read_only=True, data_only=False)
        sheet = workbook["📋 Все предложения"]
        excel_counts = Counter(
            row[0] for row in sheet.iter_rows(min_row=2, values_only=True) if row[0]
        )
        print(f"REPORT {Path(output).resolve()}")
        mismatch = False
        for name, site_count in site_counts.items():
            excel_count = excel_counts.get(name, 0)
            ok = site_count == excel_count
            mismatch |= not ok
            print(f"CHECK {name}: site={site_count}, excel={excel_count}, match={ok}")
        return 1 if mismatch else 0
    finally:
        for engine in engines:
            close = getattr(engine, "close", None)
            if close:
                await close()
        await client.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
