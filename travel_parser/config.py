"""Управление конфигурацией с помощью Pydantic Settings, загрузки YAML и переопределений CLI."""
from pathlib import Path
from typing import List, Optional
import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from travel_parser.domain.models import OperatorConfig, SearchCriteria


def get_default_operator_configs() -> List[OperatorConfig]:
    """Загрузить встроенные настройки операторов из файла пакета."""
    from importlib.resources import files

    data = files("travel_parser").joinpath("default_operators.yaml").read_text(encoding="utf-8")
    return [OperatorConfig.model_validate(item) for item in yaml.safe_load(data)]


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
    verify_ssl: bool = True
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
        False,
        description="Отклонять отчёт при нехватке успешных источников или отсутствии нанимателя/конкурентов",
    )
    minimum_successful_operators: int = Field(
        2,
        ge=1,
        description="Минимум источников с данными для публикации отчёта",
    )
    usd_to_rub_rate: float = 83.0  # Запасной курс USD→RUB, если ЦБ недоступен
    use_cbr_rate: bool = True  # Тянуть актуальный курс с ЦБ РФ перед каждым прогоном

    # Критерии поиска по умолчанию
    default_criteria: SearchCriteria = Field(
        default_factory=lambda: SearchCriteria(max_pages=5)
    )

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

    def save_to_yaml(self, path: str | Path, *, include_operators: bool = True) -> None:
        """Экспорт текущих настроек в файл YAML."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        dump_dict = self.model_dump(mode="json", exclude=None if include_operators else {"operators"})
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
