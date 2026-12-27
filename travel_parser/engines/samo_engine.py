"""Реализация поискового движка SAMO-Online для туроператоров."""
import asyncio
import hashlib
import zlib
from datetime import date, datetime
import re
from pathlib import Path
from uuid import uuid4
from typing import Any, Dict, List, Optional, Set, Tuple
from bs4 import BeautifulSoup, Tag
import httpx
import requests

from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.engines.base import BaseEngine
from travel_parser.services.normalizer import (
    clean_price,
    extract_hotel_resort,
    extract_hotel_stars,
    is_hotel_match,
    normalize_hotel_name,
    normalize_meal_type,
)
from travel_parser.config import get_config
from travel_parser.exceptions import CaptchaRequiredError, SourceSearchError
from travel_parser.services.validator import (
    looks_like_transfer,
    looks_like_promo,
    offer_matches_criteria,
)
from travel_parser.utils.captcha_solver import LocalManualCaptchaSolver, TwoCaptchaImageSolver


# Верхняя граница стартового ценового диапазона. Диапазон дробится адаптивно,
# поэтому валюта оператора (RUB или USD) значения не имеет.
PRICE_RANGE_TOP = 10_000_000
USD_PRICE_RANGE_TOP = PRICE_RANGE_TOP

# SAMO отдаёт максимум ~5000 строк на один набор параметров и не больше
# 100 строк на страницу, что бы ни стояло в DEF_PAGE_SIZE.
SAMO_PAGE_SIZE = 100
SAMO_ROW_CAP = 5000
MAX_SPLIT_DEPTH = 8
MAX_PRICE_CURSOR_WINDOWS = 250


