from datetime import date

import pytest
from bs4 import BeautifulSoup

from travel_parser.domain.models import ComparisonSummary, OperatorConfig, SearchCriteria, TourOffer
from travel_parser.engines.samo_engine import SamoTourEngine
from travel_parser.engines.panteon_engine import PanteonCanaryEngine
from travel_parser.engines.playwright_engine import PlaywrightSamoEngine
import travel_parser.engines.playwright_engine as playwright_engine
from travel_parser.exceptions import CaptchaRequiredError, SourceSearchError
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.services.validator import offer_matches_criteria


def criteria():
    return SearchCriteria(destination_country="Мальдивы", checkin_date_from=date(2026, 12, 17))


def engine(client=None):
    return SamoTourEngine(OperatorConfig(
        id="test", name="Test", role="competitor", engine_type="samo",
        base_url="https://example.com/search_hotel", state_id_map={"Мальдивы": "50"},
    ), client)


def result_html(state="50", checkin="20261217", nights="7", date_text="17.12.2026"):
    return f'''<table class="res"><tr><th>Заезд</th><th>Тур</th><th>Ночей</th>
    <th>Гостиница</th><th>Питание</th><th>Номер</th><th>Цена</th></tr>
    <tr data-state="{state}" data-checkin="{checkin}" data-nights="{nights}">
    <td class="sortie">{date_text}</td><td class="tour">Ground</td><td>{nights}</td>
    <td class="link-hotel">Hotel</td><td>BB</td><td>Standard</td><td class="td_price">1000 USD</td></tr></table>'''


@pytest.mark.parametrize("html, expected", [
    (result_html(), 1),
    (result_html(state="1"), 0),
    (result_html(state=""), 0),
    (result_html(checkin="bad", date_text="bad"), 0),
    (result_html(nights=""), 0),
    (result_html(nights="bad"), 0),
])
def test_samo_accepts_only_verified_country_and_stay(html, expected):
    assert len(engine().parse_html_results(html, criteria())) == expected


def test_conflicting_state_identifiers_are_rejected():
    html = result_html().replace('<tr data-state=', '<tr class="stateKey-1" data-state=')
    assert engine().parse_html_results(html, criteria()) == []


@pytest.mark.parametrize("region", ["Стамбул", "Белек", "Султанахмет"])
def test_known_foreign_regions_do_not_enter_maldives_results(region):
    offer = TourOffer(operator_name="Test", operator_role="competitor", hotel_name="Hotel",
                      hotel_normalized="hotel", hotel_resort=region, checkin_date=date(2026, 12, 17),
                      nights=7, price=1000, price_rub=83000)
    assert not offer_matches_criteria(offer, criteria())


@pytest.mark.asyncio
async def test_unexpected_source_page_is_saved_and_reported(tmp_path, monkeypatch):
    class Response:
        status_code = 200
        text = "<html><body>unexpected response</body></html>"

    class Client:
        async def fetch_get(self, *args, **kwargs):
            return Response()

    monkeypatch.chdir(tmp_path)
    with pytest.raises(SourceSearchError, match="таблица результатов не найдена"):
        await engine(Client()).search(criteria())
    snapshots = list((tmp_path / ".cache" / "samo_debug").glob("*.html"))
    assert len(snapshots) == 1
    assert snapshots[0].read_text(encoding="utf-8") == Response.text


@pytest.mark.asyncio
async def test_explicit_empty_result_ends_page_without_error(tmp_path, monkeypatch):
    class Response:
        status_code = 200
        text = '<div class="scrollto resultset">Нет данных. Уточните параметры поиска.</div>'

    class Client:
        async def fetch_get(self, *args, **kwargs):
            return Response()

    monkeypatch.chdir(tmp_path)
    assert await engine(Client())._paginate({}, criteria(), set(), []) == (0, False)
    assert not (tmp_path / ".cache" / "samo_debug").exists()


@pytest.mark.asyncio
async def test_repeated_samo_page_is_reported_as_incomplete(monkeypatch):
    html = result_html()
    start = html.index('<tr data-state=')
    row = html[start:html.index('</tr>', start) + len('</tr>')]
    html = html.replace(row, row * 100)

    class Response:
        status_code = 200
        text = html

    class Client:
        async def fetch_get(self, *args, **kwargs):
            return Response()

    async def no_wait(_):
        pass

    monkeypatch.setattr("travel_parser.engines.samo_engine.asyncio.sleep", no_wait)
    parser = engine(Client())
    await parser._paginate({}, criteria(), set(), [])
    assert "повторила предыдущую" in parser.partial_reason


def test_empty_message_outside_results_is_not_accepted():
    soup = BeautifulSoup('<div>Нет данных. Уточните параметры поиска.</div>', 'html.parser')
    assert not engine()._is_empty_result(soup)


@pytest.mark.asyncio
async def test_captcha_form_is_reported_as_captcha(monkeypatch):
    class Response:
        status_code = 200
        text = '<form id="captchaForm"><input name="antibot" type="text"></form>'

    class Client:
        async def fetch_get(self, *args, **kwargs):
            return Response()

    class Config:
        captcha_mode = "off"
        captcha_cooldown_delays_sec = []

    monkeypatch.setattr("travel_parser.engines.samo_engine.get_config", lambda: Config())
    with pytest.raises(CaptchaRequiredError, match="CAPTCHA"):
        await engine(Client())._paginate({}, criteria(), set(), [])


@pytest.mark.asyncio
async def test_browser_timeout_is_a_source_error(monkeypatch):
    parser = PlaywrightSamoEngine(engine().config, None)
    saved = []

    async def save_snapshot(page):
        saved.append(page)

    monkeypatch.setattr(playwright_engine, "_TABLE_WAIT_TIMEOUT_MS", 0)
    monkeypatch.setattr(parser, "_save_timeout_snapshot", save_snapshot)
    page = object()
    with pytest.raises(SourceSearchError, match="время ожидания"):
        await parser._wait_for_results_table(page, "https://example.com")
    assert saved == [page]


def test_unrelated_table_is_not_a_result_table():
    soup = BeautifulSoup('<table class="res"><tr><th>Currency</th></tr><tr><td>USD</td></tr></table>', 'html.parser')
    assert engine()._find_results_table(soup) is None


def test_default_reports_for_same_date_have_distinct_paths(tmp_path):
    exporter = ExcelReportExporter(str(tmp_path))
    args = dict(criteria=criteria(), summary=ComparisonSummary(), comparisons=[], all_offers=[])
    first = exporter.export_report(**args)
    second = exporter.export_report(**args)
    assert first != second and first.exists() and second.exists()


@pytest.mark.parametrize("update", [{"StartDate": None}, {"DurationInNight": None}, {"DurationInNight": 0}])
def test_panteon_rejects_missing_stay_data(update):
    parser = PanteonCanaryEngine(OperatorConfig(
        id="panteon", name="Panteon", role="competitor", engine_type="panteon_canary",
        base_url="https://example.com",
    ), None)
    item = {"StartDate": "2026-12-17T00:00:00", "DurationInNight": 7,
            "Price": 1000, "Services": [{"Hotel": {"Value": "Hotel"}}]}
    item.update(update)
    assert parser._parse_item_to_offers(item, criteria(), "USD") == []
