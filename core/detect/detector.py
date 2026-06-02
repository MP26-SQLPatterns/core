from abc import ABC
from abc import abstractmethod

from core.models import Query
from core.models import PatternEvent


class Detector(ABC):
    @abstractmethod
    def handle_query(self, query: Query) -> list[PatternEvent]:
        raise NotImplementedError
    
    @abstractmethod
    def clean_up(self) -> list[PatternEvent]:
        raise NotImplementedError
