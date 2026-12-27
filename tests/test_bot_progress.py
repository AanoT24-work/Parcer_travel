import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message

from travel_parser.bot.handlers import ActiveSearch, _active_searches, _render_progress, stop_active_search
from travel_parser.config import AppConfig
from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.orchestrator import TravelParserOrchestrator
from travel_parser.utils.logger import logger


@pytest.mark.asyncio
async def test_progress_shows_completed_sources_and_escapes_names():
    task = asyncio.current_task()
    search = ActiveSearch(1, 2, task, statuses={"A & B": ("done", 12), "C": ("running", 0)})
    text = _render_progress(search)
    assert "1 из 2" in text
    assert "Получено предложений: 12" in text
    assert "A &amp; B" in text


@pytest.mark.asyncio
async def test_only_owner_can_stop_active_search():
    task = asyncio.create_task(asyncio.sleep(60))
    message = Message(message_id=1, date=datetime.now(), chat=Chat(id=33, type="private"))
    _active_searches["test"] = ActiveSearch(10, 33, task)
    try:
        other = SimpleNamespace(data="stop_run:test", from_user=SimpleNamespace(id=11),
                                message=message, answer=AsyncMock())
        await stop_active_search(other)
        assert not task.cancelling()
        owner = SimpleNamespace(data="stop_run:test", from_user=SimpleNamespace(id=10),
                                message=message, answer=AsyncMock())
        await stop_active_search(owner)
        assert task.cancelling()
        await asyncio.gather(task, return_exceptions=True)
    finally:
        _active_searches.pop("test", None)
        task.cancel()


@pytest.mark.asyncio
async def test_cancelling_run_closes_resources_without_export(monkeypatch, tmp_path):
    started = asyncio.Event()
    events = []

    class Engine:
        operator_id = "test"
        operator_name = "Test"
        closed = False

        async def search(self, criteria):
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                return [object()]

        async def close(self):
            self.closed = True

    config = AppConfig(operators=[], reports_dir=str(tmp_path), use_cbr_rate=False)
    orchestrator = TravelParserOrchestrator(config)
    engine = Engine()
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: [engine])
    monkeypatch.setattr(orchestrator.exporter, "export_report", lambda **kw: pytest.fail("unexpected export"))
    task = asyncio.create_task(orchestrator.run(
        SearchCriteria(), progress_callback=lambda *event: events.append(event)
    ))
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert engine.closed
    assert ("Test", "running", 0) in events


@pytest.mark.asyncio
async def test_partial_source_is_reported_in_progress_and_kept_in_report(monkeypatch, tmp_path):
    events = []

    class PartialEngine:
        operator_id = "test"
        operator_name = "Test"
        partial_reason = "connection failure"

        async def search(self, criteria):
            return [TourOffer(operator_name="Test", operator_role="competitor",
                              hotel_name="Hotel", hotel_normalized="hotel",
                              checkin_date=criteria.checkin_date_from, nights=criteria.nights_from,
                              price=100, price_rub=8300)]

    config = AppConfig(operators=[], reports_dir=str(tmp_path), use_cbr_rate=False,
                       require_all_operators=False)
    orchestrator = TravelParserOrchestrator(config)
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: [PartialEngine()])
    monkeypatch.setattr(orchestrator.exporter, "export_report", lambda **kw: tmp_path / "partial.xlsx")
    messages = []
    sink = logger.add(lambda message: messages.append(message.record["message"]))
    try:
        _, summary, _, offers = await orchestrator.run(
            SearchCriteria(), progress_callback=lambda *event: events.append(event)
        )
    finally:
        logger.remove(sink)
    assert len(offers) == summary.total_offers_parsed == 1
    assert ("Test", "partial", 1) in events
    assert summary.source_statuses["Test"] == "Частично: 1 предложений; connection failure"
    assert all("connection failure" not in message for message in messages)
    assert all("частичн" not in message.lower() for message in messages)
