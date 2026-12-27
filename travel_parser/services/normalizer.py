"""Интеллектуальная нормализация названий отелей, типов питания и цен с нечетким сопоставлением."""
import re
import yaml
from pathlib import Path
from typing import Optional, Tuple
from Levenshtein import ratio as levenshtein_ratio


# Глобальный словарь ручных замен отелей. Формат: {"alias_lower": "Canonical Name"}
ALIAS_TO_CANONICAL = {}


def load_mappings(filepath: str = "mappings.yaml"):
    """Загрузка словаря ручного сопоставления отелей из YAML файла."""
    global ALIAS_TO_CANONICAL
    ALIAS_TO_CANONICAL.clear()
    
    path = Path(filepath)
    if not path.exists():
        return
        
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            
        if data and "hotels" in data:
            for canonical, aliases in data["hotels"].items():
                if aliases:
                    for alias in aliases:
                        ALIAS_TO_CANONICAL[alias.lower().strip()] = canonical
    except Exception as e:
        print(f"Failed to load mappings.yaml: {e}")


STAR_PATTERN = re.compile(r"(\d\s*\*\s*(?:deluxe|plus)?|\b\d\s*звезд\w*|\bguest\s*house\b|\bhv-?\d\b)", re.IGNORECASE)
PARENTHESIS_PATTERN = re.compile(r"\((.*?)\)")
NON_ALPHANUMERIC = re.compile(r"[^a-zA-Zа-яА-Я0-9\s]")
MULTIPLE_SPACES = re.compile(r"\s+")

# Стоп-слова (шум), игнорируемые при сопоставлении названий отелей
HOTEL_STOP_WORDS = {
    "hotel", "отель", "resort", "курорт", "spa", "спа",
    "island", "остров", "retreat", "villas", "villa", "вилла",
    "guest", "house", "гостевой", "дом", "maldives", "мальдивы",
    "beach", "пляж", "club", "клуб", "palace", "дворец",
    "inn", "suites", "suite", "the", "and", "&"
}


def extract_hotel_stars(raw_name: str) -> Optional[str]:
    """Извлечение звездности из исходного названия отеля."""
    if not raw_name:
        return None
    match = STAR_PATTERN.search(raw_name)
    if match:
        stars_str = match.group(1).strip()
        # Стандартизация "5 *" -> "5*"
        return re.sub(r"\s+", "", stars_str).upper()
    return None


def extract_hotel_resort(raw_name: str) -> Optional[str]:
    """Извлечение курорта / атолла / локации, обычно указанных в скобках."""
    if not raw_name:
        return None
    match = PARENTHESIS_PATTERN.search(raw_name)
    if match:
        return match.group(1).strip()
    return None


