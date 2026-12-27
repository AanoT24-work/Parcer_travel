"""Реализация движка REST API для туроператора Пантеон (Canary / Мегатек Мастер-Тур)."""
import asyncio
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse
from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.engines.base import BaseEngine
from travel_parser.exceptions import SourceSearchError
from travel_parser.services.validator import looks_like_promo, offer_matches_criteria
from travel_parser.services.normalizer import (
    clean_price,
    extract_hotel_resort,
    extract_hotel_stars,
    is_hotel_match,
    normalize_hotel_name,
    normalize_meal_type,
)


def _is_selected_maldives_program(name: str) -> bool:
    """Три программы наземного обслуживания из инструкции заказчика."""
    normalized = " ".join(name.casefold().split())
    return normalized.startswith("наземное обслуживание.") and any(
        value in normalized for value in (
            "основные цены", "отели deluxe", "adaaran, furaveri, sun siyam"
        )
    )


class PanteonCanaryEngine(BaseEngine):
    """Движок для туроператора Пантеон на базе REST API Megatec MasterTour Canary.
    
    Особенности API:
    - Всегда возвращает 20 записей на запрос, PageSize игнорируется
    - Пагинация через PageNumber, каждая страница — новый набор туров
    - Ранние страницы могут дублироваться (API вычисляет туры асинхронно)
    - Остановка: когда 3 подряд страницы не дают новых уникальных туров
    """

    async def _fetch_search(self, url: str, *, params: dict, headers: dict):
        return await self.http_client.fetch_get(
            url, params=params, headers=headers, timeout=self.config.timeout_sec
        )

    async def check_health(self) -> bool:
        """Проверка доступности API Panteon Canary."""
        try:
            url = f"{self.config.base_url}/Countries"
            resp = await self.http_client.fetch_get(url, timeout=self.config.timeout_sec)
            is_healthy = resp.status_code == 200
            self.logger.info(f"Panteon API health status: {resp.status_code} ({'OK' if is_healthy else 'Degraded'})")
            return is_healthy
        except Exception as err:
            self.logger.error(f"Panteon API health check failed: {err}")
            return False

    async def search(self, criteria: SearchCriteria) -> List[TourOffer]:
        """Запрос к API Panteon Canary с пагинацией и дедупликацией туров по Key."""
        self.partial_reason = None
        self.logger.info(f"Querying Panteon Canary API for {criteria.destination_country}")

        country_id_str = self.config.state_id_map.get(criteria.destination_country)
        if not country_id_str:
            raise ValueError(f"Destination country '{criteria.destination_country}' is not supported by operator {self.operator_name}")
        country_key = int(country_id_str)
        # При сравнении наземных цен направляем Panteon в режим «без перелёта».
        # Ключ Москвы возвращает пакетные туры с авиаперелётом, а не наземные цены.
        departure_key = (
            self.config.town_from_id_map.get("Без перелета")
            if criteria.hotel_only
            else None
        )
        if departure_key is None:
            departure_key = self.config.town_from_id_map.get(
                criteria.departure_city,
                self.config.town_from_id_map.get("Москва", "-1"),
            )
        dep_city_key = int(departure_key)

        end_date = criteria.checkin_date_to or criteria.checkin_date_from
        search_dates = []
        current_date = criteria.checkin_date_from
        while current_date <= end_date:
            search_dates.append(current_date.strftime("%d.%m.%Y"))
            current_date += timedelta(days=1)
        durations = [
            str(value + 1)
            for value in range(criteria.nights_from, (criteria.nights_to or criteria.nights_from) + 1)
        ]

        # Определяем валюту запроса
        currency_map = {"RUB": "рб", "USD": "$", "EUR": "€"}
        currency_name = currency_map.get(criteria.currency.value, "$")
        response_currency = "USD" if currency_name == "$" else ("EUR" if currency_name == "€" else "RUB")

        base_params = {
            "DepartureCityKeys": dep_city_key,
            "DestinationType": 1,
            "DestinationKey": country_key,
            "Dates": search_dates,
            "Durations": durations,
            "AdultCount": criteria.adults,
            "CurrencyName": currency_name,
            "AviaQuota": 7,
            "HotelQuota": 7,
            "BusTransferQuota": 7,
            "RailwayTransferQuota": 7,
            "CityIds": -1,
            "TourType": -1,
            "TimeDepartureFrom": "00:00",
            "TimeDepartureTo": "23:59",
            "TimeArrivalFrom": "00:00",
            "TimeArrivalTo": "23:59",
            "MatrixAlgoritm": "false",
            "PageSize": 20,
            "HotelScheme": "",
            "TourKey": "",
            "TourDuration": "",
            "ShowToursWithoutHotels": -1,
            "isFromBasket": "false",
            "isFillSecondaryFilters": "false",
            "SearchId": 1,
            "RemoteHotelMode": 0,
            "_": int(datetime.now().timestamp() * 1000),
        }
        # Перезаписываем дефолтными параметрами из конфига
        base_params.update(self.config.default_params)
        # Фронтенд Canary использует параметр Tour (единственное число).
        if "Tours" in base_params:
            tours = base_params.pop("Tours")
            base_params["Tour"] = tours.split(",") if isinstance(tours, str) else tours

        if criteria.extra_params:
            base_params.update(criteria.extra_params)

        # Panteon removed the legacy /Tour route on 05.09.2026.  Canary itself
        # now searches through TourForWeb/search/simple.
        search_url = f"{self.config.base_url}/TourForWeb/search/simple"
        headers = {
            "TourSearchClient2": "TourSearchClient2",
            "Origin": "https://booking.panteon.ru",
            "Referer": "https://booking.panteon.ru/",
            "Accept": "application/json, text/plain, */*",
        }

        # Resolve the current Panteon hotel key from the API instead of keeping
        # a brittle static mapping.  Supplying Hotel makes the endpoint return
        # the requested hotel immediately and avoids losing it deep in paging.
        if criteria.hotel_name_filter:
            discovery_params = {**base_params, "PageNumber": 1}
            discovery_params.pop("Hotel", None)
            discovery = await self._fetch_search(search_url, params=discovery_params, headers=headers)
            if discovery.status_code != 200:
                raise SourceSearchError(
                    f"Panteon: HTTP {discovery.status_code} при поиске ключа отеля"
                )
            discovery_data = discovery.json()
            hotels = (discovery_data.get("SecondaryFiltersResult") or {}).get("Hotels") or []
            matching_hotel_keys = [
                hotel.get("Key")
                for hotel in hotels
                if hotel.get("Key") is not None
                and is_hotel_match(
                    criteria.hotel_name_filter,
                    hotel.get("Name") or hotel.get("NameLat") or "",
                )
            ]
            if matching_hotel_keys:
                base_params["Hotel"] = matching_hotel_keys
                self.logger.info(
                    f"Panteon: hotel filter resolved to keys {matching_hotel_keys}"
                )
            else:
                message = (
                    f"Panteon: не удалось найти ID отеля «{criteria.hotel_name_filter}». "
                    "Проверьте название отеля."
                )
                self.logger.error(message)
                raise SourceSearchError(message)

        if criteria.hotel_only and not base_params.get("Tour"):
            # ID программ у Canary меняются. Получаем актуальные фильтры для
            # конкретной даты и выбираем программы, которые API само помечает land-only.
            discovery_params = {**base_params, "PageNumber": 1}
            discovery_params.pop("Tour", None)
            discovery = await self._fetch_search(search_url, params=discovery_params, headers=headers)
            if discovery.status_code != 200:
                raise SourceSearchError(f"Panteon: HTTP {discovery.status_code} при поиске наземных программ")
            discovery_data = discovery.json()
            programs = (discovery_data.get("SecondaryFiltersResult") or {}).get("TourPrograms") or []
            land_programs = [
                str(program["Key"])
                for program in programs
                if (
                    program.get("IsLandOnly")
                    or program.get("IsRouteServices") is False
                )
                and not looks_like_promo(program.get("Name"))
                and (
                    criteria.destination_country.casefold() not in {"мальдивы", "maldives"}
                    or _is_selected_maldives_program(program.get("Name") or "")
                )
            ]
            if not land_programs:
                raise SourceSearchError(
                    "Panteon не сообщил ни одной подходящей программы наземного обслуживания"
                )
            base_params["Tour"] = land_programs
            self.logger.info(f"Panteon: найдены актуальные land-only программы: {land_programs}")

        browser_search_url = self._build_browser_search_url(
            criteria=criteria,
            country_key=country_key,
            departure_city_key=dep_city_key,
            api_params=base_params,
            currency=response_currency,
        )

        all_offers: List[TourOffer] = []
        seen_keys: Set[str] = set()          # дедупликация по комбинации TourKey + HotelKey
        max_pages = min(criteria.max_pages, 100)
        consecutive_no_new = 0               # счётчик страниц без новых туров

        try:
            for page in range(1, max_pages + 1):
                query_params = {**base_params, "PageNumber": page}

                resp = await self._fetch_search(
                    search_url, params=query_params, headers=headers
                )
                if resp.status_code != 200:
                    raise SourceSearchError(
                        f"{self.operator_name}: HTTP {resp.status_code} на странице {page}"
                    )

                try:
                    data = resp.json()
                    if not isinstance(data, dict) or not isinstance(data.get("Result"), list):
                        raise ValueError("отсутствует список Result")
                except Exception as e:
                    reason = f"некорректный ответ Panteon на странице {page}: {e}"
                    if not all_offers:
                        raise SourceSearchError(reason) from e
                    self.partial_reason = reason
                    return all_offers

                # Проверка на WrongDirection — неправильное направление
                additional = data.get("AdditionalInfo") or {}
                if additional.get("WrongDirection"):
                    raise SourceSearchError(
                        f"Panteon: неверное направление DepartureCityKeys={dep_city_key}, "
                        f"DestinationKey={country_key}"
                    )

                results = data.get("Result")
                if not results:
                    self.logger.info(
                        f"Panteon: empty page {page}, stopping (total: {len(all_offers)})."
                    )
                    if page == 1:
                        raise SourceSearchError(
                            "Panteon вернул 0 результатов: проверьте актуальность наземных программ в параметре Tour"
                        )
                    break

                # Парсим и дедуплицируем по комбинации (TourKey, HotelKey)
                new_raw_count = 0
                accepted_count = 0
                for item in results:
                    tour_key = item.get("Key")
                    
                    # Пытаемся найти HotelKey чтобы составить уникальный ключ
                    hotel_key = None
                    for svc in item.get("Services", []):
                        if "Hotel" in svc and svc["Hotel"]:
                            hotel_key = svc.get("Hotel", {}).get("Key")
                            break
                            
                    if not tour_key or not hotel_key:
                        continue
                        
                    composite_key = f"{tour_key}_{hotel_key}"
                    if composite_key in seen_keys:
                        continue
                    seen_keys.add(composite_key)
                    new_raw_count += 1

                    parsed_offers = self._parse_item_to_offers(
                        item,
                        criteria,
                        response_currency,
                        browser_search_url,
                    )
                    accepted = [offer for offer in parsed_offers if offer_matches_criteria(offer, criteria)]
                    all_offers.extend(accepted)
                    accepted_count += len(accepted)

                self.logger.info(
                    f"Panteon page {page}: {len(results)} raw, {new_raw_count} new keys → "
                    f"{accepted_count} accepted offers "
                    f"(total unique keys seen: {len(seen_keys)}, total offers: {len(all_offers)})"
                )

                # Останавливаемся только на повторении сырых результатов API.
                # Ноль принятых строк может означать, что искомый отель просто
                # находится на более поздней странице.
                if new_raw_count == 0:
                    consecutive_no_new += 1
                    if consecutive_no_new >= 3:
                        self.partial_reason = (
                            f"три страницы подряд не содержат новых туров (страница {page}); "
                            "полнота выдачи не подтверждена"
                        )
                        break
                else:
                    consecutive_no_new = 0

                # Пауза между запросами
                await asyncio.sleep(0.5)
            else:
                self.partial_reason = (
                    f"достигнут лимит {max_pages} страниц; полнота выдачи не подтверждена"
                )
            self.logger.info(f"Panteon: собрано {len(all_offers)} предложений.")
            return all_offers

        except asyncio.CancelledError:
            if not all_offers:
                raise
            self.partial_reason = "достигнут общий лимит времени поиска"
            return all_offers
        except Exception as err:
            if all_offers:
                self.partial_reason = f"Panteon: поиск прерван после получения части предложений: {err}"
                self.logger.warning("Panteon: ошибка поиска: {}", err)
                return all_offers
            if isinstance(err, SourceSearchError):
                raise
            raise SourceSearchError(f"Panteon Canary search error: {err}") from err

    def _parse_item_to_offers(
        self,
        item: Dict[str, Any],
        criteria: SearchCriteria,
        response_currency: str,
        browser_search_url: Optional[str] = None,
    ) -> List[TourOffer]:
        """Парсинг одного JSON-элемента из ответа Panteon в список TourOffer (по каждому HotelDetail)."""
        hotel_service = None
        for svc in item.get("Services", []):
            if "Hotel" in svc and svc["Hotel"]:
                hotel_service = svc
                break

        if not hotel_service:
            return []

        raw_hotel = hotel_service.get("Hotel", {}).get("Value", "")
        if not raw_hotel:
            return []

        base_price = item.get("Price") or item.get("Cost") or 0.0
        if base_price <= 0:
            return []

        resort_name = hotel_service.get("City", {}).get("Value", "")
        if not resort_name:
            resort_name = extract_hotel_resort(raw_hotel) or criteria.destination_country

        hotel_name = normalize_hotel_name(raw_hotel)
        raw_stars = hotel_service.get("Stars", {}).get("Value", "")
        hotel_stars = extract_hotel_stars(raw_stars)
        raw_tour = item.get("Name") or "Пантеон: Тур"
        services = item.get("Services", [])
        includes_flight = any(
            any(service.get(key) for key in ("Flight", "Aircraft", "Airline"))
            for service in services
        )
        includes_transfer = any(
            (
                any(term in str(service.get("ServiceName", "")).casefold() for term in ("transfer", "трансфер"))
                or any(any(term in str(key).casefold() for term in ("transfer", "трансфер")) and bool(value) for key, value in service.items())
            )
            for service in services
        )
        if criteria.hotel_only and includes_flight:
            return []
        # Keep the selected Panteon ground programs intact. Some of them carry
        # a separately itemised mandatory island transfer; mark it on the offer
        # so comparison/audit code can distinguish its composition.
        if criteria.exclude_promo and looks_like_promo(raw_tour):
            return []

        raw_start = item.get("StartDate") or hotel_service.get("BeginDateTime")
        try:
            if not raw_start:
                return []
            start_date = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00")).date()
            raw_nights = item.get("DurationInNight")
            if not isinstance(raw_nights, int) or isinstance(raw_nights, bool) or raw_nights < 1:
                return []
            actual_nights = raw_nights
        except (ValueError, TypeError):
            return []
        tour_url = (
            item.get("TourUrl")
            or browser_search_url
            or f"{self.config.base_url.replace('api.', 'booking.').split(':9010')[0]}/Canary"
        )
        # Broad search links are not enough to recheck a specific offer.
        hotel_key = hotel_service.get("Hotel", {}).get("Key")
        if browser_search_url and hotel_key and not item.get("TourUrl"):
            parsed_url = urlparse(browser_search_url)
            query = dict(parse_qsl(parsed_url.fragment.lstrip("/")))
            query["hotels"] = str(hotel_key)
            query["tours"] = str(item.get("Key", ""))
            tour_url = urlunparse(parsed_url._replace(fragment="/" + urlencode(query, safe=",_")))

        offers = []
        hotel_details = hotel_service.get("HotelDetails", [])
        
        # Если нет детализации по номерам, создаем хотя бы одно базовое предложение
        if not hotel_details:
            hotel_details = [{}]

        for detail in hotel_details:
            # Итоговая цена = базовая цена тура + доплата за конкретный номер/питание
            room_surcharge = detail.get("Cost", 0.0)
            total_price = base_price + room_surcharge
            
            price_val, currency_str = clean_price(total_price, default_currency=response_currency)
            if price_val <= 0:
                continue

            # Пересчёт в рубли с реальным курсом из конфига
            usd_rate = criteria.usd_to_rub_rate
            if currency_str == "RUB":
                price_rub = price_val
            elif currency_str == "USD":
                price_rub = price_val * usd_rate
            elif currency_str == "EUR":
                price_rub = price_val * usd_rate * 1.1
            else:
                price_rub = price_val

            display_price = price_val
            display_currency = currency_str
            if criteria.currency.value == "USD":
                display_price = round(price_rub / usd_rate, 2)
                display_currency = "USD"
            elif criteria.currency.value == "RUB":
                display_price = round(price_rub, 2)
                display_currency = "RUB"
                
            raw_room = detail.get("RoomCategory", {}).get("Value") or detail.get("Room", {}).get("Value", "")
            raw_meal = detail.get("Pansion", {}).get("Value", "")
            meal_type = normalize_meal_type(raw_meal)

            offer = TourOffer(
                operator_name=self.config.name,
                operator_role=self.config.role,
                hotel_name=raw_hotel,
                hotel_normalized=hotel_name,
                hotel_stars=hotel_stars,
                hotel_resort=resort_name,
                tour_name=raw_tour,
                checkin_date=start_date,
                nights=actual_nights,
                room_type=raw_room,
                meal_type=meal_type,
                places_status=None,
                price=display_price,
                currency=display_currency,
                price_rub=price_rub,
                price_type=str(item.get("Key", "")),
                is_promo=looks_like_promo(raw_tour),
                includes_flight=includes_flight,
                includes_transfer=includes_transfer,
                url=tour_url,
                parsed_at=datetime.now(),
                raw_metadata={**item, "raw_meal": raw_meal},
            )
            offers.append(offer)

        if criteria.hotel_name_filter and not offers:
            raise SourceSearchError(
                f"Panteon: для отеля «{criteria.hotel_name_filter}» не найдено подходящих предложений."
            )

        return offers

    def _build_browser_search_url(
        self,
        criteria: SearchCriteria,
        country_key: int,
        departure_city_key: int,
        api_params: Dict[str, Any],
        currency: str,
    ) -> str:
        """Build a working Canary URL that reproduces the API search filters."""
        def comma_value(value: Any, default: str = "") -> str:
            if value is None:
                return default
            if isinstance(value, (list, tuple, set)):
                return ",".join(str(item) for item in value)
            return str(value)

        end_date = criteria.checkin_date_to or criteria.checkin_date_from
        dates: List[str] = []
        current_date = criteria.checkin_date_from
        while current_date <= end_date:
            dates.append(current_date.strftime("%d.%m.%Y"))
            current_date += timedelta(days=1)

        params = [
            ("departureCities", str(departure_city_key)),
            ("destination", f"1_{country_key}"),
            ("destCities", comma_value(api_params.get("CityIds"), "-1")),
            ("tourType", comma_value(api_params.get("TourType"), "-1")),
            ("dates", ",".join(dates)),
            ("durations", comma_value(api_params.get("Durations"))),
            ("adultCount", str(criteria.adults)),
        ]
        if criteria.child_ages:
            params.append(("childAges", ",".join(str(age) for age in criteria.child_ages)))
        params.extend(
            [
                ("aviaQuota", str(api_params.get("AviaQuota", 7))),
                ("hotelQuota", str(api_params.get("HotelQuota", 7))),
                ("busTransferQuota", str(api_params.get("BusTransferQuota", 7))),
                ("trainTransferQuota", str(api_params.get("RailwayTransferQuota", 7))),
                ("currency", currency),
            ]
        )
        if api_params.get("Hotel"):
            params.append(("hotels", comma_value(api_params["Hotel"])))
        if api_params.get("Tour"):
            params.append(("tours", comma_value(api_params["Tour"])))

        booking_root = self.config.base_url.replace("api.", "booking.").split(":9010")[0]
        query = urlencode(params, safe=",_")
        return f"{booking_root}/Canary#/{query}"

    # --- Обратная совместимость ---
    def _parse_json_results(
        self,
        items: List[Dict[str, Any]],
        criteria: SearchCriteria,
        response_currency: str = "RUB",
    ) -> List[TourOffer]:
        """Обёртка для обратной совместимости."""
        offers = []
        for item in items:
            parsed = self._parse_item_to_offers(item, criteria, response_currency)
            if parsed:
                offers.extend(parsed)
        return offers
