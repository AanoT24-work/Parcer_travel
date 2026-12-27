from datetime import date

import openpyxl
import pytest

from travel_parser.domain.enums import ComparisonWinner, OperatorRole
from travel_parser.domain.models import ComparisonSummary, SearchCriteria, TourOffer
from travel_parser.cli import _parse_cli_date
from travel_parser.bot.handlers import _visible_comparison_metrics
from travel_parser.services.comparator import TourPriceComparator
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.services.validator import offer_matches_criteria
from travel_parser.services.normalizer import normalize_meal_type


def offer(**updates):
    values = dict(
        operator_name="Operator",
        operator_role=OperatorRole.COMPETITOR,
        hotel_name="Hotel 5*",
        hotel_normalized="hotel",
        hotel_stars="5*",
        tour_name="Ground service",
        checkin_date=date(2026, 10, 1),
        nights=7,
        room_type="Deluxe",
        meal_type="BB",
        price=1000,
        currency="USD",
        price_rub=83000,
        url="https://example.com/search?x=1&y=2",
        includes_flight=False,
        includes_transfer=False,
        is_promo=False,
    )
    values.update(updates)
    return TourOffer(**values)


def criteria():
    return SearchCriteria(
        checkin_date_from=date(2026, 10, 1),
        checkin_date_to=date(2026, 10, 1),
        nights_from=7,
        nights_to=7,
        meal_filter="BB",
        stars_filter="5*",
    )


def test_cli_accepts_customer_date_format_and_legacy_iso_format():
    assert _parse_cli_date("04.09.2026") == date(2026, 9, 4)
    assert _parse_cli_date("2026-09-04") == date(2026, 9, 4)


def test_final_validator_rejects_mismatches_and_promos_but_trusts_query_transport_filters():
    assert offer_matches_criteria(offer(), criteria())
    assert not offer_matches_criteria(offer(nights=8), criteria())
    assert not offer_matches_criteria(offer(checkin_date=date(2026, 10, 2)), criteria())
    assert offer_matches_criteria(offer(includes_flight=True), criteria())
    assert offer_matches_criteria(offer(includes_transfer=True), criteria())
    assert not offer_matches_criteria(offer(tour_name="PROMO tour"), criteria())
    assert offer_matches_criteria(
        offer(tour_name="Мальдивы: наземное обслуживание", price_type="mdv_130_promo"),
        criteria(),
    )
    assert offer_matches_criteria(offer(price_type="DOMESTIC(BT)"), criteria())
    assert offer_matches_criteria(offer(tour_name="Внутренний перелет + лодка"), criteria())
    assert not offer_matches_criteria(offer(price_type="SALE239-MLD"), criteria())
    assert not offer_matches_criteria(offer(tour_name="Early Booking Maldives"), criteria())


@pytest.mark.parametrize("label, expected", [
    ("AI - Standard", "AI"), ("AI - Premium", "AI PREMIUM"),
    ("All Inclusive Plus", "AI PLUS"), ("FB - Plus", "FB PLUS"),
    ("AI - Dine Around", "AI DINE AROUND"), ("UAI", "AI ULTRA"),
])
def test_board_plan_modifiers_survive_normalization(label, expected):
    assert normalize_meal_type(label) == expected
    assert normalize_meal_type(expected) == expected


@pytest.mark.parametrize("updates", [
    {"meal_type": "BB + Transfer"},
    {"raw_metadata": {"raw_meal": "BB + Transfer"}},
    {"tour_name": "Мальдивы. Только Отель и трансфер. Другие рынки"},
    {"price_type": "Мале-24-Лодка"},
])
def test_final_validator_does_not_repeat_query_level_transport_filter(updates):
    search=criteria().model_copy(update={"meal_filter":None})
    assert offer_matches_criteria(offer(**updates), search)


def test_final_validator_still_rejects_early_booking():
    assert not offer_matches_criteria(
        offer(tour_name="Мальдивы: Наземное обслуживание EB"), criteria()
    )


def test_explicit_without_transfer_is_allowed():
    assert offer_matches_criteria(offer(tour_name="Hotel without transfer"), criteria())


def test_close_minimum_stays_in_comparison_despite_large_maximum():
    employer = offer(
        operator_name="Employer",
        operator_role=OperatorRole.EMPLOYER,
        price=1000,
        price_rub=83000,
    )
    close = offer(operator_name="Close", price=990, price_rub=82170)
    incompatible = offer(operator_name="Wrong", price=7000, price_rub=581000)
    rows, _ = TourPriceComparator().compare([employer, close, incompatible])
    assert len(rows) == 1
    assert rows[0].winner != ComparisonWinner.ANOMALY


def test_exact_room_match_wins_over_earlier_similar_category():
    basic = offer(operator_name="Employer", operator_role=OperatorRole.EMPLOYER,
                  room_type="Deluxe Beach Villa")
    premium = offer(operator_name="Employer", operator_role=OperatorRole.EMPLOYER,
                    room_type="Deluxe Premium Beach Villa", price=1200, price_rub=99600)
    competitor = offer(operator_name="Competitor", hotel_normalized="different alias",
                       room_type="Deluxe Premium Beach Villa", price=1250, price_rub=103750)
    rows, _ = TourPriceComparator().compare([basic, premium, competitor])
    by_room = {row.room_type_employer: row for row in rows if row.employer_offer}
    assert not by_room["Deluxe Beach Villa"].competitors_all_offers
    assert by_room["Deluxe Premium Beach Villa"].competitor_best_operator == "Competitor"


