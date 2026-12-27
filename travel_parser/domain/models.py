from datetime import date, datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator

from travel_parser.domain.enums import ComparisonWinner, Currency, EngineType, OperatorRole


class SearchCriteria(BaseModel):
    """Единые критерии поиска для запросов к движкам туроператоров."""
    destination_country: str = Field(default="Мальдивы", description="Название страны назначения (например, Мальдивы, Вьетнам, ОАЭ)")
    departure_city: str = Field(default="Москва", description="Город вылета или 'Без перелета'")
    checkin_date_from: date = Field(default_factory=lambda: date.today(), description="Дата начала заезда")
    checkin_date_to: Optional[date] = Field(default=None, description="Дата окончания заезда (опциональный интервал)")
    nights_from: int = Field(default=7, ge=1, le=30, description="Минимальная продолжительность в ночах")
    nights_to: Optional[int] = Field(default=7, ge=1, le=30, description="Максимальная продолжительность в ночах")
    adults: int = Field(default=2, ge=1, le=10, description="Количество взрослых туристов")
    children: int = Field(default=0, ge=0, le=5, description="Количество детей")
    child_ages: List[int] = Field(default_factory=list, description="Возраст детей")
    currency: Currency = Field(default=Currency.USD, description="Целевая валюта для цен")
    hotel_name_filter: Optional[str] = Field(default=None, description="Фильтр по названию отеля (подстрока без учета регистра)")
    tour_name_filter: Optional[str] = Field(default=None, description="Фильтр по названию тура (подстрока без учета регистра)")
    meal_filter: Optional[str] = Field(default=None, description="Фильтр по типу питания (например, BB, HB, FB, AI)")
    stars_filter: Optional[str] = Field(default=None, description="Фильтр по звездности отеля (например, 5*, 4*, 3*)")
    hotel_only: bool = Field(default=True, description="Исключить предложения с авиаперелётом")
    exclude_transfers: bool = Field(default=True, description="Исключить предложения с трансфером")
    exclude_promo: bool = Field(default=True, description="Исключить промо-туры и акционные программы")
    max_pages: int = Field(default=100, ge=1, description="Максимальное количество страниц для парсинга по оператору")
    usd_to_rub_rate: float = Field(default=83.0, description="Курс USD→RUB для пересчёта цен конкурентов в единую валюту")
    extra_params: Dict[str, Any] = Field(default_factory=dict, description="Переопределение специфических параметров движка")

    @model_validator(mode="after")
    def populate_defaults(self) -> "SearchCriteria":
        if self.checkin_date_to is None:
            self.checkin_date_to = self.checkin_date_from
        if self.nights_to is None:
            self.nights_to = self.nights_from
        return self


class TourOffer(BaseModel):
    """Нормализованное предложение тура/отеля, полученное от туроператора."""
    operator_name: str = Field(description="Отображаемое название туроператора")
    operator_role: OperatorRole = Field(description="Роль: наниматель или конкурент")
    hotel_name: str = Field(description="Исходное название отеля, как на сайте")
    hotel_normalized: str = Field(description="Очищенное стандартизированное название отеля для сопоставления")
    hotel_stars: Optional[str] = Field(default=None, description="Звездность отеля (например, 5*, 4*, 3*)")
    hotel_resort: Optional[str] = Field(default=None, description="Название курорта / атолла / региона")
    tour_name: str = Field(default="", description="Название пакета тура или типа размещения")
    checkin_date: date = Field(description="Дата заезда")
    checkout_date: Optional[date] = Field(default=None, description="Дата выезда")
    nights: int = Field(description="Количество ночей")
    room_type: str = Field(default="", description="Категория номера и тип размещения")
    meal_type: str = Field(default="RO", description="Тип питания (RO, BB, HB, FB, AI и т.д.)")
    places_status: Optional[str] = Field(default=None, description="Статус наличия мест (Есть, Мало, Запрос)")
    price: float = Field(description="Исходная числовая цена")
    currency: str = Field(default="RUB", description="Валюта исходной цены")
    price_rub: float = Field(description="Цена, пересчитанная в рубли")
    price_type: Optional[str] = Field(default=None, description="Код цены / СПО / идентификатор тарифа")
    is_promo: Optional[bool] = Field(default=None, description="Признак промо-предложения")
    includes_flight: Optional[bool] = Field(default=None, description="Признак включённого авиаперелёта")
    includes_transfer: Optional[bool] = Field(default=None, description="Признак включённого трансфера")
    url: Optional[str] = Field(default=None, description="Исходный URL или поисковая ссылка")
    parsed_at: datetime = Field(default_factory=datetime.now, description="Временная метка парсинга")
    raw_metadata: Dict[str, Any] = Field(default_factory=dict, description="Необработанные атрибуты поискового движка")


class HotelMatchKey(BaseModel):
    """Составной ключ для сопоставления предложений отелей между туроператорами."""
    hotel_normalized: str
    checkin_date: date
    nights: int
    meal_type: str
    adults: int

    def __hash__(self) -> int:
        return hash((self.hotel_normalized, self.checkin_date, self.nights, self.meal_type, self.adults))