class SamoTourEngine(BaseEngine):
    """Движок для туроператоров на базе Само-Софт / Samo-Online (Мальдивес Бонус, Maldiviana, Russian Express и др.)."""

    @staticmethod
    def _has_captcha(html_text: str) -> bool:
        soup = BeautifulSoup(html_text, "html.parser")
        return bool(
            soup.select_one("form#captchaForm, .captcha-wrapper, input[name='antibot']")
        )

    @staticmethod
    def _is_empty_result(soup: BeautifulSoup) -> bool:
        # Check only the result container: the same words can occur in menus,
        # scripts or unrelated widgets on an otherwise broken response.
        for result in soup.select("#resultset, .resultset, [data-resultset]"):
            text = " ".join(result.get_text(" ", strip=True).casefold().split())
            if text in {
                "нет данных. уточните параметры поиска.",
                "по вашему запросу ничего не найдено",
                "по вашему запросу нет результатов",
                "нет туров по заданным параметрам",
            }:
                return True
        return False

    async def check_health(self) -> bool:
        """Проверка доступности поисковой страницы."""
        try:
            resp = await self.http_client.fetch_get(self.config.base_url, timeout=self.config.timeout_sec)
            is_healthy = resp.status_code == 200 and len(resp.text) > 1000
            self.logger.info(f"Health check status: {resp.status_code} ({'OK' if is_healthy else 'Degraded'})")
            return is_healthy
        except Exception as err:
            self.logger.error(f"Health check failed: {err}")
            return False

    def build_query_params(self, criteria: SearchCriteria) -> Dict[str, Any]:
        """Преобразование SearchCriteria в GET-параметры запроса SAMO-Online."""
        params: Dict[str, Any] = dict(self.config.default_params)

        # 1. Сопоставление страны
        country_id = self.config.state_id_map.get(criteria.destination_country)
        if not country_id:
            raise ValueError(f"Destination country '{criteria.destination_country}' is not supported by operator {self.operator_name}")
        params["STATEINC"] = country_id

        # 2. Сопоставление города вылета
        if self.config.town_from_id_map and "search_hotel" not in self.config.base_url:
            town_id = self.config.town_from_id_map.get(
                criteria.departure_city,
                self.config.town_from_id_map.get("Москва", "1")
            )
            params["TOWNFROMINC"] = town_id

        # 3. Даты
        beg_str = criteria.checkin_date_from.strftime("%Y%m%d")
        end_date = criteria.checkin_date_to or criteria.checkin_date_from
        end_str = end_date.strftime("%Y%m%d")
        params["CHECKIN_BEG"] = beg_str
        params["CHECKIN_END"] = end_str

        # 4. Количество ночей
        # Используем точное значение из критериев — сайты САМО возвращают туры в диапазоне NIGHTS_FROM..NIGHTS_TILL
        params["NIGHTS_FROM"] = str(criteria.nights_from)
        params["NIGHTS_TILL"] = str(criteria.nights_to or criteria.nights_from)

        # 5. Туристы
        params["ADULT"] = str(criteria.adults)
        params["CHILD"] = str(criteria.children)
        for idx, age in enumerate(criteria.child_ages[:3], start=1):
            params[f"AGE{idx}"] = str(age)

        # 6. Валюта и параметры по умолчанию
        params["DOLOAD"] = "1"
        # FILTER=0 — не схлопывать выдачу до минимальной цены по отелю.
        # Нужен развёрнутый вид: каждая комбинация номер/питание/тип цены отдельной строкой.
        params["FILTER"] = "0"
        # DEF_PAGE_SIZE сервером игнорируется (потолок 100 строк), поэтому не шлём его.
        if "CURRENCY" not in params:
            params["CURRENCY"] = "1" if criteria.currency.value == "RUB" else "2"
        if "MEALS" not in params:
            params["MEALS"] = "0"

        # Запрашиваем конкретный отель на стороне оператора. Иначе SAMO сначала
        # обрезает общую выдачу своим лимитом, и локальный фильтр теряет часть строк.
        if criteria.hotel_name_filter and self.config.hotel_id_map:
            requested_hotel = normalize_hotel_name(criteria.hotel_name_filter)
            hotel_id = next(
                (
                    value
                    for hotel_name, value in self.config.hotel_id_map.items()
                    if normalize_hotel_name(hotel_name) == requested_hotel
                ),
                None,
            )
            if hotel_id:
                params["HOTELS"] = hotel_id
                self.logger.info(
                    "Using operator hotel ID {} for ungrouped hotel query",
                    hotel_id,
                )

        # Применение специфических параметров движка
        if criteria.extra_params:
            params.update(criteria.extra_params)

        # Инварианты запроса нельзя отменить через extra_params: отчёт сравнивает
        # только наземное размещение и, где движок поддерживает флаги, без трансфера/промо.
        if criteria.hotel_only:
            params["FREIGHT"] = "0"
        if criteria.exclude_transfers:
            params["TRANSFER"] = "0"
        if criteria.exclude_promo and "WITHOUT_PROMO" in params:
            params["WITHOUT_PROMO"] = "1"

        self._warn_if_not_hotel_only(params)
        return params

    def _warn_if_not_hotel_only(self, params: Dict[str, Any]) -> None:
        """Предупреждает, если у оператора не отключён перелёт.

        Без FREIGHT=0 сайт вернёт пакеты вместе с авиаперелётом, и цены
        окажутся несопоставимы с наземкой у остальных операторов —
        причём молча, без единой ошибки в логе.
        """
        if getattr(self, "_hotel_only_checked", False):
            return
        self._hotel_only_checked = True

        freight = str(params.get("FREIGHT", "")).strip()
        if freight != "0":
            self.logger.warning(
                f"[{self.operator_name}] FREIGHT != 0 (сейчас: {freight or 'не задан'}). "
                f"Выдача может содержать цены С ПЕРЕЛЁТОМ и быть несопоставима "
                f"с наземкой других операторов. Проверьте default_params в config.yaml."
            )

    async def search(self, criteria: SearchCriteria) -> List[TourOffer]:
        """Сбор всех предложений с адаптивным дроблением ценового диапазона и дедупликацией."""
        self.partial_reason = None
        params = self.build_query_params(criteria)
        self.logger.info(
            f"Querying {self.operator_name} | Dates: {params.get('CHECKIN_BEG')}-{params.get('CHECKIN_END')} "
            f"| Nights: {params.get('NIGHTS_FROM')}-{params.get('NIGHTS_TILL')} | Adults: {params.get('ADULT')}"
        )

        # seen_keys — общий набор ключей строк по всему оператору. Именно он
        # гарантирует, что пересечения диапазонов и повторно отданные страницы
        # не попадут в результат дважды.
        seen_keys: Set[Tuple] = set()
        all_offers: List[TourOffer] = []

        # If there is no static mapping, discover the operator's hotel key from
        # the first matching row, then repeat the search with HOTELS.  A broad
        # SAMO result set contains only a shortened selection for each hotel;
        # the hotel-specific request exposes every room/meal/price combination.
        if criteria.hotel_name_filter and not params.get("HOTELS"):
            discovered_hotel_keys: Set[str] = set()
            await self._paginate(
                params,
                criteria,
                set(),
                [],
                discovered_hotel_keys=discovered_hotel_keys,
                stop_when_hotel_found=True,
            )
            if discovered_hotel_keys:
                hotel_id = sorted(discovered_hotel_keys)[0]
                params["HOTELS"] = hotel_id
                self.config.hotel_id_map[
                    normalize_hotel_name(criteria.hotel_name_filter)
                ] = hotel_id
                self.logger.info(
                    f"[{self.operator_name}] discovered hotel ID {hotel_id}; "
                    "restarting with a complete ungrouped hotel query"
                )
            else:
                message = (
                    f"[{self.operator_name}] Не удалось найти ID отеля «{criteria.hotel_name_filter}». "
                    "Проверьте название отеля."
                )
                self.logger.error(message)
                raise SourceSearchError(message)

        # Deluxe residences can exceed 100,000 USD; use the full search range.
        price_range_top = (
            USD_PRICE_RANGE_TOP if criteria.currency.value == "USD" else PRICE_RANGE_TOP
        )
        try:
            await self._collect_all_price_windows(
                params, criteria, price_range_top, seen_keys, all_offers
            )
        except asyncio.CancelledError:
            if not all_offers:
                raise
            self.partial_reason = "достигнут общий лимит времени поиска"
            return all_offers
        except (httpx.RequestError, requests.RequestException, zlib.error) as error:
            if not all_offers:
                raise
            self.partial_reason = f"ошибка соединения: {error}"
            self.logger.warning("[{}] Ошибка соединения: {}", self.operator_name, error)
            return all_offers

        if criteria.hotel_name_filter and not all_offers:
            raise SourceSearchError(
                f"[{self.operator_name}] Для отеля «{criteria.hotel_name_filter}» не найдено подходящих предложений."
            )

        self.logger.info(f"{self.operator_name}: собрано {len(all_offers)} уникальных предложений")
        return all_offers

    async def _collect_all_price_windows(
        self,
        base_params: Dict[str, Any],
        criteria: SearchCriteria,
        price_range_top: int,
        seen_keys: Set[Tuple],
        out: List[TourOffer],
    ) -> None:
        """Собирает выдачу по ценовым диапазонам."""
        cursor = 0
        for _ in range(MAX_PRICE_CURSOR_WINDOWS):
            self._observed_max_price = None
            self._raw_observed_max_price = None
            self._window_truncated = False
            await self._collect_range(
                base_params, criteria, cursor, price_range_top, 0, seen_keys, out
            )
            observed = self._raw_observed_max_price
            if observed is None:
                observed = self._observed_max_price
            if observed is None or observed >= price_range_top:
                return
            next_cursor = max(cursor, int(observed) - 1)
            if next_cursor == cursor:
                if self._window_truncated:
                    raise SourceSearchError(
                        f"{self.operator_name}: truncated equal-price boundary; "
                        "completeness is not guaranteed"
                    )
                return
            self.logger.info(
                f"[{self.operator_name}] checking omitted price tail from {next_cursor}"
            )
            cursor = next_cursor

        raise SourceSearchError(
            f"{self.operator_name}: price cursor exceeded "
            f"{MAX_PRICE_CURSOR_WINDOWS} windows; completeness is not guaranteed"
        )

    async def _collect_range(
        self,
        base_params: Dict[str, Any],
        criteria: SearchCriteria,
        lo: int,
        hi: int,
        depth: int,
        seen_keys: Set[Tuple],
        out: List[TourOffer],
    ) -> None:
        """Выкачивает один ценовой диапазон, дробя его пополам при усечении выдачи."""
        params = base_params.copy()
        params["COSTMIN"] = str(lo)
        params["COSTMAX"] = str(hi)

        self.logger.info(f"[{self.operator_name}] Диапазон {lo}-{hi} (глубина {depth})")
        raw_rows, truncated = await self._paginate(params, criteria, seen_keys, out)

        if truncated:
            self._window_truncated = True
            # The outer price cursor continues from the greatest price seen in
            # this capped response. Re-querying nested halves here only reads
            # thousands of duplicates and can multiply a full run by minutes.
            self.logger.info(
                f"[{self.operator_name}] range {lo}-{hi} reached {raw_rows} rows; "
                "continuing through the price cursor"
            )

    async def _paginate(
        self,
        params: Dict[str, Any],
        criteria: SearchCriteria,
        seen_keys: Set[Tuple],
        out: List[TourOffer],
        discovered_hotel_keys: Optional[Set[str]] = None,
        stop_when_hotel_found: bool = False,
    ) -> Tuple[int, bool]:
        """Проход по страницам одного диапазона. Возвращает (кол-во сырых строк, признак усечения)."""
        import urllib.parse

        max_pages = criteria.max_pages or 100
        raw_row_count = 0
        prev_page_hash: Optional[str] = None

        for page in range(1, max_pages + 1):
            page_params = params.copy()
            page_params["PRICEPAGE"] = str(page)
            resp = await self.http_client.fetch_get(
                self.config.base_url, params=page_params, timeout=self.config.timeout_sec
            )
            if resp.status_code != 200:
                raise SourceSearchError(
                    f"{self.operator_name}: HTTP {resp.status_code} на странице {page}"
                )

            html_text = resp.text

            if self._has_captcha(html_text):
                # Часто SAMO включает временный challenge при всплеске запросов.
                # Сначала даём защите остыть и повторяем запрос в той же cookie-сессии.
                # Не обходим CAPTCHA: ждём, пока сайт снимет временную защиту
                # в текущей сессии, и повторяем запрос автоматически.
                app_config = get_config()
                # При включённом 2Captcha не тратим 210 секунд на длинный
                # cooldown: challenge уже получен и может быть решён сразу.
                retry_delays = (
                    (5,)
                    if app_config.captcha_mode == "twocaptcha"
                    else app_config.captcha_cooldown_delays_sec
                )
                for delay in retry_delays:
                    self.logger.warning(
                        f"[{self.operator_name}] CAPTCHA; повтор через {delay} сек."
                    )
                    await asyncio.sleep(delay)
                    resp = await self.http_client.fetch_get(
                        self.config.base_url, params=page_params, timeout=self.config.timeout_sec
                    )
                    html_text = resp.text
                    if not self._has_captcha(html_text):
                        break
                if (
                    self._has_captcha(html_text)
                    and app_config.captcha_mode in {"manual", "twocaptcha"}
                ):
                    solved = await self._handle_captcha(html_text)
                    if solved:
                        resp = await self.http_client.fetch_get(
                            self.config.base_url, params=page_params, timeout=self.config.timeout_sec
                        )
                        html_text = resp.text
                if self._has_captcha(html_text):
                    raise CaptchaRequiredError(
                        f"{self.operator_name}: CAPTCHA не пройдена; неполный результат запрещён"
                    )

            soup = BeautifulSoup(html_text, "html.parser")
            table = self._find_results_table(soup)
            if not table:
                if self._is_empty_result(soup):
                    self.logger.info(f"[{self.operator_name}] стр.{page}: сайт подтвердил отсутствие дальнейших результатов")
                    return raw_row_count, False
                snapshot_dir = Path(".cache") / "samo_debug"
                snapshot_dir.mkdir(parents=True, exist_ok=True)
                snapshot = snapshot_dir / f"{self.operator_id}_{uuid4().hex}.html"
                snapshot.write_text(html_text, encoding="utf-8")
                raise SourceSearchError(
                    f"{self.operator_name}: таблица результатов не найдена на странице {page}; "
                    f"ответ сохранён в {snapshot}"
                )

            header_row = table.find_all("tr")[0]
            data_rows = table.find_all("tr")[1:]
            if not data_rows:
                return raw_row_count, False

            # Защита от сайтов, игнорирующих PRICEPAGE: та же страница второй раз
            # означает, что пагинации нет, и дальше пойдут одни дубликаты.
            page_hash = hashlib.md5(
                "".join(str(row) for row in data_rows).encode("utf-8")
            ).hexdigest()
            if page_hash == prev_page_hash:
                self.partial_reason = (
                    f"страница {page} повторила предыдущую; полнота выдачи не подтверждена"
                )
                return raw_row_count, False
            prev_page_hash = page_hash

            raw_row_count += len(data_rows)
            page_size = len(data_rows)

            full_url = f"{self.config.base_url}?{urllib.parse.urlencode(page_params)}"
            col_map = self._detect_column_mapping(header_row)

            new_on_page = 0
            for row in data_rows:
                # Для продвижения диапазона нужна цена каждой строки сайта,
                # включая предложения, которые позже исключат бизнес-фильтры.
                source_price = self._row_price_for_cursor(row, col_map, params)
                raw_observed = getattr(self, "_raw_observed_max_price", None)
                if source_price is not None and (raw_observed is None or source_price > raw_observed):
                    self._raw_observed_max_price = source_price
                offer = self._parse_single_row(row, col_map, criteria, full_url)
                if not offer:
                    continue
                cursor_price = self._price_for_cursor(offer, params)
                if discovered_hotel_keys is not None and criteria.hotel_name_filter:
                    hotel_key = str((offer.raw_metadata or {}).get("hotelKey") or "").strip()
                    if hotel_key and is_hotel_match(criteria.hotel_name_filter, offer.hotel_name):
                        discovered_hotel_keys.add(hotel_key)
                if not offer_matches_criteria(offer, criteria):
                    continue

                observed = getattr(self, "_observed_max_price", None)
                if observed is None or cursor_price > observed:
                    self._observed_max_price = cursor_price

                key = self._offer_key(offer)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                out.append(offer)
                new_on_page += 1

            self.logger.info(
                f"[{self.operator_name}] стр.{page}: {page_size} строк → {new_on_page} новых"
            )

            if stop_when_hotel_found and discovered_hotel_keys:
                return raw_row_count, False

            # Неполная страница = конец выдачи для этого диапазона.
            if page_size < SAMO_PAGE_SIZE:
                return raw_row_count, False

            if raw_row_count >= SAMO_ROW_CAP:
                return raw_row_count, True

            # Быстрая постраничная выгрузка SAMO часто вызывает CAPTCHA.
            await asyncio.sleep(get_config().samo_page_delay_sec)

        return raw_row_count, True

    def _row_price_for_cursor(
        self, row: Tag, col_map: Dict[str, int], params: Dict[str, Any]
    ) -> Optional[float]:
        """Исходная цена строки до отбора отеля, программы и тарифа."""
        cells = row.find_all("td")
        price_cell = row.find("td", class_=re.compile(r"td_price|price", re.I))
        price_index = col_map.get("price")
        if not price_cell and price_index is not None and price_index < len(cells):
            price_cell = cells[price_index]
        if not price_cell:
            return None
        requested = {"1": "RUB", "2": "USD"}.get(str(params.get("CURRENCY", "")))
        amount, currency = clean_price(price_cell.get_text(strip=True), default_currency=requested or "RUB")
        if amount <= 0:
            return None
        if requested and currency != requested:
            raise SourceSearchError(
                f"{self.operator_name}: валюта цены {currency} не совпадает с валютой поиска "
                f"{requested}; полнота результата не гарантирована"
            )
        return amount

    def _price_for_cursor(self, offer: TourOffer, params: Dict[str, Any]) -> float:
        """Цена в валюте диапазона SAMO, до пересчёта для отчёта."""
        source_price = offer.raw_metadata.get("_source_price")
        source_currency = offer.raw_metadata.get("_source_currency")
        requested_currency = {"1": "RUB", "2": "USD"}.get(str(params.get("CURRENCY", "")))
        if source_price is None:
            raise SourceSearchError(f"{self.operator_name}: неизвестна исходная цена для обхода диапазонов")
        if requested_currency and source_currency != requested_currency:
            raise SourceSearchError(
                f"{self.operator_name}: валюта цены {source_currency} не совпадает с валютой поиска "
                f"{requested_currency}; полнота результата не гарантирована"
            )
        return float(source_price)

    @staticmethod
    def _offer_key(offer: TourOffer) -> Tuple:
        """Ключ дедупликации. Опирается на служебные ключи SAMO из class строки, если они есть."""
        meta = offer.raw_metadata or {}
        samo_keys = (
            meta.get("hotelKey"), meta.get("roomKey"), meta.get("mealKey"),
            meta.get("spoKey"), meta.get("tourKey"), meta.get("checkIn"),
            meta.get("nights"), meta.get("adult"), meta.get("child"),
        )
        if any(k is not None for k in samo_keys):
            return ("samo", offer.operator_name) + samo_keys + (round(offer.price_rub, 2),)

        # Запасной вариант для страниц без служебных классов.
        return (
            "text", offer.operator_name, offer.hotel_normalized,
            offer.checkin_date.isoformat(), offer.nights, offer.meal_type,
            offer.room_type.strip().lower(), offer.tour_name.strip().lower(),
            offer.price_type or "", round(offer.price_rub, 2),
        )

    def parse_html_results(self, html_text: str, criteria: SearchCriteria, full_url: str = "") -> List[TourOffer]:
        """Извлечение и нормализация всех строк туров из HTML-ответа SAMO-Online."""
        soup = BeautifulSoup(html_text, "html.parser")
        offers: List[TourOffer] = []

        # Поиск основной таблицы результатов
        result_table = self._find_results_table(soup)
        if not result_table:
            self.logger.warning(f"No result table found in response from {self.operator_name}")
            return []

        rows = result_table.find_all("tr")
        if len(rows) <= 1:
            self.logger.info(f"Result table has no data rows in {self.operator_name}")
            return []

        # Автоопределение соответствия колонок по заголовкам
        col_map = self._detect_column_mapping(rows[0])
        self.logger.debug(f"Detected column map for {self.operator_name}: {col_map}")

        for row in rows[1:]:
            offer = self._parse_single_row(row, col_map, criteria, full_url)
            if offer:
                # Применение фильтров по отелю/туру при наличии
                if offer_matches_criteria(offer, criteria):
                    offers.append(offer)

        return offers

    def _find_results_table(self, soup: BeautifulSoup) -> Optional[Tag]:
        """Поиск основной таблицы результатов SAMO, исключая виджеты валют и заголовков."""
        # Поиск подходящих таблиц с классами результатов, кроме панели валют
        res_tables = soup.find_all("table", class_=re.compile(r"\bres\b|\bresultset\b|\bsearch_results\b", re.I))
        def is_result_table(t: Tag) -> bool:
            rows = t.find_all("tr")
            if "currency" in t.get("class", []) or not rows:
                return False
            columns = self._detect_column_mapping(rows[0])
            return "hotel" in columns and "price" in columns

        valid_res_tables = [t for t in res_tables if is_result_table(t)]

        if valid_res_tables:
            # Выбор таблицы с наибольшим количеством строк
            return max(valid_res_tables, key=lambda t: len(t.find_all("tr")))

        # Запасной вариант: поиск по всем таблицам самой большой таблицы данных с >= 2 строками
        all_tables = [t for t in soup.find_all("table") if is_result_table(t)]
        if all_tables:
            return max(all_tables, key=lambda t: len(t.find_all("tr")))

        return None

    def _detect_column_mapping(self, header_row: Tag) -> Dict[str, int]:
        """Сопоставление логических полей (дата, тур, отель, питание, номер, цена) с индексами колонок."""
        cols = [th.get_text(strip=True).lower() for th in header_row.find_all(["th", "td"])]
        mapping: Dict[str, int] = {}

        for idx, col in enumerate(cols):
            if any(k in col for k in ("заезд", "дата", "departure", "checkin", "check-in")):
                mapping.setdefault("checkin_date", idx)
            elif any(k in col for k in ("тип цены", "тип тарифа", "спо", "spo")):
                # Проверяется РАНЬШЕ "цена": иначе колонка типа цены
                # перехватывается правилом для цены и теряется.
                mapping.setdefault("price_type", idx)
            elif any(k in col for k in ("тур", "программа", "tour")):
                mapping.setdefault("tour_name", idx)
            elif any(k in col for k in ("ноч", "nights", "дней")):
                mapping.setdefault("nights", idx)
            elif any(k in col for k in ("гостиница", "отель", "hotel")):
                mapping.setdefault("hotel", idx)
            elif any(k in col for k in ("питан", "meal", "board")):
                mapping.setdefault("meal", idx)
            elif any(k in col for k in ("номер", "размещен", "room", "acc")):
                mapping.setdefault("room", idx)
            elif any(k in col for k in ("цена", "стоимост", "price", "cost")):
                mapping.setdefault("price", idx)
            elif any(k in col for k in ("места", "наличие", "places", "seats")):
                mapping.setdefault("places", idx)

        return mapping

    def _parse_single_row(
        self, row: Tag, col_map: Dict[str, int], criteria: SearchCriteria, full_url: str = ""
    ) -> Optional[TourOffer]:
        """Парсинг отдельной строки HTML-таблицы в структурированный объект TourOffer."""
        tds = row.find_all(["td", "th"])
        if not tds or len(tds) < 3:
            return None

        # Извлечение метаданных из классов тега <tr class="...">, встроенных SAMO
        row_classes = row.get("class", [])
        class_meta: Dict[str, str] = {}
        for c in row_classes:
            if "-" in c:
                parts = c.split("-", 1)
                class_meta[parts[0]] = parts[1]

        # SAMO identifies the destination on each result row. Do not accept a
        # row from a different (or unverifiable) country just because the
        # request itself contained the desired STATEINC.
        expected_state = self.config.state_id_map.get(criteria.destination_country)
        row_states = [value for value in (row.get("data-state"), class_meta.get("stateKey")) if value]
        if expected_state and (not row_states or any(str(value) != str(expected_state) for value in row_states)):
            return None

        def get_col_text(field: str, default: str = "") -> str:
            if field in col_map and col_map[field] < len(tds):
                td = tds[col_map[field]]
                if field == "places":
                    img = td.find("img")
                    if img:
                        return img.get("title") or img.get("alt") or td.get_text(strip=True)
                return td.get_text(strip=True)
            return default

        # Прямой поиск по классам ячеек TD (специфичные классы Samo)
        hotel_td = row.find("td", class_=re.compile(r"link-hotel|hotel", re.I))
        price_td = row.find("td", class_=re.compile(r"td_price|price", re.I))
        tour_td = row.find("td", class_="tour")
        date_td = row.find("td", class_=re.compile(r"sortie|date", re.I))
        type_price_td = row.find("td", class_=re.compile(r"type_price", re.I))

        # 1. Название отеля
        raw_hotel = hotel_td.get_text(strip=True) if hotel_td else get_col_text("hotel")
        if not raw_hotel:
            return None

        # 2. Цена
        raw_price = price_td.get_text(strip=True) if price_td else get_col_text("price")
        from urllib.parse import parse_qs, urlparse
        query_currency = parse_qs(urlparse(full_url).query).get("CURRENCY", [None])[0]
        if query_currency is None:
            query_currency = self.config.default_params.get("CURRENCY")
        if query_currency is None:
            query_currency = "1" if criteria.currency.value == "RUB" else "2"
        default_currency = {"1": "RUB", "2": "USD"}.get(str(query_currency), "RUB")
        price_val, currency_str = clean_price(raw_price, default_currency=default_currency)
        if price_val <= 0:
            return None
        source_price = price_val

        # Умножаем цену на количество туристов, если движок возвращает цену за 1/2 DBL
        if self.config.is_per_person:
            tourists_count = criteria.adults + criteria.children
            price_val *= tourists_count

        usd_rate = criteria.usd_to_rub_rate
        price_rub = price_val if currency_str == "RUB" else price_val * usd_rate
        
        display_price = price_val
        display_currency = currency_str
        if criteria.currency.value == "USD":
            display_price = round(price_rub / usd_rate, 2)
            display_currency = "USD"
        elif criteria.currency.value == "RUB":
            display_price = round(price_rub, 2)
            display_currency = "RUB"

        # 3. Дата заезда
        raw_date = date_td.get_text(strip=True) if date_td else get_col_text("checkin_date")
        parsed_date = self._parse_date(raw_date, row.get("data-checkin") or class_meta.get("checkIn"))
        if parsed_date is None:
            return None

        # 4. Количество ночей
        # Служебный класс SAMO точнее текста в ячейке.
        raw_nights = row.get("data-nights") or class_meta.get("nights") or get_col_text("nights")
        nights_match = re.fullmatch(r"\s*(\d+)\s*", raw_nights)
        if not nights_match or int(nights_match.group(1)) < 1:
            return None
        nights_val = int(nights_match.group(1))

        # 5. Питание
        raw_meal = get_col_text("meal")
        normalized_meal = normalize_meal_type(raw_meal)

        # 6. Номер
        raw_room = get_col_text("room")

        # 7. Название тура
        raw_tour = tour_td.get_text(strip=True) if tour_td else get_col_text("tour_name", "Стандартный тур")
        if (
            self.operator_id == "space_travel"
            and criteria.destination_country.casefold() in {"мальдивы", "maldives"}
            and criteria.hotel_only
            and not raw_tour.casefold().startswith("мальдивы: наземное обслуживание")
        ):
            return None

        # 8. Нормализованный отель и атрибуты
        norm_hotel = normalize_hotel_name(raw_hotel)
        stars = extract_hotel_stars(raw_hotel)
        resort = extract_hotel_resort(raw_hotel)
        price_type = (
            type_price_td.get_text(strip=True) if type_price_td
            else get_col_text("price_type") or class_meta.get("spoKey")
        )

        # Build specific URL for this offer
        import urllib.parse
        offer_url = full_url or self.config.base_url
        if full_url:
            parsed = urllib.parse.urlparse(full_url)
            qsl = urllib.parse.parse_qsl(parsed.query)
            keys_to_replace = {
                "HOTELS", "TOURINC", "SPOINC", "ROOMS", "ROOMINC",
                "MEALS", "MEALINC", "PRICEPAGE",
            }
            new_qsl = [(k, v) for k, v in qsl if k.upper() not in keys_to_replace]
            
            if "hotelKey" in class_meta:
                new_qsl.append(("HOTELS", class_meta["hotelKey"]))
            if self.config.role == "employer" and "TOURINC" in self.config.default_params:
                new_qsl.append(("TOURINC", self.config.default_params["TOURINC"]))
            elif "tourKey" in class_meta:
                new_qsl.append(("TOURINC", class_meta["tourKey"]))
            if "spoKey" in class_meta:
                new_qsl.append(("SPOINC", class_meta["spoKey"]))
            if "roomKey" in class_meta:
                new_qsl.append(("ROOMINC", class_meta["roomKey"]))
            if "mealKey" in class_meta:
                new_qsl.append(("MEALINC", class_meta["mealKey"]))
                
            new_query = urllib.parse.urlencode(new_qsl)
            offer_url = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))

        return TourOffer(
            operator_name=self.operator_name,
            operator_role=self.config.role,
            hotel_name=raw_hotel,
            hotel_normalized=norm_hotel,
            hotel_stars=stars,
            hotel_resort=resort,
            tour_name=raw_tour,
            checkin_date=parsed_date,
            nights=nights_val,
            room_type=raw_room,
            meal_type=normalized_meal,
            places_status=get_col_text("places"),
            price=display_price,
            currency=display_currency,
            price_rub=price_rub,
            price_type=price_type,
            is_promo=looks_like_promo(raw_tour),
            includes_flight=False if str(self.config.default_params.get("FREIGHT", "")) == "0" else None,
            includes_transfer=(
                True
                if looks_like_transfer(raw_tour, price_type, raw_meal)
                else False if str(self.config.default_params.get("TRANSFER", "")) == "0" else None
            ),
            url=offer_url,
            parsed_at=datetime.now(),
            raw_metadata={**class_meta, "raw_meal": raw_meal,
                          "_source_price": source_price, "_source_currency": currency_str},
        )

    def _parse_date(self, date_str: str, class_date: Optional[str]) -> Optional[date]:
        """Парсинг даты из строки ДД.ММ.ГГГГ или класса checkIn-ГГГГММДД."""
        if class_date and len(class_date) == 8 and class_date.isdigit():
            try:
                return datetime.strptime(class_date, "%Y%m%d").date()
            except ValueError:
                pass

        if date_str:
            match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", date_str)
            if match:
                try:
                    return datetime.strptime(match.group(0), "%d.%m.%Y").date()
                except ValueError:
                    pass

        return None

    async def _handle_captcha(self, html_text: str, attempt: int = 1) -> bool:
        """Обнаружение и решение SAMO CAPTCHA."""
        soup = BeautifulSoup(html_text, "html.parser")
        form = soup.find("form", id="captchaForm")
        img = soup.find("img", id="icaptcha")
        
        if not form or not img:
            return False
            
        action_url = form.get("action")
        img_src = img.get("src")
        
        if not action_url or not img_src:
            return False
            
        # Поддерживаем абсолютные, корневые и относительные URL изображения.
        from urllib.parse import urljoin
        img_url = urljoin(self.config.base_url, img_src)
            
        app_config = get_config()
        if app_config.captcha_mode not in {"manual", "twocaptcha"}:
            return False
            
        self.logger.info(f"[{self.operator_name}] CAPTCHA detected. Downloading image...")
        
        try:
            # Скачиваем капчу с помощью текущего http_client (сохраняя cookies сессии)
            img_resp = await self.http_client.fetch_get(img_url)
            if img_resp.status_code != 200:
                self.logger.error(f"Failed to download captcha image: {img_resp.status_code}")
                return False
                
            if app_config.captcha_mode == "twocaptcha":
                if not app_config.two_captcha_api_key:
                    self.logger.error(
                        "2Captcha включён, но TRAVEL_PARSER_TWO_CAPTCHA_API_KEY не задан"
                    )
                    return False
                solver = TwoCaptchaImageSolver(
                    app_config.two_captcha_api_key,
                    app_config.two_captcha_timeout_sec,
                )
                self.logger.info(f"[{self.operator_name}] Отправляю текстовую CAPTCHA в 2Captcha...")
            else:
                solver = LocalManualCaptchaSolver(app_config.captcha_dir, app_config.captcha_timeout_sec)
                self.logger.info(f"[{self.operator_name}] Ожидается локальный ручной ввод CAPTCHA...")
            solution = await solver.solve_image(img_resp.content, self.operator_id)
            
            if not solution:
                self.logger.error(f"[{self.operator_name}] Локальный ввод CAPTCHA не получен.")
                return False
                
            self.logger.info(f"[{self.operator_name}] Отправляю ответ CAPTCHA в форму сайта")
            
            # Отправляем решение POST-запросом на URL action формы
            post_data = {
                element.get("name"): element.get("value", "")
                for element in form.find_all("input")
                if element.get("name")
            }
            post_data.update({"antibot": solution, "samo_action": "antibot"})
            # SAMO CAPTCHA is typically submitted using standard form encoding or ajax.
            # We'll use form encoded data
            submit_resp = await self.http_client.fetch_post(
                urljoin(self.config.base_url, action_url),
                data=post_data,
                headers={"Referer": self.config.base_url},
            )
            
            rejected_markers = (
                "неправильные цифры",
                "неверный код",
                "incorrect captcha",
                "wrong captcha",
            )
            rejected = any(marker in submit_resp.text.casefold() for marker in rejected_markers)
            if submit_resp.status_code == 200 and not rejected and not self._has_captcha(submit_resp.text):
                self.logger.info(f"[{self.operator_name}] CAPTCHA successfully submitted.")
                return True
            if app_config.captcha_mode == "twocaptcha" and rejected and attempt < 3:
                self.logger.warning(
                    f"[{self.operator_name}] 2Captcha вернул неверный ответ; повтор {attempt + 1} из 3"
                )
                return await self._handle_captcha(submit_resp.text, attempt + 1)
            else:
                self.logger.error(
                    f"[{self.operator_name}] CAPTCHA submission was not accepted "
                    f"(HTTP {submit_resp.status_code})"
                )
                return False
                
        except Exception as e:
            self.logger.error(f"[{self.operator_name}] Error handling CAPTCHA: {e}")
            return False
