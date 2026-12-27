"""Асинхронный оркестратор, координирующий парсинг туроператоров, сравнение и формирование отчетов."""
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from travel_parser.config import AppConfig, get_config
from travel_parser.domain.models import (
    ComparisonSummary,
    PriceComparisonRow,
    SearchCriteria,
    TourOffer,
)
from travel_parser.domain.enums import Currency
from travel_parser.engines.base import BaseEngine
from travel_parser.engines.registry import EngineRegistry
from travel_parser.services.comparator import TourPriceComparator
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.utils.http_client import ResilientHttpClient
from travel_parser.utils.logger import logger
from travel_parser.services.normalizer import load_mappings
from travel_parser.utils.currency import get_cbr_rate
from travel_parser.exceptions import IncompleteRunError

DEFAULT_SEARCH_TIMEOUT_SEC = 1200.0


class TravelParserOrchestrator:
    """Координирует сбор данных, сравнение и экспорт."""

    def __init__(self, config: Optional[AppConfig] = None) -> None:
        self.config = config or get_config()
        load_mappings("mappings.yaml")
        
        self.http_client = ResilientHttpClient(
            timeout=120.0,
            max_retries=2,
            verify_ssl=self.config.verify_ssl,
            proxy=self.config.http_proxy,
        )
        self.registry = EngineRegistry(http_client=self.http_client)
        self.registry.initialize_from_configs(self.config.operators)
        self.comparator = TourPriceComparator()
        self.exporter = ExcelReportExporter(output_dir=self.config.reports_dir)

    async def run(
        self,
        criteria: Optional[SearchCriteria] = None,
        operator_ids: Optional[List[str]] = None,
        output_filename: Optional[str] = None,
        with_links: bool = True,
        progress_callback: Optional[Callable[[str, str, int], None]] = None,
    ) -> Tuple[Path, ComparisonSummary, List[PriceComparisonRow], List[TourOffer]]:
        """Собирает данные операторов и формирует Excel-отчёт."""
        try:
            return await self._run(criteria, operator_ids, output_filename, with_links, progress_callback)
        finally:
            await self._close_resources(self.registry.get_all_engines())

    async def _run(
        self,
        criteria: Optional[SearchCriteria],
        operator_ids: Optional[List[str]],
        output_filename: Optional[str],
        with_links: bool,
        progress_callback: Optional[Callable[[str, str, int], None]],
    ) -> Tuple[Path, ComparisonSummary, List[PriceComparisonRow], List[TourOffer]]:
        def progress(name: str, status: str, count: int = 0) -> None:
            if progress_callback:
                try:
                    progress_callback(name, status, count)
                except Exception:
                    logger.exception("Progress callback failed")

        search_criteria = criteria or self.config.default_criteria
        search_criteria = search_criteria.model_copy(update={"currency": Currency.USD})
        start_time = datetime.now()

        if getattr(self.config, "use_cbr_rate", True):
            search_criteria = search_criteria.model_copy(
                update={
                    "usd_to_rub_rate": await asyncio.to_thread(
                        get_cbr_rate, "USD", fallback=self.config.usd_to_rub_rate
                    )
                }
            )
        logger.info(f"Курс USD/RUB для сравнения: {search_criteria.usd_to_rub_rate}")

        logger.info("=" * 70)
        logger.info(f"Starting Travel Parser Orchestrator at {start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info(
            f"Target: {search_criteria.destination_country} | Dates: {search_criteria.checkin_date_from} "
            f"| Nights: {search_criteria.nights_from} | Adults: {search_criteria.adults}"
        )
        if search_criteria.hotel_name_filter:
            logger.info(f"Hotel Filter: '{search_criteria.hotel_name_filter}'")
        if search_criteria.tour_name_filter:
            logger.info(f"Tour Filter: '{search_criteria.tour_name_filter}'")
        logger.info("=" * 70)

        all_engines = self.registry.get_all_engines()
        if operator_ids:
            active_engines = [e for e in all_engines if e.operator_id in operator_ids]
        else:
            active_engines = all_engines

        logger.info(f"Active engines ({len(active_engines)}): {[e.operator_name for e in active_engines]}")

        semaphore = asyncio.Semaphore(self.config.max_concurrency)

        async def _fetch_with_semaphore(engine: BaseEngine) -> tuple[BaseEngine, List[TourOffer], Optional[str]]:
            async with semaphore:
                progress(engine.operator_name, "running")
                try:
                    engine_config = getattr(engine, "config", None)
                    timeout_sec = getattr(engine_config, "timeout_sec", 60.0)
                    configured_search_timeout = getattr(
                        engine_config, "search_timeout_sec", None
                    )
                    engine_timeout = (
                        float(configured_search_timeout)
                        if configured_search_timeout is not None
                        else max(
                            DEFAULT_SEARCH_TIMEOUT_SEC,
                            timeout_sec * 4,
                        )
                    )
                    if getattr(engine_config, "continue_while_progress", False):
                        logger.info(
                            "{}: continue collecting while progress is made, "
                            "up to the {}-second search limit.",
                            engine.operator_name,
                            int(engine_timeout),
                        )
                    eng_offers = await asyncio.wait_for(
                        engine.search(search_criteria), timeout=engine_timeout
                    )
                    if not eng_offers:
                        reason = "источник вернул 0 подходящих предложений"
                        logger.error(f"✗ {engine.operator_name}: {reason}")
                        progress(engine.operator_name, "failed")
                        return engine, [], reason
                    if getattr(engine, "partial_reason", None):
                        logger.info("{}: получено {} предложений", engine.operator_name, len(eng_offers))
                        progress(engine.operator_name, "partial", len(eng_offers))
                        return engine, eng_offers, engine.partial_reason
                    else:
                        logger.info(f"✓ {engine.operator_name}: fetched {len(eng_offers)} offers")
                        progress(engine.operator_name, "done", len(eng_offers))
                    return engine, eng_offers, None
                except asyncio.TimeoutError:
                    reason = f"общий таймаут поиска ({engine_timeout:.0f} сек.)"
                    logger.error(f"✗ {engine.operator_name}: {reason}")
                    progress(engine.operator_name, "failed")
                    return engine, [], reason
                except Exception as err:
                    logger.error(f"✗ {engine.operator_name}: error during search -> {err}", exc_info=True)
                    progress(engine.operator_name, "failed")
                    return engine, [], str(err)

        tasks = [_fetch_with_semaphore(eng) for eng in active_engines]
        results = await asyncio.gather(*tasks, return_exceptions=False)

        all_offers: List[TourOffer] = []
        source_statuses: dict[str, str] = {}
        failures: dict[str, str] = {}
        for engine, batch, error in results:
            all_offers.extend(batch)
            if error:
                failures[engine.operator_name] = error
                source_statuses[engine.operator_name] = (
                    f"Частично: {len(batch)} предложений; {error}"
                    if batch else f"Ошибка: {error}"
                )
                continue
            source_statuses[engine.operator_name] = f"OK: {len(batch)} предложений"

        successful_sources = len(active_engines) - len(failures)
        required_sources = min(
            self.config.minimum_successful_operators,
            len(active_engines),
        )
        employer_engine = next(
            (
                engine
                for engine in active_engines
                if engine.operator_id == "maldives_bonus"
            ),
            None,
        )
        employer_failed = (
            employer_engine is None
            or employer_engine.operator_name in failures
        )
        competitor_success = any(
            engine.operator_id != "maldives_bonus"
            and not error
            and bool(batch)
            for engine, batch, error in results
        )
        strict_run_incomplete = (
            employer_failed
            or not competitor_success
            or successful_sources < required_sources
        )
        if self.config.require_all_operators and strict_run_incomplete:
            raise IncompleteRunError(failures)

        logger.info(f"Consolidated total of {len(all_offers)} tour offers from all operators")

        progress("", "report")
        comparisons, summary = await asyncio.to_thread(self.comparator.compare, all_offers)
        summary.source_statuses = source_statuses
        summary.usd_to_rub_rate = search_criteria.usd_to_rub_rate

        report_path = await asyncio.to_thread(self.exporter.export_report,
            criteria=search_criteria,
            summary=summary,
            comparisons=comparisons,
            all_offers=all_offers,
            filename=output_filename,
            with_links=with_links,
        )

        elapsed = (datetime.now() - start_time).total_seconds()
        logger.info("=" * 70)
        logger.info(f"Completed in {elapsed:.2f}s | Report: {report_path.resolve()}")
        logger.info(
            f"KPIs -> Total Offers: {summary.total_offers_parsed} | Matched: {summary.total_matched_comparisons} | "
            f"Employer Wins: {summary.employer_cheaper_count} ({summary.employer_advantage_percent}%)"
        )
        logger.info("=" * 70)

        return report_path, summary, comparisons, all_offers

    async def _close_resources(self, engines: List[BaseEngine]) -> None:
        try:
            for engine in engines:
                close = getattr(engine, "close", None)
                if close:
                    await close()
        finally:
            await self.http_client.close()

    async def test_all_connections(self) -> dict[str, bool]:
        """Проверка работоспособности соединений со всеми зарегистрированными операторами."""
        logger.info("Starting health check probes for all operators...")
        engines = self.registry.get_all_engines()
        health_results: dict[str, bool] = {}

        async def _check(eng: BaseEngine):
            ok = await eng.check_health()
            health_results[eng.operator_name] = ok

        await asyncio.gather(*[_check(eng) for eng in engines])
        await self.http_client.close()
        return health_results
