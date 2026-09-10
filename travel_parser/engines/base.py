"""Абстрактный интерфейс базового класса для поисковых движков туров."""
from abc import ABC, abstractmethod
from typing import List
from travel_parser.domain.models import OperatorConfig, SearchCriteria, TourOffer
from travel_parser.utils.http_client import ResilientHttpClient
from travel_parser.utils.logger import get_operator_logger


class BaseEngine(ABC):
    """Абстрактный базовый класс для всех движков сбора данных туроператоров."""

    def __init__(self, config: OperatorConfig, http_client: ResilientHttpClient) -> None:
        self.config = config
        self.http_client = http_client
        self.logger = get_operator_logger(config.name)

    @property
    def operator_id(self) -> str:
        return self.config.id

    @property
    def operator_name(self) -> str:
        return self.config.name

    @property
    def is_employer(self) -> bool:
        return self.config.role.value == "employer"

    @abstractmethod
    async def search(self, criteria: SearchCriteria) -> List[TourOffer]:
        """Выполнить поисковый запрос и вернуть нормализованный список предложений туров."""
        pass

    @abstractmethod
    async def check_health(self) -> bool:
        """Выполнить быструю проверку доступности сайта туроператора."""
        pass
