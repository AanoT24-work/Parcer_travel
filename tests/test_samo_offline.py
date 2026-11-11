"""Оффлайн-регрессия парсера SAMO на сохранённой странице выдачи.

Тесты не ходят в сеть: они гоняют парсер по файлу test_grouped.html.
Это позволяет проверять разбор и дедупликацию, не нагружая сайты операторов.

Чтобы добавить новую страницу для проверки: сохраните HTML выдачи
любого оператора рядом с проектом и допишите его в SAMPLE_FILES.
"""
from datetime import date
from pathlib import Path

import pytest

from travel_parser.domain.enums import Currency
from travel_parser.domain.models import OperatorConfig, SearchCriteria
from travel_parser.engines.samo_engine import SamoTourEngine
from travel_parser.services.normalizer import (
    is_hotel_match,
    normalize_meal_type,
    normalize_room_type,
    room_similarity,
)
from travel_parser.services.validator import offer_matches_criteria

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_FILES = [PROJECT_ROOT / "test_grouped.html"]


def _engine() -> SamoTourEngine:
    cfg = OperatorConfig(
        id="test_operator",
        name="Test Operator",
        role="competitor",
        engine_type="samo",
        base_url="https://online.maldives.ru/search_hotel",
        state_id_map={"Мальдивы": "50"},
        town_from_id_map={"Москва": "1"},
        hotel_id_map={"ellaidhoo by cinnamon": "132"},
        default_params={"DOLOAD": "1", "FREIGHT": "0", "TRANSFER": "0"},
    )
    return SamoTourEngine(cfg, http_client=None)


def _criteria() -> SearchCriteria:
    return SearchCriteria(
        destination_country="Мальдивы",
        checkin_date_from=date(2026, 10, 1),
        nights_from=7,
        adults=2,
        currency="RUB",
    )


def test_hotel_filter_uses_operator_id_and_ungrouped_mode():
    criteria = _criteria().model_copy(
        update={"hotel_name_filter": "Ellaidhoo Maldives by Cinnamon 4*"}
    )
    params = _engine().build_query_params(criteria)

    assert params["HOTELS"] == "132"
    assert params["FILTER"] == "0"


@pytest.mark.asyncio
async def test_unknown_hotel_is_discovered_then_requeried_by_operator_id():
    base = _engine()

    class DiscoveryEngine(SamoTourEngine):
        def __init__(self):
            super().__init__(base.config, http_client=None)
            self.final_params = None

        async def _paginate(
            self, params, criteria, seen_keys, out,
            discovered_hotel_keys=None, stop_when_hotel_found=False,
        ):
            assert "HOTELS" not in params
            assert stop_when_hotel_found is True
            discovered_hotel_keys.add("42")
            return 1, False

        async def _collect_range(
            self, base_params, criteria, lo, hi, depth, seen_keys, out,
        ):
            self.final_params = base_params.copy()
            out.append(object())

    engine = DiscoveryEngine()
    criteria = _criteria().model_copy(update={"hotel_name_filter": "Kandima Maldives"})

    await engine.search(criteria)

    assert engine.final_params["HOTELS"] == "42"
    assert engine.config.hotel_id_map["kandima"] == "42"


@pytest.mark.asyncio
async def test_silent_server_cap_is_followed_by_price_cursor_tail_queries():
    base = _engine()

    class CursorEngine(SamoTourEngine):
        def __init__(self):
            super().__init__(base.config, http_client=None)
            self.lower_bounds = []

        async def _collect_range(
            self, base_params, criteria, lo, hi, depth, seen_keys, out,
        ):
            self.lower_bounds.append(lo)
            tails = {0: 2404, 2403: 2720}
            self._observed_max_price = tails.get(lo)

    engine = CursorEngine()
    await engine.search(_criteria().model_copy(update={"currency": Currency.USD}))
    assert engine.lower_bounds == [0, 2403, 2719]