def normalize_room_type(raw_room: str) -> str:
    """Нормализует название категории номера для сравнения."""
    if not raw_room:
        return "standard"

    room_clean = raw_room.lower()
    room_clean = re.sub(r"[\[\]()]", " ", room_clean)
    number_words = {
        "one": "1", "two": "2", "three": "3", "four": "4",
        "five": "5", "six": "6",
    }
    for word, number in number_words.items():
        room_clean = re.sub(
            rf"\b{word}\s*(?:bed\s*room|bedroom|bdrm?|br)s?\b",
            f" {number}bedroom ",
            room_clean,
        )
    room_clean = re.sub(
        r"\b(\d+)\s*(?:bed\s*room|bedroom|bdrm?|br)s?\b",
        lambda match: f" {match.group(1)}bedroom ",
        room_clean,
    )
    room_clean = re.sub(r"\bbeach\s*front\b|\bbeachfront\b", "beach", room_clean)
    room_clean = re.sub(r"\bover\s*water\b", "overwater", room_clean)
    room_clean = re.sub(r"\b(?:swirl\s*pool|swirlpool|whirlpool)\b", "jacuzzi", room_clean)
    # Negation changes the meaning of an amenity: "without pool" is not
    # interchangeable with "with pool" or an unspecified pool.
    room_clean = re.sub(r"\bwithout\b", "no", room_clean)
    room_clean = re.sub(
        r"\b\d+\s*(?:adl|adult|adults|pax|chd|child|children)\b",
        " ",
        room_clean,
    )
    room_clean = NON_ALPHANUMERIC.sub(" ", room_clean)
    
    aliases = {
        "dlx": "deluxe", "sup": "superior", "fam": "family", "std": "standard",
        "ste": "suite", "bung": "bungalow", "bglw": "bungalow", "apt": "apartment",
        "res": "residence", "bdr": "bedroom", "bdrm": "bedroom", "br": "bedroom",
        "ovw": "overwater", "jr": "junior", "стандарт": "standard",
    }

    noise = {
        "room", "номер", "dbl", "double", "sgl", "single", "trpl", "triple", "quad",
        "pax", "adl", "adult", "adults", "ad", "chd", "chld", "ch", "child",
        "взр", "реб", "with", "and", "the", "of", "ext", "extra",
        "share", "shared", "bed", "beds", "inf", "infant",
    }

    room_clean = room_clean.replace("run of house", "promo")

    tokens = []
    for t in room_clean.split():
        t = aliases.get(t, t)
        if not t or t in noise:
            continue
        if t.isdigit():
            continue
        tokens.append(t)

    if not tokens:
        return "standard"

    # Keep word order for negated descriptions: sorting alone would make
    # "pool without jacuzzi" identical to "jacuzzi without pool".
    if "no" in tokens:
        tokens.append("neg" + "".join(tokens))

    return " ".join(sorted(set(tokens)))



def normalize_hotel_name(raw_name: str) -> str:
    """Нормализует название отеля для сопоставления между операторами."""
    if not raw_name:
        return ""
        
    lower_raw = raw_name.lower()
    for alias, canonical in ALIAS_TO_CANONICAL.items():
        if alias in lower_raw:
            raw_name = canonical
            break

    # 1. Удаление текста в скобках (например, атоллы/курорты)
    clean = PARENTHESIS_PATTERN.sub(" ", raw_name)

    # 2. Удаление указания звездности
    clean = STAR_PATTERN.sub(" ", clean)

    # 3. Очистка спецсимволов и перевод в нижний регистр
    clean = NON_ALPHANUMERIC.sub(" ", clean).lower()

    # 4. Фильтрация стоп-слов
    tokens = [w for w in clean.split() if w and w not in HOTEL_STOP_WORDS]

    if not tokens:
        # Запасной вариант: берем все слова без скобок, если все токены оказались стоп-словами
        tokens = [w for w in clean.split() if w]

    result = " ".join(tokens).strip()
    return result


def calculate_hotel_similarity(name1: str, name2: str) -> float:
    """Расчет коэффициента схожести [0.0 - 1.0] между двумя названиями отелей."""
    norm1 = normalize_hotel_name(name1)
    norm2 = normalize_hotel_name(name2)

    if not norm1 or not norm2:
        return 0.0

    if norm1 == norm2:
        return 1.0

    # Проверка пересечения токенов (если одно название является подмножеством другого)
    tokens1 = set(norm1.split())
    tokens2 = set(norm2.split())
    
    if tokens1 and tokens2:
        if tokens1.issubset(tokens2) or tokens2.issubset(tokens1):
            shorter_tokens = tokens1 if len(tokens1) < len(tokens2) else tokens2
            
            # Разрешаем подмножество, если оно состоит хотя бы из 2 слов
            # Например: "Iru Fushi" vs "Sun Siyam Iru Fushi"
            if len(shorter_tokens) >= 2:
                return 0.95
                
            # Если подмножество состоит из 1 слова, оно должно быть достаточно длинным (от 5 букв),
            # чтобы избежать ложных срабатываний типа "Sun" (Sun Island) == "Sun Siyam Iru Fushi".
            single_word = list(shorter_tokens)[0]
            if len(single_word) > 4:
                return 0.95

    # Отношение расстояния Левенштейна
    return levenshtein_ratio(norm1, norm2)


