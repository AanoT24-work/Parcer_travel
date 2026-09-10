"""Перечисления предметной области для системы парсинга и сравнения туров."""
from enum import Enum


class EngineType(str, Enum):
    """Поддерживаемые типы поисковых движков туроператоров."""
    SAMO = "samo"
    PANTEON_CANARY = "panteon_canary"
    PLAYWRIGHT_SAMO = "playwright_samo"
    CUSTOM = "custom"


class OperatorRole(str, Enum):
    """Роль туроператора в системе сравнения."""
    EMPLOYER = "employer"      # Мальдивес Бонус
    COMPETITOR = "competitor"  # Maldiviana, Resort Holiday и др.


class Currency(str, Enum):
    """Поддерживаемые типы валют."""
    RUB = "RUB"
    USD = "USD"
    EUR = "EUR"


class ComparisonWinner(str, Enum):
    """Статус победителя при сравнении цен."""
    EMPLOYER_CHEAPER = "employer_cheaper"      # Зеленый: у нанимателя цена ниже или равна
    COMPETITOR_CHEAPER = "competitor_cheaper"  # Красный: у конкурента цена ниже
    EQUAL = "equal"                            # Одинаковая цена
    NO_COMPETITOR = "no_competitor"            # Предложение есть только у нанимателя
    NO_EMPLOYER = "no_employer"                # Предложение есть только у конкурента
    ANOMALY = "anomaly"                        # Аномальная разница цен (больше 50%)