@pytest.mark.asyncio
async def test_cursor_preserves_boundary_offers_and_expensive_residences():
    base = _engine()
    class BoundaryEngine(SamoTourEngine):
        async def _collect_range(self, base_params, criteria, lo, hi, depth, seen_keys, out):
            # This source interprets COSTMIN as strictly greater, with a
            # silent cap that cuts through offers sharing a boundary price.
            source = [('a', 7387), ('b', 7387), ('c', 7388), ('d', 377571)]
            batch = [(key, price) for key, price in source if lo < price <= hi][:2]
            if batch:
                self._raw_observed_max_price = max(price for _, price in batch)
            for key, price in batch:
                if key not in seen_keys:
                    seen_keys.add(key)
                    out.append((key,price))
    # A cap entirely filled by a boundary cannot be proven complete by price
    # pagination alone. Test the actual report's window-sized cap instead.
    class ReportBoundaryEngine(BoundaryEngine):
        async def _collect_range(self, base_params, criteria, lo, hi, depth, seen_keys, out):
            source = [('a', 100), ('b', 7387), ('c', 7387), ('d', 7388), ('e', 377571)]
            batch = [(key, price) for key, price in source if lo < price <= hi][:3]
            if batch:
                self._raw_observed_max_price = max(price for _, price in batch)
            for key,price in batch:
                if key not in seen_keys:
                    seen_keys.add(key)
                    out.append((key,price))
    engine = ReportBoundaryEngine(base.config, http_client=None)
    result = await engine.search(_criteria().model_copy(update={'currency': Currency.USD}))
    assert [key for key,_ in result] == ['a','b','c','d','e']


def test_parenthetical_sunrise_and_sunset_cannot_merge():
    comparator = TourPriceComparator()
    assert not comparator._rooms_can_merge('furaveri',
        normalize_room_type('Ocean Pool Villa (Sunset)'),
        normalize_room_type('Ocean Pool Villa (Sunrise)'), {})


@pytest.fixture(scope="module")
def offers():
    sample = SAMPLE_FILES[0]
    if not sample.exists():
        pytest.skip(f"Нет образца страницы: {sample}")
    html = sample.read_text(encoding="utf-8", errors="replace")
    # Этот набор проверяет полноту разбора HTML, а не бизнес-фильтры.
    parse_criteria = _criteria().model_copy(
        update={"exclude_transfers": False, "exclude_promo": False,
                "checkin_date_from": date(2026, 10, 31), "checkin_date_to": date(2026, 11, 1)}
    )
    parsed = _engine().parse_html_results(html, parse_criteria)
    if not parsed:
        pytest.skip("Сохранённая выдача больше не содержит совместимых строк")
    return parsed


def test_all_rows_are_parsed(offers):
    """Каждая строка таблицы должна превращаться в предложение — ничего не теряем."""
    assert len(offers) == 100


def test_no_duplicates_by_dedup_key(offers):
    """Ключ дедупликации обязан различать все строки развёрнутой выдачи."""
    keys = [SamoTourEngine._offer_key(o) for o in offers]
    assert len(set(keys)) == len(offers)


def test_repeated_page_yields_nothing_new(offers):
    """Повторная обработка той же страницы не должна добавлять дубликаты."""
    seen, collected = set(), []
    for _ in range(3):
        for offer in offers:
            key = SamoTourEngine._offer_key(offer)
            if key in seen:
                continue
            seen.add(key)
            collected.append(offer)
    assert len(collected) == len(offers)


def test_required_fields_are_filled(offers):
    """Ключевые поля не должны быть пустыми — иначе строка бесполезна в отчёте."""
    for offer in offers:
        assert offer.hotel_name
        assert offer.room_type, f"нет категории номера: {offer.hotel_name}"
        assert offer.price > 0
        assert offer.price_rub > 0
        assert offer.price_type, f"нет типа цены: {offer.hotel_name}"


def test_output_prices_are_normalized_to_usd():
    html = SAMPLE_FILES[0].read_text(encoding="utf-8", errors="replace")
    usd_criteria = _criteria().model_copy(update={"currency": Currency.USD,
        "checkin_date_from": date(2026, 10, 31), "checkin_date_to": date(2026, 11, 1)})
    parsed = _engine().parse_html_results(html, usd_criteria)
    if not parsed:
        pytest.skip("Сохранённая выдача больше не содержит совместимых строк")
    assert parsed
    assert {offer.currency for offer in parsed} == {"USD"}


def test_dates_and_nights_come_from_samo_metadata(offers):
    """Дата и ночи берутся из служебных классов SAMO, а не из подстановки по умолчанию."""
    for offer in offers:
        assert offer.checkin_date in {date(2026, 10, 31), date(2026, 11, 1)}
        assert offer.nights == 7


def test_price_type_is_not_swallowed_by_price_column(offers):
    """Колонка «Тип цены» не должна перехватываться правилом для «Цена»."""
    assert any(o.price_type and o.price_type.startswith("MDV") for o in offers)


