"""Быстрая read-only проверка первого экрана каждого настроенного источника."""
import argparse
import asyncio
import sys
from datetime import date, datetime, timedelta

from travel_parser.config import get_config
from travel_parser.domain.enums import EngineType
from travel_parser.engines.panteon_engine import PanteonCanaryEngine
from travel_parser.engines.playwright_engine import PlaywrightSamoEngine
from travel_parser.engines.samo_engine import PRICE_RANGE_TOP, SamoTourEngine
from travel_parser.services.validator import offer_matches_criteria
from travel_parser.utils.http_client import ResilientHttpClient

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def parse_date(value: str) -> date:
    for pattern in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    raise ValueError(value)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="Дата заезда ДД.ММ.ГГГГ")
    parser.add_argument("--date-end", help="Конец диапазона ДД.ММ.ГГГГ")
    parser.add_argument("--nights", type=int, default=7)
    parser.add_argument("--hotel", help="Фильтр по названию отеля")
    parser.add_argument("--operator", help="Проверить только один id оператора")
    parser.add_argument("--browser", action="store_true", help="Выполнить и браузерный поиск")
    args = parser.parse_args()
    checkin = parse_date(args.date) if args.date else date.today() + timedelta(days=27)
    checkin_end = parse_date(args.date_end) if args.date_end else checkin
    config = get_config()
    criteria = config.default_criteria.model_copy(
        update={
            "checkin_date_from": checkin,
            "checkin_date_to": checkin_end,
            "nights_from": args.nights,
            "nights_to": args.nights,
            "max_pages": 1,
            "hotel_name_filter": args.hotel,
        }
    )
    client = ResilientHttpClient(timeout=45, max_retries=1, verify_ssl=config.verify_ssl)
    failures = 0
    try:
        for operator in config.operators:
            if not operator.enabled:
                continue
            if args.operator and operator.id != args.operator:
                continue
            try:
                if operator.engine_type == EngineType.SAMO:
                    engine = SamoTourEngine(operator, client)
                    if args.hotel:
                        offers = await engine.search(criteria)
                    else:
                        params = engine.build_query_params(criteria)
                        params.update(COSTMIN="0", COSTMAX=str(PRICE_RANGE_TOP), PRICEPAGE="1")
                        response = await client.fetch_get(operator.base_url, params=params, timeout=operator.timeout_sec)
                        if response.status_code != 200:
                            raise RuntimeError(f"HTTP {response.status_code}")
                        if "captcha-wrapper" in response.text or 'value="antibot"' in response.text:
                            raise RuntimeError("CAPTCHA: нужен интерактивный локальный запуск")
                        offers = engine.parse_html_results(response.text, criteria, str(response.url))
                elif operator.engine_type == EngineType.PANTEON_CANARY:
                    offers = await PanteonCanaryEngine(operator, client).search(criteria)
                elif operator.engine_type == EngineType.PLAYWRIGHT_SAMO and args.browser:
                    browser_engine = PlaywrightSamoEngine(operator, client)
                    try:
                        offers = await browser_engine.search(criteria)
                    finally:
                        await browser_engine.close()
                else:
                    healthy = await client.fetch_get(operator.base_url, timeout=operator.timeout_sec)
                    if healthy.status_code != 200:
                        raise RuntimeError(f"HTTP {healthy.status_code}")
                    print(f"OK   {operator.id}: браузерный endpoint доступен")
                    continue
                invalid = [offer for offer in offers if not offer_matches_criteria(offer, criteria)]
                non_usd = [offer for offer in offers if offer.currency != "USD"]
                if not offers or invalid or non_usd:
                    raise RuntimeError(
                        f"offers={len(offers)}, invalid={len(invalid)}, non_usd={len(non_usd)}"
                    )
                prices = [offer.price for offer in offers]
                print(
                    f"OK   {operator.id}: {len(offers)} предложений, "
                    f"USD {min(prices):.2f}-{max(prices):.2f}"
                )
            except Exception as exc:
                failures += 1
                print(f"FAIL {operator.id}: {exc}")
    finally:
        await client.close()
    return failures


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
