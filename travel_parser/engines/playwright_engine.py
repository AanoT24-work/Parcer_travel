"""Playwright-движок для JS-rendered САМО-сайтов (Russian Express search_tour).

Используется когда стандартный HTTP-парсинг невозможен из-за динамической загрузки
результатов через JavaScript. Запускает headless Chromium, ждёт появления таблицы
результатов и передаёт HTML в стандартный парсер SamoTourEngine.
"""
import asyncio
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from bs4 import BeautifulSoup
from playwright.async_api import Error as PlaywrightError

from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.engines.base import BaseEngine
from travel_parser.engines.samo_engine import SamoTourEngine
from travel_parser.utils.http_client import GET_MAX_ATTEMPTS, is_temporary_http_status
from travel_parser.config import get_config
from travel_parser.utils.captcha_solver import TwoCaptchaImageSolver
from travel_parser.utils.http_client import ResilientHttpClient
from travel_parser.services.validator import offer_matches_criteria
from travel_parser.exceptions import SourceSearchError


# Диапазоны цен для разбивки на чанки (аналогично samo_engine)
_PRICE_CHUNKS = [
    (0, 3000),
    (3001, 5000),
    (5001, 8000),
    (8001, 12000),
    (12001, 20000),
    (20001, 35000),
    (35001, 10_000_000),
]

# Таймаут ожидания таблицы результатов (сек)
_TABLE_WAIT_TIMEOUT_MS = 60_000