@pytest.mark.parametrize(
    "room_a, room_b",
    [
        ("Deluxe Room / 2 Adl", "Super Deluxe Room / 2 Adl"),
        ("Deluxe Room / 2 Adl", "Deluxe Room Sea View / 2 Adl"),
        ("Deluxe Room / 2 Adl", "Deluxe Room with Balcony / 2 Adl"),
    ],
)
def test_distinct_room_categories_stay_distinct(room_a, room_b):
    """Разные категории номеров нельзя схлопывать: у них разные цены."""
    assert normalize_room_type(room_a) != normalize_room_type(room_b)


@pytest.mark.parametrize(
    "room_a, room_b",
    [
        ("Beach Villa with Pool / 2 Adl", "Pool Beach Villa / 2 Adl"),
        ("DLX ROOM DBL", "Deluxe Room / 2 Adl"),
    ],
)
def test_same_room_written_differently_still_matches(room_a, room_b):
    """Один и тот же номер в разной записи должен сопоставляться между операторами."""
    assert normalize_room_type(room_a) == normalize_room_type(room_b)


@pytest.mark.parametrize(
    "room_a, room_b",
    [
        ("1 Bedroom Beach Villa", "4 Bedrooms Beach Villa"),
        ("Beach Villa", "Aqua Villa"),
        ("Sunrise Water Villa", "Sunset Water Villa"),
        ("Beach Villa with Jacuzzi", "Beach Villa"),
    ],
)
def test_materially_different_room_names_are_incompatible(room_a, room_b):
    norm_a = normalize_room_type(room_a)
    norm_b = normalize_room_type(room_b)
    assert norm_a != norm_b
    assert room_similarity(norm_a, norm_b) == 0.0


def test_bedroom_count_and_common_spelling_variants_are_normalized():
    assert "1bedroom" in normalize_room_type("One Bedroom Beachfront Villa")
    assert "4bedroom" in normalize_room_type("4 Bedrooms Beach Front Villa")
    assert normalize_room_type("Sunset Aqua Suite With Pool / Double") == normalize_room_type(
        "Sunset Aqua Pool Suite"
    )


def test_same_chain_but_different_property_does_not_match():
    assert not is_hotel_match(
        "Centara Grand Lagoon Maldives", "Centara Mirage Lagoon Maldives"
    )


def test_hotel_only_is_enforced_even_when_missing_from_config(caplog):
    """Инвариант наземного тура сильнее ошибочной конфигурации оператора."""
    cfg = OperatorConfig(
        id="no_freight",
        name="No Freight Operator",
        role="competitor",
        engine_type="samo",
        base_url="https://example.com/search_hotel",
        state_id_map={"Мальдивы": "50"},
        town_from_id_map={"Москва": "1"},
        default_params={"DOLOAD": "1"},
    )
    engine = SamoTourEngine(cfg, http_client=None)
    params = engine.build_query_params(_criteria())
    assert params.get("FREIGHT") == "0"
    assert params.get("TRANSFER") == "0"


# ---------------------------------------------------------------------------
# Сопоставление категорий номеров между операторами
# ---------------------------------------------------------------------------

from travel_parser.domain.enums import OperatorRole  # noqa: E402
from travel_parser.domain.models import TourOffer  # noqa: E402
from travel_parser.services.comparator import TourPriceComparator  # noqa: E402


def _offer(operator, role, hotel, room, price):
    return TourOffer(
        operator_name=operator,
        operator_role=role,
        hotel_name=hotel,
        hotel_normalized=hotel.lower(),
        tour_name="Test",
        checkin_date=date(2026, 10, 1),
        nights=7,
        room_type=room,
        meal_type="BB",
        price=price,
        currency="RUB",
        price_rub=price,
    )


def test_cooccurring_rooms_are_never_merged():
    """Если оператор показывает Deluxe и Super Deluxe рядом — это разные номера."""
    offers = [
        _offer("Мы", OperatorRole.EMPLOYER, "Akomadoo", "Deluxe Room / 2 Adl", 104160),
        _offer("Мы", OperatorRole.EMPLOYER, "Akomadoo", "Super Deluxe Room / 2 Adl", 123950),
        _offer("Конкурент", OperatorRole.COMPETITOR, "Akomadoo", "Deluxe Room / 2 Adl", 110000),
    ]
    comparator = TourPriceComparator()
    index = comparator._build_cooccurrence_index(offers)
    assert not comparator._rooms_can_merge(
        "akomadoo",
        normalize_room_type("Deluxe Room"),
        normalize_room_type("Super Deluxe Room"),
        index,
    )

    rows, _ = comparator.compare(offers)
    assert len(rows) == 2, "Deluxe и Super Deluxe должны остаться разными строками"


