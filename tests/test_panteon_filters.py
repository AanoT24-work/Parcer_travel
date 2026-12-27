from datetime import date
from types import SimpleNamespace

import pytest

from travel_parser.domain.models import OperatorConfig, SearchCriteria
from travel_parser.engines.panteon_engine import PanteonCanaryEngine, _is_selected_maldives_program
from travel_parser.exceptions import SourceSearchError
from travel_parser.utils.http_client import ResilientHttpClient


@pytest.mark.parametrize("name, expected", [
    ("Наземное обслуживание. Основные цены.", True),
    ("Наземное обслуживание. Отели Deluxe.", True),
    ("Наземное обслуживание. Adaaran, Furaveri, Sun Siyam, Villa Hotels.", True),
    ("Для расчёта сплитов (без трансфера)", False),
    ("Промо. Наземное обслуживание. Основные цены.", False),
])
def test_selects_only_requested_maldives_programs(name, expected):
    assert _is_selected_maldives_program(name) is expected


def engine():
    return PanteonCanaryEngine(
        OperatorConfig(
            id="panteon",
            name="Panteon",
            role="competitor",
            engine_type="panteon_canary",
            base_url="https://example.com/api",
        ),
        http_client=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("statuses, expected_calls, expected_status", [
    ([500, 500, 500, 200], 4, 200),
    ([500, 503, 429, 500, 200], 4, 500),
    ([400, 200], 1, 400),
])
async def test_panteon_retries_transient_http_errors(monkeypatch, statuses, expected_calls, expected_status):
    class Transport:
        calls = 0

        async def get(self, *args, **kwargs):
            status = statuses[self.calls]
            self.calls += 1
            return SimpleNamespace(status_code=status, headers={})

    async def no_wait(delay):
        pass

    transport = Transport()
    client = ResilientHttpClient()
    monkeypatch.setattr(client, "get_async_client", lambda: transport)
    subject = engine()
    subject.http_client = client
    monkeypatch.setattr("travel_parser.utils.http_client.asyncio.sleep", no_wait)
    response = await subject._fetch_search("https://example.com", params={}, headers={})
    assert transport.calls == expected_calls
    assert response.status_code == expected_status


def item(with_flight=False):
    services = [
        {
            "Hotel": {"Value": "Test Hotel"},
            "City": {"Value": "Male"},
            "Stars": {"Value": "5*"},
            "HotelDetails": [{"Cost": 0, "RoomCategory": {"Value": "Deluxe"}, "Pansion": {"Value": "BB"}}],
        }
    ]
    if with_flight:
        services.append({"Flight": {"Value": "SU"}, "Aircraft": {"Value": "B777"}})
    return {
        "Key": 42,
        "Name": "Ground service",
        "Price": 1000,
        "StartDate": "2026-10-01T00:00:00",
        "DurationInNight": 7,
        "Services": services,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("after_success", [False, True])
@pytest.mark.parametrize("failure", ["bad JSON", "bad structure", "HTTP failure"])
async def test_invalid_panteon_response_is_not_reported_as_complete(monkeypatch, after_success, failure):
    class Response:
        status_code = 200

        def __init__(self, valid):
            self.valid = valid

        def json(self):
            if not self.valid:
                if failure == "bad JSON":
                    raise ValueError(failure)
                return {"error": failure}
            result = item()
            result['Services'][0]['Hotel']['Key'] = 1
            return {"Result": [result]}

    class Client:
        async def fetch_get(self, url, params=None, **kwargs):
            valid = after_success and params['PageNumber'] == 1
            if not valid and failure == "HTTP failure":
                raise SourceSearchError(failure)
            return Response(valid)

    async def no_wait(delay):
        pass

    monkeypatch.setattr("travel_parser.engines.panteon_engine.asyncio.sleep", no_wait)
    config = OperatorConfig(
        id="panteon", name="Panteon", role="competitor", engine_type="panteon_canary",
        base_url="https://example.com", state_id_map={"Мальдивы": "960"},
        town_from_id_map={"Без перелета": "-1"}, default_params={"Tours": "100004549"},
    )
    subject = PanteonCanaryEngine(config, Client())
    criteria = SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, max_pages=3)
    if after_success:
        offers = await subject.search(criteria)
        assert len(offers) == 1
        assert subject.partial_reason
    else:
        with pytest.raises(SourceSearchError):
            await subject.search(criteria)


def test_panteon_uses_actual_date_and_nights_and_rejects_flight():
    criteria = SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
    offers = engine()._parse_item_to_offers(item(), criteria, "USD")
    assert len(offers) == 1
    assert offers[0].checkin_date == date(2026, 10, 1)
    assert offers[0].nights == 7
    assert offers[0].includes_flight is False
    assert offers[0].places_status is None
    assert engine()._parse_item_to_offers(item(with_flight=True), criteria, "USD") == []


def test_panteon_keeps_selected_ground_program_with_technical_transfer_service():
    criteria = SearchCriteria(checkin_date_from=date(2026, 10, 1))
    data = item()
    data['Services'].append({'ServiceName': 'трансфер', 'IsDeleted': False, 'IsNotCalculate': False})
    offers=engine()._parse_item_to_offers(data, criteria, 'USD')
    assert len(offers) == 1
    assert offers[0].includes_transfer is True


def test_panteon_offer_link_selects_its_hotel_and_program():
    criteria = SearchCriteria(checkin_date_from=date(2026, 10, 1))
    data = item()
    data['Services'][0]['Hotel']['Key'] = 123
    offers = engine()._parse_item_to_offers(data, criteria, 'USD',
        'https://booking.panteon.ru/Canary#/adultCount=2&tours=1,2')
    assert 'hotels=123' in offers[0].url
    assert 'tours=42' in offers[0].url


def test_panteon_browser_link_reproduces_search_parameters():
    config = OperatorConfig(
        id="panteon",
        name="Panteon",
        role="competitor",
        engine_type="panteon_canary",
        base_url="https://api.panteon.ru:9010/TourSearchOwin325",
    )
    search = SearchCriteria(
        destination_country="Мальдивы",
        departure_city="Москва",
        checkin_date_from=date(2026, 9, 7),
        checkin_date_to=date(2026, 9, 7),
        nights_from=7,
        nights_to=7,
        adults=2,
    )
    url = PanteonCanaryEngine(config, None)._build_browser_search_url(
        criteria=search,
        country_key=960,
        departure_city_key=-1,
        api_params={
            "CityIds": -1,
            "TourType": -1,
            "Durations": ["8"],
            "AviaQuota": 7,
            "HotelQuota": 7,
            "BusTransferQuota": 7,
            "RailwayTransferQuota": 7,
            "Hotel": [17508],
            "Tour": ["100004549"],
        },
        currency="USD",
    )

    assert url.startswith("https://booking.panteon.ru/Canary#/")
    assert "dates=07.09.2026" in url
    assert "durations=8" in url
    assert "adultCount=2" in url
    assert "hotels=17508" in url
    assert "tours=100004549" in url


class FakeResponse:
    status_code = 200

    def json(self):
        return {"Result": [item()], "AdditionalInfo": {}}


class FakeClient:
    def __init__(self):
        self.params = None
        self.url = None
        self.headers = None

    async def fetch_get(self, url, params=None, **kwargs):
        self.url = url
        self.params = params
        self.headers = kwargs.get("headers")
        return FakeResponse()


@pytest.mark.asyncio
async def test_panteon_query_matches_canary_route_parameters():
    client = FakeClient()
    config = OperatorConfig(
        id="panteon",
        name="Panteon",
        role="competitor",
        engine_type="panteon_canary",
        base_url="https://example.com/api",
        state_id_map={"Мальдивы": "960"},
        town_from_id_map={"Москва": "-1"},
        default_params={"Tours": "100004550,100004549,100006612"},
    )
    search = SearchCriteria(
        destination_country="Мальдивы",
        departure_city="Москва",
        checkin_date_from=date(2026, 9, 4),
        checkin_date_to=date(2026, 9, 8),
        nights_from=5,
        nights_to=5,
        max_pages=1,
    )
    await PanteonCanaryEngine(config, client).search(search)
    assert client.params["DepartureCityKeys"] == -1
    assert client.params["DestinationType"] == 1
    assert client.params["DestinationKey"] == 960
    assert client.params["Dates"] == [
        "04.09.2026", "05.09.2026", "06.09.2026", "07.09.2026", "08.09.2026"
    ]
    assert client.params["Durations"] == ["6"]
    assert client.params["Tour"] == ["100004550", "100004549", "100006612"]
    assert client.url.endswith("/TourForWeb/search/simple")
    assert client.headers["Accept"] == "application/json, text/plain, */*"


class HotelDiscoveryResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class HotelDiscoveryClient:
    def __init__(self):
        self.calls = []

    async def fetch_get(self, url, params=None, **kwargs):
        self.calls.append(params)
        if len(self.calls) == 1:
            return HotelDiscoveryResponse({
                "Result": [],
                "SecondaryFiltersResult": {
                    "Hotels": [{"Key": 17508, "Name": "Kandima Maldives"}],
                },
            })
        matched = item()
        matched["Services"][0]["Hotel"].update({"Key": 17508, "Value": "Kandima Maldives"})
        return HotelDiscoveryResponse({"Result": [matched], "AdditionalInfo": {}})


@pytest.mark.asyncio
async def test_panteon_resolves_normalized_hotel_name_to_server_filter():
    config = OperatorConfig(
        id="panteon",
        name="Panteon",
        role="competitor",
        engine_type="panteon_canary",
        base_url="https://example.com/api",
        state_id_map={"Мальдивы": "960"},
        town_from_id_map={"Москва": "-1"},
        default_params={"Tours": "100004550"},
    )
    search = SearchCriteria(
        destination_country="Мальдивы",
        departure_city="Москва",
        checkin_date_from=date(2026, 10, 1),
        nights_from=7,
        nights_to=7,
        hotel_name_filter="Kandima",
        max_pages=1,
    )
    client = HotelDiscoveryClient()

    subject = PanteonCanaryEngine(config, client)
    offers = await subject.search(search)

    assert client.calls[0].get("Hotel") is None
    assert client.calls[1]["Hotel"] == [17508]
    assert len(offers) == 1
    assert offers[0].hotel_name == "Kandima Maldives"
    assert "лимит 1 страниц" in subject.partial_reason


class PagedResponse:
    status_code = 200

    def __init__(self, result):
        self._result = result

    def json(self):
        return {"Result": self._result, "AdditionalInfo": {}}


class PagedClient:
    async def fetch_get(self, url, params=None, **kwargs):
        page = params["PageNumber"]
        if page <= 3:
            page_item = item()
            page_item["Key"] = page
            page_item["Services"][0]["Hotel"]["Key"] = page
            page_item["Services"][0]["Hotel"]["Value"] = f"Unrelated Hotel {page}"
            return PagedResponse([page_item])
        if page == 4:
            page_item = item()
            page_item["Key"] = 4
            page_item["Services"][0]["Hotel"]["Key"] = 4
            page_item["Services"][0]["Hotel"]["Value"] = "Ellaidhoo Maldives by Cinnamon 4*"
            return PagedResponse([page_item])
        return PagedResponse([])


@pytest.mark.asyncio
async def test_panteon_does_not_stop_before_filtered_hotel_on_later_page():
    config = OperatorConfig(
        id="panteon",
        name="Panteon",
        role="competitor",
        engine_type="panteon_canary",
        base_url="https://example.com/api",
        state_id_map={"Мальдивы": "960"},
        town_from_id_map={"Москва": "-1"},
        default_params={"Tours": "100004550"},
    )
    search = SearchCriteria(
        destination_country="Мальдивы",
        departure_city="Москва",
        checkin_date_from=date(2026, 10, 1),
        nights_from=7,
        nights_to=7,
        hotel_name_filter="Ellaidhoo Maldives by Cinnamon 4*",
        max_pages=5,
    )

    with pytest.raises(SourceSearchError, match="ID"):
        await PanteonCanaryEngine(config, PagedClient()).search(search)
