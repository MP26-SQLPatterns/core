import logging

from abc import ABC, abstractmethod

from core.models import PatternEvent

logger = logging.getLogger("informer")

class Informer(ABC):
    @abstractmethod
    def inform(self, event: list[PatternEvent]):
        raise NotImplementedError