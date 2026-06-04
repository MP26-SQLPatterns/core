from abc import ABC
from abc import abstractmethod

from core.models import PatternEvent
from core.models import PatternType
from core.models import Query


class Detector(ABC):
    PATTERN_TYPE: PatternType = None

    @abstractmethod
    def handle_query(self, query: Query, result: list[str] | None = None) -> list[PatternEvent]:
        raise NotImplementedError

    @abstractmethod
    def clean_up(self) -> list[PatternEvent]:
        raise NotImplementedError
