from datetime import date

import pytest

from travel_parser.config import AppConfig
from travel_parser.domain.enums import OperatorRole
from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.exceptions import IncompleteRunError
from travel_parser.orchestrator import TravelParserOrchestrator


class EmptyEngine:
    operator_id = "empty"
    operator_name = "Empty source"

    async def search(self, criteria):
        return []


class SuccessfulEngine:
    def __init__(self, index: int):
        self.operator_id = f"successful-{index}"
        self.operator_name = f"Successful source {index}"

    async def search(self, criteria):
        return [
            TourOffer(
                operator_name=self.operator_name,
                operator_role=OperatorRole.COMPETITOR,
                hotel_name=f"Hotel {self.operator_id}",
                hotel_normalized=f"hotel {self.operator_id}",
                checkin_date=criteria.checkin_date_from,
                nights=criteria.nights_from,
                price=1000,
                currency="USD",
                price_rub=83000,
            )
        ]


class EmployerSuccessfulEngine(SuccessfulEngine):
    def __init__(self):
        super().__init__(0)
        self.operator_id = "maldives_bonus"
        self.operator_name = "Maldives Bonus"


class EmployerEmptyEngine(EmptyEngine):
    operator_id = "maldives_bonus"
    operator_name = "Maldives Bonus"


@pytest.mark.asyncio
async def test_strict_run_does_not_publish_incomplete_report(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[],
        reports_dir=str(tmp_path),
        use_cbr_rate=False,
        require_all_operators=True,
    )
    orchestrator = TravelParserOrchestrator(config)
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: [EmptyEngine()])
    exported = False

    def forbidden_export(**kwargs):
        nonlocal exported
        exported = True

    monkeypatch.setattr(orchestrator.exporter, "export_report", forbidden_export)
    with pytest.raises(IncompleteRunError, match="Empty source"):
        await orchestrator.run(
            SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
        )
    assert exported is False


@pytest.mark.asyncio
async def test_report_is_published_when_six_of_seven_sources_succeed(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[],
        reports_dir=str(tmp_path),
        use_cbr_rate=False,
        require_all_operators=True,
        minimum_successful_operators=6,
    )
    orchestrator = TravelParserOrchestrator(config)
    engines = [EmployerSuccessfulEngine(), *[SuccessfulEngine(index) for index in range(5)], EmptyEngine()]
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: engines)
    report_path = tmp_path / "partial.xlsx"
    monkeypatch.setattr(
        orchestrator.exporter,
        "export_report",
        lambda **kwargs: report_path,
    )

    result_path, summary, _, offers = await orchestrator.run(
        SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
    )

    assert result_path == report_path
    assert len(offers) == 6
    assert summary.source_statuses["Empty source"].startswith("Ошибка:")


@pytest.mark.asyncio
async def test_report_is_blocked_when_only_five_of_seven_sources_succeed(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[],
        reports_dir=str(tmp_path),
        use_cbr_rate=False,
        require_all_operators=True,
        minimum_successful_operators=6,
    )
    orchestrator = TravelParserOrchestrator(config)
    engines = [SuccessfulEngine(index) for index in range(5)] + [
        EmptyEngine(),
        type("SecondEmptyEngine", (EmptyEngine,), {"operator_id": "empty-2", "operator_name": "Empty source 2"})(),
    ]
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: engines)
    exported = False

    def forbidden_export(**kwargs):
        nonlocal exported
        exported = True

    monkeypatch.setattr(orchestrator.exporter, "export_report", forbidden_export)
    with pytest.raises(IncompleteRunError):
        await orchestrator.run(
            SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
        )
    assert exported is False


@pytest.mark.asyncio
async def test_two_sources_publish_when_maldives_bonus_succeeds(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[], reports_dir=str(tmp_path), use_cbr_rate=False,
        require_all_operators=True, minimum_successful_operators=2,
    )
    orchestrator = TravelParserOrchestrator(config)
    engines = [EmployerSuccessfulEngine(), SuccessfulEngine(1)]
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: engines)
    report_path = tmp_path / "two-sources.xlsx"
    monkeypatch.setattr(orchestrator.exporter, "export_report", lambda **kwargs: report_path)

    result_path, _, _, offers = await orchestrator.run(
        SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
    )

    assert result_path == report_path
    assert len(offers) == 2


@pytest.mark.asyncio
async def test_report_is_blocked_without_maldives_bonus(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[], reports_dir=str(tmp_path), use_cbr_rate=False,
        require_all_operators=True, minimum_successful_operators=2,
    )
    orchestrator = TravelParserOrchestrator(config)
    engines = [EmployerEmptyEngine(), SuccessfulEngine(1), SuccessfulEngine(2)]
    monkeypatch.setattr(orchestrator.registry, "get_all_engines", lambda: engines)
    monkeypatch.setattr(
        orchestrator.exporter,
        "export_report",
        lambda **kwargs: pytest.fail("Отчёт без Maldives Bonus не должен создаваться"),
    )

    with pytest.raises(IncompleteRunError, match="Maldives Bonus"):
        await orchestrator.run(
            SearchCriteria(checkin_date_from=date(2026, 10, 1), nights_from=7, nights_to=7)
        )
