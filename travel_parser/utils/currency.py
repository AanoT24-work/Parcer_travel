"""Получение курса ЦБ РФ с суточным кэшем и резервным источником."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree

import httpx

from travel_parser.utils.logger import logger

CBR_JSON_URL = "https://www.cbr-xml-daily.ru/daily_json.js"
CBR_XML_URL = "https://www.cbr.ru/scripts/XML_daily.asp"

CACHE_PATH = Path(".cache/cbr_rates.json")
REQUEST_TIMEOUT = 15.0

MIN_PLAUSIBLE_RATE = 10.0
MAX_PLAUSIBLE_RATE = 1000.0


class CbrRateError(Exception):
    """Не удалось получить курс ни из одного источника."""


def _validate(rate: float, source: str) -> float:
    if not (MIN_PLAUSIBLE_RATE < rate < MAX_PLAUSIBLE_RATE):
        raise CbrRateError(f"{source} вернул неправдоподобный курс: {rate}")
    return round(float(rate), 4)


def _read_cache(currency: str) -> Optional[float]:
    """Курс из кэша, если он получен сегодня."""
    if not CACHE_PATH.exists():
        return None
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as err:
        logger.debug(f"Кэш курсов нечитаем ({err}), игнорирую")
        return None

    if data.get("date") != date.today().isoformat():
        return None
    rate = data.get("rates", {}).get(currency)
    return float(rate) if rate else None


def _write_cache(currency: str, rate: float) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {"date": date.today().isoformat(), "rates": {}}
        if CACHE_PATH.exists():
            try:
                existing = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
                if existing.get("date") == payload["date"]:
                    payload["rates"] = existing.get("rates", {})
            except (json.JSONDecodeError, OSError):
                pass
        payload["rates"][currency] = rate
        CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as err:
        logger.debug(f"Не удалось записать кэш курсов: {err}")


def _fetch_json(currency: str) -> float:
    resp = httpx.get(CBR_JSON_URL, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    entry = payload["Valute"][currency]
    rate = float(entry["Value"]) / float(entry.get("Nominal", 1) or 1)
    return _validate(rate, "cbr-xml-daily")


def _fetch_xml(currency: str) -> float:
    resp = httpx.get(CBR_XML_URL, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    root = ElementTree.fromstring(resp.content)
    for valute in root.findall("Valute"):
        code = valute.findtext("CharCode")
        if code != currency:
            continue
        raw_value = (valute.findtext("Value") or "").replace(",", ".")
        nominal = float((valute.findtext("Nominal") or "1").replace(",", ".") or 1)
        rate = float(raw_value) / (nominal or 1)
        return _validate(rate, "cbr.ru")
    raise CbrRateError(f"Валюта {currency} не найдена в ответе ЦБ")


def get_cbr_rate(
    currency: str = "USD",
    fallback: Optional[float] = None,
    use_cache: bool = True,
) -> float:
    """Возвращает курс валюты к рублю по данным ЦБ РФ."""
    currency = currency.upper()

    if use_cache:
        cached = _read_cache(currency)
        if cached:
            logger.debug(f"Курс {currency} из кэша: {cached}")
            return cached

    for name, fetch in (("cbr-xml-daily", _fetch_json), ("cbr.ru", _fetch_xml)):
        try:
            rate = fetch(currency)
            logger.info(f"Курс {currency}/RUB по ЦБ ({name}): {rate}")
            _write_cache(currency, rate)
            return rate
        except (httpx.HTTPError, KeyError, ValueError, ElementTree.ParseError, CbrRateError) as err:
            logger.warning(f"Источник {name} недоступен: {err}")

    if fallback is not None:
        logger.warning(
            f"Курс ЦБ получить не удалось. Использую значение из config.yaml: {fallback}. "
            f"Если оно устарело, сравнение рублёвых и долларовых операторов будет перекошено."
        )
        return float(fallback)

    raise CbrRateError(f"Не удалось получить курс {currency} и не задан fallback")