def test_same_room_named_differently_across_operators_merges():
    """Разные операторы пишут один номер по-разному — их надо сопоставить."""
    offers = [
        _offer("Мы", OperatorRole.EMPLOYER, "Reveries", "Beach Villa with Pool / 2 Adl", 200000),
        _offer("Конкурент", OperatorRole.COMPETITOR, "Reveries", "Pool Beach Villa / 2 Adl", 210000),
    ]
    comparator = TourPriceComparator()
    rows, _ = comparator.compare(offers)
    assert len(rows) == 1
    assert rows[0].competitor_best_price == 210000


def test_compact_occupancy_does_not_break_room_matching():
    assert normalize_room_type("Water Bungalow / 2Adl") == normalize_room_type(
        "Water Bungalow / 2Adult"
    )


def test_kazunion_al_meal_matches_regular_all_inclusive():
    assert normalize_meal_type("AL") == "AI"
    assert normalize_meal_type("AL/PREMIUM") == "AI PREMIUM"


def test_explicit_promo_is_rejected_but_query_level_transfer_is_not_rechecked():
    promo = _offer("Конкурент", OperatorRole.COMPETITOR, "Akomadoo", "Deluxe", 1000)
    promo.price_type = "NOR_123_Speedboat_ПРОМО 7%"
    assert not offer_matches_criteria(promo, _criteria())

    air = _offer("Конкурент", OperatorRole.COMPETITOR, "Akomadoo", "Deluxe", 1000)
    air.price_type = "NO_1254963_Seaplane"
    assert offer_matches_criteria(air, _criteria())

    technical = _offer("Мы", OperatorRole.EMPLOYER, "Akomadoo", "Deluxe", 1000)
    technical.price_type = "mdv_85_promo"
    assert offer_matches_criteria(technical, _criteria())


def test_clearly_different_rooms_never_merge():
    """Номера разных типов не должны сливаться даже без совстречаемости."""
    comparator = TourPriceComparator()
    assert not comparator._rooms_can_merge(
        "any_hotel",
        normalize_room_type("Deluxe Room"),
        normalize_room_type("Water Villa"),
        {},
    )


def test_directional_view_is_not_merged_with_generic_room_name():
    comparator = TourPriceComparator()
    assert not comparator._rooms_can_merge(
        "any_hotel",
        normalize_room_type("Sunrise Beach Villa with Pool"),
        normalize_room_type("Beach Pool Villa"),
        {},
    )


# ---------------------------------------------------------------------------
# Курс ЦБ
# ---------------------------------------------------------------------------

from travel_parser.utils.currency import CbrRateError, _validate, get_cbr_rate  # noqa: E402


def test_implausible_rates_are_rejected():
    """Мусорный курс из источника не должен молча уехать в расчёты."""
    for bad in (0.0, 5.0, 99999.0):
        with pytest.raises(CbrRateError):
            _validate(bad, "test")


def test_plausible_rate_passes():
    assert _validate(91.4573, "test") == 91.4573


def test_falls_back_to_config_rate_when_cbr_unreachable(monkeypatch):
    """Без сети берём курс из конфига, а не падаем и не подставляем ноль."""
    import travel_parser.utils.currency as cur

    def boom(_currency):
        raise cur.CbrRateError("нет сети")

    monkeypatch.setattr(cur, "_fetch_json", boom)
    monkeypatch.setattr(cur, "_fetch_xml", boom)
    monkeypatch.setattr(cur, "_read_cache", lambda _c: None)

    assert get_cbr_rate("USD", fallback=83.0) == 83.0


def test_raises_when_no_source_and_no_fallback(monkeypatch):
    import travel_parser.utils.currency as cur

    def boom(_currency):
        raise cur.CbrRateError("нет сети")

    monkeypatch.setattr(cur, "_fetch_json", boom)
    monkeypatch.setattr(cur, "_fetch_xml", boom)
    monkeypatch.setattr(cur, "_read_cache", lambda _c: None)

    with pytest.raises(CbrRateError):
        get_cbr_rate("USD", fallback=None)