def is_hotel_match(name1: str, name2: str, threshold: float = 0.82) -> bool:
    """Проверка, относятся ли два названия к одному и тому же отелю."""
    norm1 = normalize_hotel_name(name1)
    norm2 = normalize_hotel_name(name2)
    if not norm1 or not norm2:
        return False
    if norm1 == norm2:
        return True

    tokens1 = set(norm1.split())
    tokens2 = set(norm2.split())
    if not tokens1 or not tokens2:
        return False
    subset = tokens1.issubset(tokens2) or tokens2.issubset(tokens1)
    if subset and min(len(tokens1), len(tokens2)) == 1:
        # Shared brand/island alone is insufficient: Emerald vs Emerald
        # Faarufushi, Robinson vs Robinson Noonu are different properties.
        return False
    if not subset:
        # Prevent properties from the same chain from merging only because
        # they share the brand and a generic word (e.g. Centara Grand/Mirage).
        jaccard = len(tokens1 & tokens2) / len(tokens1 | tokens2)
        if jaccard < 0.60:
            return False
    return calculate_hotel_similarity(name1, name2) >= threshold


def normalize_meal_type(raw_meal: Optional[str]) -> str:
    """Normalize meal labels without merging distinct board plans."""
    if not raw_meal:
        return "RO"
    meal = raw_meal.strip().upper().replace("Ё", "Е")
    meal = re.sub(r"\bMEAL\s+PLAN\b", "", meal)
    aliases = (
        (r"\b(?:ALL[ -]+INCLUSIVE|ВСЕ\s+ВКЛЮЧЕНО|AL|ALL)\b", "AI"),
        (r"\bUAI\b", "AI ULTRA"),
        (r"\bDAI\b", "AI DINE AROUND"),
        (r"\b(?:HALF[ -]+BOARD|ПОЛУПАНСИОН)\b", "HB"),
        (r"\b(?:FULL[ -]+BOARD|ПОЛНЫЙ\s+ПАНСИОН)\b", "FB"),
        (r"\b(?:BED\s*(?:(?:AND|&)\s*)?BREAKFAST|BREAKFAST|ЗАВТРАК)\b", "BB"),
        (r"\b(?:ROOM\s+ONLY|БЕЗ\s+ПИТАНИЯ|OB|EP)\b", "RO"),
        (r"\bПРЕМИУМ\b", "PREMIUM"),
        (r"\bУЛЬТРА\b", "ULTRA"),
        (r"\bПЛЮС\b|\+\s*$", " PLUS "),
        (r"\bDINE[ -]+AROUND\b", "DINE AROUND"),
    )
    for pattern, replacement in aliases:
        meal = re.sub(pattern, replacement, meal)
    tokens = re.sub(r"[^\w]+", " ", meal).split()
    codes = {"BB", "HB", "FB", "AI", "RO"}
    index = next((i for i, token in enumerate(tokens) if token in codes), None)
    if index is not None:
        base = tokens.pop(index)
        tokens = [token for token in tokens if token != base]
        if tokens in (["STANDARD"], ["СТАНДАРТ"], ["PLAN"]):
            tokens = []
        return " ".join([base] + tokens)
    # An unknown named package is not automatically All Inclusive.
    return " ".join(tokens)