class PriceComparisonRow(BaseModel):
    """Строка сопоставления цен на предложение отеля бок о бок."""
    hotel_name: str = Field(description="Каноническое название отеля")
    hotel_stars: Optional[str] = Field(default=None, description="Звездность отеля")
    hotel_resort: Optional[str] = Field(default=None, description="Регион / курорт / атолл")
    checkin_date: date = Field(description="Дата заезда")
    nights: int = Field(description="Продолжительность в ночах")
    meal_type: str = Field(description="Тип питания (BB, HB, FB, AI)")
    room_type_employer: Optional[str] = Field(default=None, description="Тип номера в предложении нанимателя")
    room_type_competitor: Optional[str] = Field(default=None, description="Тип номера в предложении конкурента")
    employer_offer: Optional[TourOffer] = Field(default=None, description="Одно из предложений нанимателя (для ссылок)")
    employer_all_offers: List[TourOffer] = Field(default_factory=list, description="Все предложения нанимателя в этом кластере")
    employer_price: Optional[float] = Field(default=None, description="Минимальная цена нанимателя в рублях")
    employer_max_price: Optional[float] = Field(default=None, description="Максимальная цена нанимателя в рублях")
    competitor_best_price: Optional[float] = Field(default=None, description="Лучшая цена конкурента в рублях")
    competitor_max_price: Optional[float] = Field(default=None, description="Худшая цена конкурента в рублях (для диапазона)")
    competitor_best_operator: Optional[str] = Field(default=None, description="Название оператора с лучшей ценой")
    competitors_all_offers: Dict[str, List[TourOffer]] = Field(default_factory=dict, description="Все предложения конкурентов с разбивкой по операторам")
    difference_rub: Optional[float] = Field(default=None, description="Минимальная разница в рублях")
    difference_rub_max: Optional[float] = Field(default=None, description="Максимальная разница в рублях (для диапазона)")
    difference_original: Optional[float] = Field(default=None, description="Разница в оригинальной валюте")
    difference_percent: Optional[float] = Field(default=None, description="Минимальная процентная разница")
    difference_percent_max: Optional[float] = Field(default=None, description="Максимальная процентная разница")
    winner: ComparisonWinner = Field(default=ComparisonWinner.EQUAL, description="Статус результата сравнения")
    recommendation: str = Field(default="", description="Бизнес-рекомендация / аналитический вывод")


class ComparisonSummary(BaseModel):
    """Сводные ключевые показатели (KPI) по всем спарсенным туроператорам."""
    total_offers_parsed: int = Field(default=0, description="Всего предложений получено от всех операторов")
    total_employer_offers: int = Field(default=0, description="Всего предложений от нанимателя")
    total_competitor_offers: int = Field(default=0, description="Всего предложений от всех конкурентов")
    total_matched_comparisons: int = Field(default=0, description="Количество прямых сопоставлений отель/дата")
    employer_unique_variants: int = Field(default=0, description="Уникальных вариантов отель/дата/ночи/питание/номер у нанимателя")
    employer_unique_hotels: int = Field(default=0, description="Уникальных отелей найдено у нанимателя")
    matched_unique_hotels: int = Field(default=0, description="Уникальных отелей, имеющих совпадения с конкурентами")
    employer_cheaper_count: int = Field(default=0, description="Количество предложений, где наниматель дешевле")
    competitor_cheaper_count: int = Field(default=0, description="Количество предложений, где конкурент дешевле")
    equal_price_count: int = Field(default=0, description="Количество предложений с равной ценой")
    employer_advantage_percent: float = Field(default=0.0, description="Процент сравнений, выигранных нанимателем")
    average_discount_rub: float = Field(default=0.0, description="Средняя скидка в рублях, когда наниматель дешевле")
    usd_to_rub_rate: float = Field(default=1.0, gt=0, description="Курс, использованный для отображения USD")
    operators_offer_counts: Dict[str, int] = Field(default_factory=dict, description="Количество полученных предложений по каждому оператору")
    source_statuses: Dict[str, str] = Field(default_factory=dict, description="Итоговый статус каждого источника")
    generated_at: datetime = Field(default_factory=datetime.now, description="Временная метка отчета")


class OperatorConfig(BaseModel):
    """Определение конфигурации для отдельного туроператора."""
    id: str = Field(description="Уникальный идентификатор оператора (например, 'maldives_bonus', 'maldiviana')")
    name: str = Field(description="Понятное название туроператора")
    role: OperatorRole = Field(description="Наниматель или конкурент")
    engine_type: EngineType = Field(description="Тип базового поискового движка")
    base_url: str = Field(description="URL страницы поиска или эндпоинта API")
    enabled: bool = Field(default=True, description="Активен ли данный туроператор")
    state_id_map: Dict[str, str] = Field(default_factory=dict, description="Сопоставление названий стран с идентификаторами STATEINC движка")
    town_from_id_map: Dict[str, str] = Field(default_factory=dict, description="Сопоставление городов вылета с идентификаторами TOWNFROMINC")
    hotel_id_map: Dict[str, str] = Field(default_factory=dict, description="Сопоставление нормализованных названий отелей с идентификаторами HOTELS движка")
    default_params: Dict[str, Any] = Field(default_factory=dict, description="Статические параметры запроса")
    is_per_person: bool = Field(default=False, description="Если True, цена извлекается за человека (напр. 1/2 DBL) и её нужно умножить на кол-во туристов")
    timeout_sec: float = Field(default=25.0, description="Таймаут HTTP-запросов в секундах")
    search_timeout_sec: Optional[float] = Field(
        default=None, gt=0,
        description="Общий лимит поиска по источнику в секундах",
    )
    max_retries: int = Field(default=3, description="Устаревшее поле совместимости; GET-запросы выполняются максимум четыре раза")
    continue_while_progress: bool = Field(
        default=False,
        description="Продолжать сбор при новых строках до общего лимита времени поиска",
    )