def test_telegram_metrics_use_only_excel_visible_comparisons():
    employer = offer(operator_name="Employer", operator_role=OperatorRole.EMPLOYER)
    rows = []
    for price in (1100, 800, 1500):
        competitor = offer(price=price, price_rub=price * 83)
        comparisons, _ = TourPriceComparator().compare([employer, competitor])
        rows.extend(comparisons)
    matched, wins, percent, average = _visible_comparison_metrics(rows)
    assert len(ExcelReportExporter.visible_comparisons(rows)) == 2
    assert (matched, wins, percent, average) == (2, 1, 50.0, 8300.0)


@pytest.mark.parametrize("competitor_price, anomalous", [
    (499, True), (500, False), (501, False),
    (1499, False), (1500, False), (1501, True),
])
def test_review_uses_strict_absolute_minimum_threshold(competitor_price, anomalous):
    employer = offer(operator_name="Employer", operator_role=OperatorRole.EMPLOYER)
    competitor = offer(price=competitor_price, price_rub=competitor_price * 83)
    rows, _ = TourPriceComparator().compare([employer, competitor])
    assert (rows[0].winner == ComparisonWinner.ANOMALY) is anomalous


def test_hotel_filter_compares_normalized_names():
    search = criteria().model_copy(
        update={"hotel_name_filter": "Ellaidhoo Maldives by Cinnamon 4*"}
    )
    panteon_offer = offer(
        hotel_name="ellaidhoo by cinnamon",
        hotel_normalized="ellaidhoo by cinnamon",
    )
    assert offer_matches_criteria(panteon_offer, search)


def test_excel_contains_real_external_hyperlink(tmp_path):
    path = ExcelReportExporter(str(tmp_path)).export_report(
        criteria=criteria(),
        summary=ComparisonSummary(total_offers_parsed=1, operators_offer_counts={"Operator": 1}),
        comparisons=[],
        all_offers=[offer()],
        with_links=True,
    )
    workbook = openpyxl.load_workbook(path, data_only=False)
    assert "📊 Сводка и KPI" not in workbook.sheetnames
    link_cell = workbook["📋 Все предложения"]["L2"]
    assert link_cell.value == "Открыть"
    assert link_cell.hyperlink.target == "https://example.com/search?x=1&y=2"
    assert not str(link_cell.value).startswith("=HYPERLINK")
    all_values = [
        str(cell.value)
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]
    assert not any("₽" in value for value in all_values)
    assert workbook["📋 Все предложения"]["K2"].number_format.endswith('"USD"')


def test_excel_shows_min_max_percentages_and_wide_price_columns(tmp_path):
    search = criteria()
    employer = offer(
        operator_name="Employer",
        operator_role=OperatorRole.EMPLOYER,
        price=1000,
        price_rub=83000,
    )
    cheaper = offer(operator_name="Cheaper", price=900, price_rub=74700)
    dearer = offer(operator_name="Dearer", price=1200, price_rub=99600)
    hidden_expensive = offer(operator_name="Dearer", price=3000, price_rub=249000)
    comparisons, summary = TourPriceComparator().compare(
        [employer, cheaper, dearer, hidden_expensive]
    )
    path = ExcelReportExporter(str(tmp_path)).export_report(
        criteria=search,
        summary=summary,
        comparisons=comparisons,
        all_offers=[employer, cheaper, dearer, hidden_expensive],
        with_links=False,
    )

    workbook = openpyxl.load_workbook(path, data_only=False)
    sheet = workbook["⚖️ Сравнение цен"]
    headers = {sheet.cell(6, col).value: col for col in range(1, sheet.max_column + 1)}
    min_col = headers["Min Diff %"]
    max_col = headers["Max Diff %"]
    max_diff_col = headers["Max Diff USD"]
    assert min_col <= 9
    assert max_col <= 10
    assert sheet.cell(7, min_col).value == pytest.approx(-0.1)
    assert sheet.cell(7, max_col).value == pytest.approx(0.2)
    assert sheet.cell(7, max_diff_col).value == pytest.approx(200.0)
    assert sheet.cell(7, min_col).number_format == "+0.00%;-0.00%;0.00%"
    assert sheet.cell(7, min_col).font.color.rgb == "FF000000"
    assert sheet.cell(7, min_col).fill.fgColor.rgb == "00FCE4D6"
    assert sheet.cell(7, max_col).font.color.rgb == "FF000000"
    assert sheet.cell(7, max_col).fill.fgColor.rgb == "00E2EFDA"
    assert sheet.cell(6, min_col).fill.fgColor.rgb == "001F497D"
    assert sheet.cell(6, max_col).fill.fgColor.rgb == "001F497D"
    assert sheet.cell(6, headers["Max Diff USD"]).fill.fgColor.rgb == "001F497D"
    assert not sheet.column_dimensions[openpyxl.utils.get_column_letter(min_col)].hidden
    assert not sheet.column_dimensions[openpyxl.utils.get_column_letter(max_col)].hidden
    assert sheet.column_dimensions[openpyxl.utils.get_column_letter(headers["USD"])].width >= 18
    assert workbook["📋 Все предложения"].column_dimensions["K"].width >= 18