def clean_price(raw_price: str | float | int, default_currency: str = "RUB") -> Tuple[float, str]:
    """Парсинг числовой цены и символа валюты из исходной строки цены.
    
    Примеры:
        '84616 RUB' -> (84616.0, 'RUB')
        '1 250,50 $' -> (1250.50, 'USD')
        '95596.0' -> (95596.0, 'RUB')
        clean_price(1250.0, default_currency='USD') -> (1250.0, 'USD')
    """
    if isinstance(raw_price, (int, float)):
        return float(raw_price), default_currency

    if not raw_price:
        return 0.0, default_currency

    price_str = str(raw_price).strip()

    # Определение валюты
    currency = default_currency
    if "$" in price_str or "USD" in price_str.upper():
        currency = "USD"
    elif "€" in price_str or "EUR" in price_str.upper():
        currency = "EUR"
    elif "₽" in price_str or "RUB" in price_str.upper() or "РУБ" in price_str.upper():
        currency = "RUB"

    # Очистка от нецифровых символов, кроме точки и запятой
    clean_num = re.sub(r"[^\d.,]", "", price_str)
    if not clean_num:
        return 0.0, currency

    # Обработка запятой как десятичного разделителя
    if "," in clean_num and "." not in clean_num:
        clean_num = clean_num.replace(",", ".")
    elif "," in clean_num and "." in clean_num:
        clean_num = clean_num.replace(",", "")

    try:
        amount = float(clean_num)
        return amount, currency
    except ValueError:
        return 0.0, currency


def room_similarity(room_norm_a: str, room_norm_b: str) -> float:
    """Схожесть двух нормализованных категорий номеров (0..1).

    Считается по пересечению слов, а не по буквам: у номеров важен набор
    признаков ("beach pool villa"), а не порядок и написание.
    """
    if not room_norm_a or not room_norm_b:
        return 0.0
    if room_norm_a == room_norm_b:
        return 1.0

    if not room_semantics_compatible(room_norm_a, room_norm_b):
        return 0.0

    tokens_a = set(room_norm_a.split())
    tokens_b = set(room_norm_b.split())
    if not tokens_a or not tokens_b:
        return 0.0

    intersection = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    jaccard = intersection / union if union else 0.0

    # Подстраховка на опечатки и слипшиеся написания.
    return max(jaccard, levenshtein_ratio(room_norm_a, room_norm_b) * 0.9)


def room_semantics_compatible(room_norm_a: str, room_norm_b: str) -> bool:
    """Reject similar-looking names that describe materially different rooms."""
    tokens_a = set((room_norm_a or "").split())
    tokens_b = set((room_norm_b or "").split())
    if not tokens_a or not tokens_b:
        return False

    # Negated names are merged only when their normalized descriptions agree.
    if "no" in tokens_a or "no" in tokens_b:
        return tokens_a == tokens_b

    def bedroom_count(tokens: set[str]) -> Optional[int]:
        for token in tokens:
            match = re.fullmatch(r"(\d+)bedroom", token)
            if match:
                return int(match.group(1))
        return None

    bedrooms_a = bedroom_count(tokens_a)
    bedrooms_b = bedroom_count(tokens_b)
    if bedrooms_a is not None and bedrooms_b is not None and bedrooms_a != bedrooms_b:
        return False
    if (bedrooms_a or 0) >= 2 and bedrooms_b is None:
        return False
    if (bedrooms_b or 0) >= 2 and bedrooms_a is None:
        return False

    location_groups = (
        {"beach"},
        {"aqua", "overwater", "water"},
        {"garden"},
    )
    locations_a = {idx for idx, group in enumerate(location_groups) if tokens_a & group}
    locations_b = {idx for idx, group in enumerate(location_groups) if tokens_b & group}
    if locations_a and locations_b and locations_a.isdisjoint(locations_b):
        return False

    if (("sunrise" in tokens_a and "sunset" in tokens_b)
            or ("sunset" in tokens_a and "sunrise" in tokens_b)):
        return False

    bed_types = {"king", "queen", "twin", "twn"}
    beds_a, beds_b = tokens_a & bed_types, tokens_b & bed_types
    if beds_a != beds_b:
        return False

    for marker in {"pool", "jacuzzi", "duplex", "family"}:
        if (marker in tokens_a) != (marker in tokens_b):
            return False
    return True
