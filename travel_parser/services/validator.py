"""Единая финальная проверка предложений всех движков."""
import re

from travel_parser.domain.models import SearchCriteria, TourOffer
from travel_parser.services.normalizer import normalize_hotel_name, normalize_meal_type


PROMO_RE = re.compile(
    r"(?<![a-zа-яё0-9])(?:promo|промо|акци(?:я|онн\w*)|special\s+offer|sale\w*|eb|early\s+booking|(?:ранее|раннее)\s+бронирование)(?![a-zа-яё0-9])",
    re.I,
)
AIR_TRANSFER_RE = re.compile(
    r"(?:seaplane|sea\s*plane|domestic(?:\s+flight)?|гидро\s*самол[её]т|гидросамол[её]т|авиа\s*трансфер|внутренн\w*\s+(?:перел[её]т|авиа\w*))",
    re.I,
)

# Known Turkish destinations found in mismatched Maldives search results.
# The authoritative SAMO state identifier is checked separately per row.
_TURKEY_REGIONS = {
    "стамбул", "istanbul", "султанахмет", "sultanahmet", "белек", "belek",
    "анталья", "анталия", "antalya", "таксим", "taksim", "бешикташ",
    "besiktas", "сиркеджи", "sirkeci", "фатих", "fatih", "галата", "galata",
    "лалели", "laleli", "лара", "lara", "кунду", "kundu", "бейоглу", "beyoglu",
    "шишли", "sisli", "пера", "pera",
}


def looks_like_promo(*values: object) -> bool:
    return bool(PROMO_RE.search(" ".join(str(value or "") for value in values)))


def price_type_looks_like_promo(value: object) -> bool:
    """Отличает явное промо в SPO от технического SAMO-суффикса `_promo`."""
    text = str(value or "")
    text = re.sub(r"(?i)_promo$", "", text)
    return looks_like_promo(text)


def looks_like_air_transfer(*values: object) -> bool:
    return bool(AIR_TRANSFER_RE.search(" ".join(str(value or "") for value in values)))


def looks_like_transfer(*values: object) -> bool:
    text = " ".join(str(value or "") for value in values)
    text = re.sub(r"(?:без\s+трансфер\w*|without\s+transfers?|no\s+transfers?)", "", text, flags=re.I)
    return looks_like_air_transfer(text) or bool(re.search(
        r"(?:трансфер|transfer|speed\s*boat|катер|лодк)", text, re.I
    ))


def offer_matches_criteria(offer: TourOffer, criteria: SearchCriteria) -> bool:
    """Не позволяет ошибке удалённого фильтра попасть в итоговый файл."""
    if criteria.destination_country.casefold() in {"мальдивы", "maldives"}:
        region = (offer.hotel_resort or "").casefold().strip()
        if any(region == name or region.startswith(name + " ") for name in _TURKEY_REGIONS):
            return False
    end_date = criteria.checkin_date_to or criteria.checkin_date_from
    end_nights = criteria.nights_to or criteria.nights_from
    if not criteria.checkin_date_from <= offer.checkin_date <= end_date:
        return False
    if not criteria.nights_from <= offer.nights <= end_nights:
        return False
    if criteria.hotel_name_filter:
        wanted_hotel = normalize_hotel_name(criteria.hotel_name_filter)
        actual_hotel = offer.hotel_normalized or normalize_hotel_name(offer.hotel_name)
        if wanted_hotel not in actual_hotel:
            return False
    if criteria.tour_name_filter and criteria.tour_name_filter.casefold() not in offer.tour_name.casefold():
        return False
    if criteria.meal_filter and normalize_meal_type(criteria.meal_filter) != normalize_meal_type(offer.meal_type):
        return False
    if criteria.stars_filter:
        wanted = re.sub(r"\D", "", criteria.stars_filter)
        actual = re.sub(r"\D", "", offer.hotel_stars or "")
        if not wanted or wanted != actual:
            return False
    # Трансфер фильтруется параметрами запроса; для промо проверяем тур и тариф.
    if criteria.exclude_promo and (
        offer.is_promo is True
        or looks_like_promo(offer.tour_name)
        or price_type_looks_like_promo(offer.price_type)
    ):
        return False
    return True
