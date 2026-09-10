"""Управление конфигурацией с помощью Pydantic Settings, загрузки YAML и переопределений CLI."""
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from travel_parser.domain.enums import EngineType, OperatorRole
from travel_parser.domain.models import OperatorConfig, SearchCriteria


def get_default_operator_configs() -> List[OperatorConfig]:
    """Возвращает конфигурации по умолчанию для всех 7 поддерживаемых туроператоров."""
    return [
        # 1. Наниматель: Мальдивес Бонус
        OperatorConfig(
            id="maldives_bonus",
            name="Мальдивес Бонус (Наниматель)",
            role=OperatorRole.EMPLOYER,
            engine_type=EngineType.SAMO,
            base_url="https://online.maldives-bonus.ru/search_hotel",
            enabled=True,
            state_id_map={
                "Мальдивы": "50",
                "Вьетнам": "43",
                "Китай": "31",
                "Маврикий": "54",
                "Занзибар": "80",
                "Таиланд": "19",
                "Шри-Ланка": "10",
            },
            town_from_id_map={"Москва": "1", "Любой": "1"},
            hotel_id_map={"ellaidhoo by cinnamon": "75"},
            default_params={
                "DOLOAD": "1",
                "FREIGHT": "0",
                "TRANSFER": "0",
                "MEALS": "0",
            },
            is_per_person=True,
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 2. Конкурент: Maldiviana
        OperatorConfig(
            id="maldiviana",
            name="Maldiviana",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.SAMO,
            base_url="https://online.maldives.ru/search_hotel",
            enabled=True,
            state_id_map={
                "Мальдивы": "50",
                "Вьетнам": "43",
                "Индонезия": "69",
                "Китай": "31",
                "Маврикий": "54",
                "ОАЭ": "70",
                "Сейшельские острова": "52",
                "Таиланд": "19",
                "Шри Ланка": "10",
            },
            town_from_id_map={"Москва": "1", "Любой": "1"},
            hotel_id_map={"ellaidhoo by cinnamon": "132"},
            default_params={"DOLOAD": "1", "CURRENCY": "1", "COSTMIN": "0", "COSTMAX": "10000000", "FREIGHT": "0", "TRANSFER": "0", "MEALS": "0"},
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 3. Конкурент: Russian Express
        OperatorConfig(
            id="russian_express",
            name="Russian Express",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.SAMO,
            base_url="https://online.r-express.ru/search_hotel",
            enabled=True,
            state_id_map={
                "Мальдивы": "9",
                "ОАЭ": "1",
                "Турция": "9",
                "Таиланд": "15",
                "Китай": "31",
                "Сейшелы": "45",
            },
            town_from_id_map={"Москва": "2", "Любой": "2"},
            hotel_id_map={"ellaidhoo by cinnamon": "3493"},
            default_params={"DOLOAD": "1"},
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 4. Конкурент: Resort Holiday
        OperatorConfig(
            id="resort_holiday",
            name="Resort Holiday",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.SAMO,
            base_url="https://search.resort-holiday.com/search_hotel",
            enabled=True,
            state_id_map={
                "Мальдивы": "31",
                "ОАЭ": "1",
                "Китай": "31",
                "Таиланд": "19",
            },
            town_from_id_map={"Владивосток": "233", "Москва": "233"},
            hotel_id_map={"ellaidhoo by cinnamon": "51"},
            default_params={"DOLOAD": "1", "CURRENCY": "1", "COSTMAX": "10000000", "FREIGHT": "0", "TRANSFER": "0"},
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 5. Конкурент: Space Travel
        OperatorConfig(
            id="space_travel",
            name="Space Travel",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.SAMO,
            base_url="https://online.space-travel.ru/search_tour",
            enabled=True,
            state_id_map={
                "Мальдивы": "15",
                "Вьетнам": "15",
                "Китай": "28",
                "ОАЭ": "1",
            },
            town_from_id_map={"Благовещенск": "478", "Москва": "478"},
            hotel_id_map={"ellaidhoo by cinnamon": "1403"},
            default_params={"DOLOAD": "1", "CURRENCY": "1", "COSTMAX": "10000000", "FREIGHT": "0", "TRANSFER": "0", "WITHOUT_PROMO": "1"},
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 6. Конкурент: Kazunion
        OperatorConfig(
            id="kazunion",
            name="Kazunion Touroperator",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.SAMO,
            base_url="https://online.kazunion.com/search_tour",
            enabled=True,
            state_id_map={
                "Мальдивы": "22",
                "Вьетнам": "22",
                "Китай": "19",
                "Катар": "95",
                "Грузия": "43",
            },
            town_from_id_map={"Алматы": "849", "Москва": "849"},
            hotel_id_map={"ellaidhoo by cinnamon": "7368"},
            default_params={"DOLOAD": "1"},
            timeout_sec=30.0,
            max_retries=3,
        ),
        # 7. Конкурент: Panteon
        OperatorConfig(
            id="panteon",
            name="Пантеон (Panteon)",
            role=OperatorRole.COMPETITOR,
            engine_type=EngineType.PANTEON_CANARY,
            base_url="https://api.panteon.ru:9010/TourSearchOwin325",
            enabled=True,
            state_id_map={
                "Мальдивы": "960",
                "ОАЭ": "4",
                "Таиланд": "53",
                "Шри Ланка": "941",
                "Шри-Ланка": "941",
                "Сейшелы": "248",
                "Турция": "6227",
                "Египет": "25",
                "Греция": "29",
                "Россия": "100",
                "Абхазия": "6330",
            },
            town_from_id_map={"Москва": "-1", "Без перелета": "-1", "Без перелёта": "-1"},
            default_params={
                "isFromBasket": "false", 
                "pageSize": "50",
                "Tours": "100004550,100004549,100006612",
            },
            timeout_sec=30.0,
            max_retries=3,
        ),
    ]


class AppConfig(BaseSettings):
    """Глобальные настройки приложения."""
    model_config = SettingsConfigDict(
        env_prefix="TRAVEL_PARSER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Общие настройки
    app_name: str = "Travel Tour Parser & Price Comparison Bot"
    log_dir: str = "logs"
    log_level: str = "INFO"
    reports_dir: str = "reports"
    default_report_filename: str = "travel_price_comparison_{date}.xlsx"
    max_concurrency: int = 5
    http_proxy: Optional[str] = None
    verify_ssl: bool = False
    tg_bot_token: Optional[str] = None
    admin_ids: List[int] = Field(default_factory=list)
    admin_usernames: List[str] = Field(
        default_factory=list,
        description="Telegram usernames администраторов без @; используются, когда числовой ID неизвестен",
    )
    captcha_mode: str = Field("cooldown", description="Режим CAPTCHA: cooldown, manual, twocaptcha или fail")
    captcha_dir: str = Field(".cache/captcha", description="Каталог локальных изображений CAPTCHA")
    captcha_timeout_sec: int = Field(180, ge=10, description="Ожидание ручного ответа в секундах")
    two_captcha_api_key: Optional[str] = Field(
        None,
        description="Ключ 2Captcha; задаётся только через TRAVEL_PARSER_TWO_CAPTCHA_API_KEY",
    )
    two_captcha_timeout_sec: int = Field(
        120,
        ge=10,
        description="Максимальное ожидание ответа 2Captcha для текстовой CAPTCHA",
    )
    samo_page_delay_sec: float = Field(
        3.0,
        ge=0.0,
        description="Пауза между страницами SAMO: уменьшает вероятность CAPTCHA",
    )
    captcha_cooldown_delays_sec: List[int] = Field(
        default_factory=lambda: [30, 60, 120],
        description="Автоматические паузы после CAPTCHA SAMO",
    )
    require_all_operators: bool = Field(
        True,
        description="Не создавать отчёт, если успешно отработало меньше заданного минимума источников",
    )
    minimum_successful_operators: int = Field(
        2,
        ge=1,
        description="Минимум источников с данными для публикации отчёта",
    )
    usd_to_rub_rate: float = 83.0  # Запасной курс USD→RUB, если ЦБ недоступен
    use_cbr_rate: bool = True  # Тянуть актуальный курс с ЦБ РФ перед каждым прогоном

    # Критерии поиска по умолчанию
    default_criteria: SearchCriteria = Field(default_factory=SearchCriteria)

    # Реестр туроператоров
    operators: List[OperatorConfig] = Field(default_factory=get_default_operator_configs)

    @classmethod
    def load_from_yaml(cls, path: str | Path) -> "AppConfig":
        """Загрузка конфигурации из файла YAML со слиянием с настройками по умолчанию."""
        p = Path(path)
        if not p.exists():
            return cls()
        with open(p, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        
        # Исключаем значения None, чтобы они не переопределяли переменные окружения из .env
        cleaned_data = {k: v for k, v in data.items() if v is not None}
        return cls(**cleaned_data)

    def save_to_yaml(self, path: str | Path) -> None:
        """Экспорт текущих настроек в файл YAML."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        dump_dict = self.model_dump(mode="json")
        with open(p, "w", encoding="utf-8") as f:
            yaml.dump(dump_dict, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


# Экземпляр конфигурации (синглтон)
_global_config: Optional[AppConfig] = None


def get_config(config_path: Optional[str] = None) -> AppConfig:
    """Получить или инициализировать глобальный экземпляр AppConfig."""
    global _global_config
    if _global_config is None:
        yaml_path = Path(config_path) if config_path else Path("config.yaml")
        if yaml_path.exists():
            _global_config = AppConfig.load_from_yaml(yaml_path)
        else:
            _global_config = AppConfig()
    return _global_config