class PlaywrightSamoEngine(BaseEngine):
    """Движок на базе Playwright для САМО-сайтов с JS-рендерингом результатов.

    Повторно использует логику парсинга SamoTourEngine — только доставка HTML
    осуществляется через headless Chromium вместо httpx.
    """

    def __init__(self, config, http_client: ResilientHttpClient) -> None:
        super().__init__(config, http_client)
        # Вспомогательный движок — для переиспользования парсинга строк таблицы
        self._samo_parser = SamoTourEngine(config=config, http_client=http_client)
        # Playwright браузер (ленивая инициализация при первом вызове)
        self._browser = None
        self._playwright = None
        self._context = None
        self._browser_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # BaseEngine interface
    # ------------------------------------------------------------------

    async def check_health(self) -> bool:
        """Проверка доступности search_tour страницы."""
        try:
            resp = await self.http_client.fetch_get(self.config.base_url, timeout=10.0)
            return resp.status_code == 200 and len(resp.text) > 500
        except Exception as err:
            self.logger.error(f"Health check failed: {err}")
            return False

    async def search(self, criteria: SearchCriteria) -> List[TourOffer]:
        """Поиск туров через headless Chromium с разбивкой по диапазонам цен."""
        self.partial_reason = None
        all_offers: List[TourOffer] = []
        seen_keys: set = set()

        country_id = self.config.state_id_map.get(criteria.destination_country)
        if not country_id:
            self.logger.warning(
                f"Destination '{criteria.destination_country}' not supported by {self.operator_name}"
            )
            return []

        town_id = self.config.town_from_id_map.get(
            criteria.departure_city,
            self.config.town_from_id_map.get("Москва", "2"),
        )

        beg_str = criteria.checkin_date_from.strftime("%Y%m%d")
        end_date = criteria.checkin_date_to or criteria.checkin_date_from
        end_str = end_date.strftime("%Y%m%d")

        self.logger.info(
            f"[Playwright] Querying {self.operator_name} | "
            f"Dates: {beg_str}-{end_str} | Nights: {criteria.nights_from} | "
            f"Adults: {criteria.adults}"
        )

        try:
            browser = await self._get_browser()

            hotel_id = self._samo_parser.build_query_params(criteria).get("HOTELS")
            if criteria.hotel_name_filter and not hotel_id:
                # The broad SAMO result contains only a shortened selection per
                # hotel.  Find its current key, then rerun all price chunks with
                # HOTELS so expensive room/meal combinations are not omitted.
                for cost_min, cost_max in _PRICE_CHUNKS:
                    discovery_offers = await self._fetch_chunk(
                        browser=browser,
                        criteria=criteria,
                        country_id=country_id,
                        town_id=town_id,
                        beg_str=beg_str,
                        end_str=end_str,
                        cost_min=cost_min,
                        cost_max=cost_max,
                        seen_keys=seen_keys,
                    )
                    all_offers.extend(discovery_offers)
                    if discovery_offers:
                        hotel_id = str(
                            (discovery_offers[0].raw_metadata or {}).get("hotelKey") or ""
                        ).strip()
                        if hotel_id:
                            self.config.hotel_id_map[
                                discovery_offers[0].hotel_normalized
                            ] = hotel_id
                            self.logger.info(
                                f"[Playwright] discovered hotel ID {hotel_id}; "
                                "restarting complete ungrouped search"
                            )
                            break

                if hotel_id:
                    all_offers.clear()
                    seen_keys.clear()
                else:
                    message = (
                        f"[Playwright] Не удалось найти ID отеля «{criteria.hotel_name_filter}». "
                        "Проверьте название отеля."
                    )
                    self.logger.error(message)
                    raise SourceSearchError(message)

            for cost_min, cost_max in _PRICE_CHUNKS:
                chunk_offers = await self._fetch_chunk(
                    browser=browser,
                    criteria=criteria,
                    country_id=country_id,
                    town_id=town_id,
                    beg_str=beg_str,
                    end_str=end_str,
                    cost_min=cost_min,
                    cost_max=cost_max,
                    seen_keys=seen_keys,
                    hotel_id=hotel_id,
                )
                all_offers.extend(chunk_offers)

                if not chunk_offers:
                    self.logger.debug(
                        f"[Playwright] Empty chunk ${cost_min}-${cost_max}."
                    )


        except asyncio.CancelledError:
            if not all_offers:
                raise
            self.partial_reason = "достигнут общий лимит времени поиска"
            return all_offers
        except Exception as exc:
            raise SourceSearchError(f"[Playwright] Search failed for {self.operator_name}: {exc}") from exc

        self.logger.info(
            f"[Playwright] {self.operator_name}: collected {len(all_offers)} offers total."
        )
        return all_offers

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_browser(self):
        """Лениво инициализирует и кэширует браузер Playwright."""
        async with self._browser_lock:
            if self._browser is None:
                from playwright.async_api import async_playwright  # type: ignore

                self.logger.info("[Playwright] Launching headless Chromium...")
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-blink-features=AutomationControlled",
                    ],
                )
                self.logger.info("[Playwright] Chromium launched successfully.")
        return self._browser

    async def _get_context(self, browser):
        """Use one Chromium context throughout the search so CAPTCHA cookies persist."""
        async with self._browser_lock:
            if self._context is None:
                self._context = await browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                    ignore_https_errors=not self.http_client.verify_ssl,
                    locale="ru-RU",
                )
                self.logger.info(
                    "[Playwright] Russian Express: browser session created for full search."
                )
        return self._context

    async def _fetch_chunk(
        self,
        browser,
        criteria: SearchCriteria,
        country_id: str,
        town_id: str,
        beg_str: str,
        end_str: str,
        cost_min: int,
        cost_max: int,
        seen_keys: set,
        hotel_id: Optional[str] = None,
    ) -> List[TourOffer]:
        """Загружает один ценовой чанк через отдельную вкладку браузера."""
        # Базовые параметры из конфига
        params = dict(self.config.default_params)
        params.update({
            "STATEINC": country_id,
            "CHECKIN_BEG": beg_str,
            "CHECKIN_END": end_str,
            "NIGHTS_FROM": str(criteria.nights_from),
            "NIGHTS_TILL": str(criteria.nights_to or criteria.nights_from),
            "ADULT": str(criteria.adults),
            "CHILD": str(criteria.children),
            "COSTMIN": str(cost_min),
            "COSTMAX": str(cost_max),
            "PRICEPAGE": "1",
            "FILTER": "0",
            "DEF_PAGE_SIZE": "5000",
            "DOLOAD": "1",
        })
        
        if "search_hotel" not in self.config.base_url:
            params["TOWNFROMINC"] = town_id
            
        if "CURRENCY" not in params:
            params["CURRENCY"] = "1" if criteria.currency.value == "RUB" else "2"

        params.pop("samo_action", None)
        if hotel_id:
            params["HOTELS"] = hotel_id

        from urllib.parse import urlencode

        context = await self._get_context(browser)
        page = await context.new_page()
        offers: List[TourOffer] = []

        try:
            previous_html = None
            for page_number in range(1, criteria.max_pages + 1):
                params["PRICEPAGE"] = str(page_number)
                url = f"{self.config.base_url}?{urlencode(params)}"
                self.logger.debug(f"[Playwright] Fetching ${cost_min}-${cost_max}, page {page_number}")
                await self._navigate_with_retries(page, url)
                captcha_seen = await page.locator("form#captchaForm").count() > 0
                if captcha_seen and not await self._solve_browser_captcha_if_needed(page):
                    raise SourceSearchError("Russian Express: CAPTCHA не принята после 3 попыток")
                table_html = await self._wait_for_results_table(page, url)
                if table_html is None:
                    if page_number == 1:
                        self.logger.warning(f"[Playwright] No results for ${cost_min}-${cost_max}")
                    break
                if table_html == previous_html:
                    self.partial_reason = (
                        f"страница {page_number} повторила предыдущую; полнота выдачи не подтверждена"
                    )
                    break
                previous_html = table_html

                raw_offers = self._samo_parser.parse_html_results(table_html, criteria, full_url=url)
                for offer in raw_offers:
                    if not offer_matches_criteria(offer, criteria):
                        continue
                    key = self._samo_parser._offer_key(offer)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        offers.append(offer)
                self.logger.info(
                    f"[Playwright] ${cost_min}-${cost_max}, стр.{page_number}: "
                    f"{len(raw_offers)} строк, всего {len(offers)} новых"
                )
                if len(raw_offers) < 100:
                    break
                await asyncio.sleep(1.5)
            else:
                raise SourceSearchError(
                    f"{self.operator_name}: достигнут лимит {criteria.max_pages} страниц "
                    f"в диапазоне {cost_min}-{cost_max}; полнота не гарантируется"
                )

        except Exception as exc:
            self.logger.error(
                f"[Playwright] Error fetching chunk ${cost_min}-${cost_max}: {exc}"
            )
            raise
        finally:
            await page.close()

        return offers

    async def _navigate_with_retries(self, page, url: str) -> None:
        for attempt in range(1, GET_MAX_ATTEMPTS + 1):
            try:
                response = await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            except PlaywrightError as error:
                if attempt == GET_MAX_ATTEMPTS:
                    raise
                reason = str(error)
            else:
                if response is None or response.status < 400:
                    return
                if not is_temporary_http_status(response.status) or attempt == GET_MAX_ATTEMPTS:
                    raise SourceSearchError(f"{self.operator_name}: HTTP {response.status}")
                reason = f"HTTP {response.status}"
            delay = 2 ** attempt
            self.logger.warning(
                "[Playwright] {}: {}, попытка {}/{}, повтор через {} сек.",
                self.operator_name, reason, attempt, GET_MAX_ATTEMPTS, delay,
            )
            await asyncio.sleep(delay)

    async def _solve_browser_captcha_if_needed(self, page) -> bool:
        """Решает текстовую CAPTCHA в той же browser-сессии Russian Express.

        SAMO хранит cookie challenge в контексте Chromium, поэтому ответ
        отправляется формой страницы, а не отдельным HTTP-клиентом.
        """
        app_config = get_config()
        if app_config.captcha_mode != "twocaptcha":
            return False
        if not app_config.two_captcha_api_key:
            raise SourceSearchError(
                "Russian Express: 2Captcha включён, но TRAVEL_PARSER_TWO_CAPTCHA_API_KEY не задан"
            )
        for attempt in range(1, 4):
            form = page.locator("form#captchaForm")
            image = page.locator("img#icaptcha")
            if await form.count() == 0 or await image.count() == 0:
                return False
            self.logger.info(
                f"[Playwright] Russian Express: отправляю CAPTCHA в 2Captcha "
                f"(попытка {attempt}/3)..."
            )
            image_bytes = await image.screenshot(type="png")
            solver = TwoCaptchaImageSolver(
                app_config.two_captcha_api_key,
                app_config.two_captcha_timeout_sec,
            )
            solution = await solver.solve_image(image_bytes, self.operator_id)
            input_field = form.locator("input[name='antibot']")
            if await input_field.count() == 0:
                raise SourceSearchError("Russian Express: поле ответа CAPTCHA не найдено")
            await input_field.fill(solution)
            try:
                async with page.expect_navigation(wait_until="domcontentloaded", timeout=45_000):
                    await form.evaluate("form => form.submit()")
            except Exception as error:
                raise SourceSearchError(
                    f"Russian Express: страница не перешла после ответа CAPTCHA: {error}"
                ) from error
            page_text = (await page.locator("body").inner_text()).casefold()
            if "неправильные цифры" not in page_text and "неверный код" not in page_text:
                return True
            self.logger.warning(
                f"[Playwright] Russian Express: ответ 2Captcha отклонён, повтор {attempt}/3"
            )
        return False

    async def _wait_for_results_table(self, page, url: str) -> Optional[str]:
        """Ждёт появления таблицы с результатами и возвращает её outerHTML.

        Russian Express search_tour загружает результаты через JS асинхронно.
        Алгоритм:
          1. Пробует стандартный CSS-селектор таблицы
          2. Если не нашёл — ищет в содержимом блока resultset (САМО injektирует туда HTML)
          3. Polling с шагом 2 сек, максимум _TABLE_WAIT_TIMEOUT_MS
        """
        deadline_ms = _TABLE_WAIT_TIMEOUT_MS
        poll_interval_ms = 2000

        elapsed = 0
        while elapsed < deadline_ms:
            # Select the actual hotel/price table, not a currency or navigation
            # table that happens to share the generic SAMO class "res".
            page_content = await page.content()
            soup = BeautifulSoup(page_content, "html.parser")
            tbl = self._samo_parser._find_results_table(soup)
            if tbl and len(tbl.find_all("tr")) >= 2:
                return f"<html><body>{str(tbl)}</body></html>"

            # Проверяем на "Нет данных" — можно прекратить ожидание
            try:
                page_text = await page.evaluate("document.body.innerText") or ""
                if elapsed == 0:
                    self.logger.debug(f"[Playwright] First poll page_text start: {page_text[:100].strip()}")
                
                # Общая страница Russian Express содержит служебные фразы
                # «не найдено» вне блока поиска. Проверяем только явное
                # сообщение пустой выдачи, иначе пропадают дешёвые тарифы.
                no_data_phrases = [
                    "по вашему запросу ничего не найдено",
                    "по вашему запросу нет результатов",
                    "нет туров по заданным параметрам",
                    "нет данных. уточните параметры поиска",
                ]
                if any(p in page_text.lower() for p in no_data_phrases):
                    self.logger.debug("[Playwright] 'No data' message detected — stopping wait.")
                    return None
            except Exception:
                pass

            await asyncio.sleep(poll_interval_ms / 1000)
            elapsed += poll_interval_ms

        self.logger.warning(
            f"[Playwright] Timeout ({deadline_ms}ms) waiting for result table."
        )
        await self._save_timeout_snapshot(page)
        raise SourceSearchError(
            f"{self.operator_name}: время ожидания таблицы результатов истекло; "
            "диагностика сохранена в .cache/russian_express_debug"
        )

    async def _save_timeout_snapshot(self, page) -> None:
        """Сохраняет фактический DOM, чтобы диагностировать изменение выдачи сайта."""
        try:
            content = await page.content()
            body_text = (await page.locator("body").inner_text())[:1_000]
            snapshot_dir = Path(".cache") / "russian_express_debug"
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            snapshot = snapshot_dir / f"timeout_{datetime.now():%Y%m%d_%H%M%S}.html"
            snapshot.write_text(content, encoding="utf-8")
            self.logger.warning(
                f"[Playwright] Result DOM absent: url={page.url} "
                f"title={await page.title()!r} body={body_text!r} snapshot={snapshot}"
            )
        except Exception as error:
            self.logger.warning(f"[Playwright] Could not save result-page diagnostic: {error}")

    async def close(self) -> None:
        """Закрыть браузер и Playwright при завершении работы."""
        if self._context:
            await self._context.close()
            self._context = None
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None
        self.logger.info("[Playwright] Browser closed.")
