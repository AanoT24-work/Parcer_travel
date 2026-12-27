from types import SimpleNamespace

import httpx
import pytest

from travel_parser.domain.models import OperatorConfig
from travel_parser.engines.playwright_engine import PlaywrightSamoEngine
from travel_parser.exceptions import SourceSearchError
from travel_parser.utils.http_client import ResilientHttpClient


@pytest.mark.asyncio
@pytest.mark.parametrize("verify_ssl", [True, False])
async def test_browser_and_http_use_the_configured_certificate_policy(verify_ssl):
    class Browser:
        async def new_context(self, **kwargs):
            return kwargs

    client = ResilientHttpClient(verify_ssl=verify_ssl)
    config = OperatorConfig(id="test", name="Test", role="competitor",
                            engine_type="playwright_samo", base_url="https://example.com")
    engine = PlaywrightSamoEngine(config, client)
    context = await engine._get_context(Browser())
    assert context["ignore_https_errors"] is (not verify_ssl)
    assert client.get_sync_session().verify is verify_ssl
    await client.close()


def test_http_client_verifies_certificates_by_default():
    assert ResilientHttpClient().verify_ssl is True


@pytest.mark.asyncio
async def test_network_errors_use_four_attempts_including_fallback(monkeypatch):
    calls = []

    class Transport:
        async def get(self, *args, **kwargs):
            calls.append("async")
            raise httpx.ConnectError("offline")

    def fallback(*args):
        calls.append("fallback")
        return SimpleNamespace(status_code=200)

    async def no_wait(delay):
        pass

    client = ResilientHttpClient()
    monkeypatch.setattr(client, "get_async_client", lambda: Transport())
    monkeypatch.setattr(client, "_sync_get_fallback", fallback)
    monkeypatch.setattr("travel_parser.utils.http_client.asyncio.sleep", no_wait)
    response = await client.fetch_get("https://example.com")
    assert response.status_code == 200
    assert calls == ["async", "async", "async", "fallback"]


def test_sync_fallback_requests_uncompressed_response(monkeypatch):
    seen = {}

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            seen.update(headers)
            return SimpleNamespace(status_code=200, headers={}, content=b"ok", url=url)

    client = ResilientHttpClient()
    monkeypatch.setattr(client, "get_sync_session", lambda: Session())
    response = client._sync_get_fallback("https://example.com", None, {"User-Agent": "test"}, 30)
    assert response.status_code == 200
    assert seen["Accept-Encoding"] == "identity"
    assert seen["User-Agent"] == "test"


@pytest.mark.asyncio
@pytest.mark.parametrize("statuses, succeeds, expected", [
    ([500, 503, 429, 200], True, 4),
    ([500, 500, 500, 500], False, 4),
    ([403], False, 1),
])
async def test_playwright_retries_transient_statuses(monkeypatch, statuses, succeeds, expected):
    class Page:
        calls = 0

        async def goto(self, *args, **kwargs):
            status = statuses[self.calls]
            self.calls += 1
            return SimpleNamespace(status=status)

    async def no_wait(delay):
        pass

    config = OperatorConfig(id="test", name="Test", role="competitor",
                            engine_type="playwright_samo", base_url="https://example.com")
    engine = PlaywrightSamoEngine(config, None)
    page = Page()
    monkeypatch.setattr("travel_parser.engines.playwright_engine.asyncio.sleep", no_wait)
    if succeeds:
        await engine._navigate_with_retries(page, "https://example.com")
    else:
        with pytest.raises(SourceSearchError):
            await engine._navigate_with_retries(page, "https://example.com")
    assert page.calls == expected
