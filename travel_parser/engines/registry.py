"""Реестр и фабрика для управления поисковыми движками туров."""
from typing import Dict, List, Optional, Type
from travel_parser.domain.enums import EngineType
from travel_parser.domain.models import OperatorConfig
from travel_parser.engines.base import BaseEngine
from travel_parser.engines.panteon_engine import PanteonCanaryEngine
from travel_parser.engines.playwright_engine import PlaywrightSamoEngine
from travel_parser.engines.samo_engine import SamoTourEngine
from travel_parser.utils.http_client import ResilientHttpClient
from travel_parser.utils.logger import logger


class EngineRegistry:
    """Реестр и фабрика для создания и управления движками туроператоров."""

    _engine_classes: Dict[EngineType, Type[BaseEngine]] = {
        EngineType.SAMO: SamoTourEngine,
        EngineType.PANTEON_CANARY: PanteonCanaryEngine,
        EngineType.PLAYWRIGHT_SAMO: PlaywrightSamoEngine,
    }

    def __init__(self, http_client: Optional[ResilientHttpClient] = None) -> None:
        self.http_client = http_client or ResilientHttpClient()
        self._instances: Dict[str, BaseEngine] = {}

    @classmethod
    def register_engine_class(cls, engine_type: EngineType, engine_cls: Type[BaseEngine]) -> None:
        """Регистрация нового класса реализации движка для определенного типа EngineType."""
        cls._engine_classes[engine_type] = engine_cls
        logger.info(f"Registered engine class {engine_cls.__name__} for type {engine_type.value}")

    def create_engine(self, config: OperatorConfig) -> BaseEngine:
        """Создание экземпляра движка для указанной конфигурации оператора."""
        engine_cls = self._engine_classes.get(config.engine_type)
        if not engine_cls:
            logger.warning(
                f"No specific engine class registered for {config.engine_type.value}. "
                f"Defaulting to SamoTourEngine."
            )
            engine_cls = SamoTourEngine

        engine_instance = engine_cls(config=config, http_client=self.http_client)
        self._instances[config.id] = engine_instance
        return engine_instance

    def initialize_from_configs(self, configs: List[OperatorConfig]) -> None:
        """Инициализация и кэширование движков для всех переданных конфигураций операторов."""
        self._instances.clear()
        for cfg in configs:
            if cfg.enabled:
                self.create_engine(cfg)

    def get_engine(self, operator_id: str) -> Optional[BaseEngine]:
        """Получить экземпляр движка по ID оператора."""
        return self._instances.get(operator_id)

    def get_all_engines(self) -> List[BaseEngine]:
        """Возвращает все инициализированные экземпляры движков."""
        return list(self._instances.values())

    def get_employer_engines(self) -> List[BaseEngine]:
        """Возвращает экземпляры движков, относящиеся к нанимателю."""
        return [eng for eng in self._instances.values() if eng.is_employer]

    def get_competitor_engines(self) -> List[BaseEngine]:
        """Возвращает экземпляры движков, относящиеся к конкурентам."""
        return [eng for eng in self._instances.values() if not eng.is_employer]
