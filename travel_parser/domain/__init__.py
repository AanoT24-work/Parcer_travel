"""Domain package exports."""
from travel_parser.domain.enums import ComparisonWinner, Currency, EngineType, OperatorRole
from travel_parser.domain.models import (
    ComparisonSummary,
    HotelMatchKey,
    OperatorConfig,
    PriceComparisonRow,
    SearchCriteria,
    TourOffer,
)

__all__ = [
    "ComparisonSummary",
    "ComparisonWinner",
    "Currency",
    "EngineType",
    "HotelMatchKey",
    "OperatorConfig",
    "OperatorRole",
    "PriceComparisonRow",
    "SearchCriteria",
    "TourOffer",
]
