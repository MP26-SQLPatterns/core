import logging

from abc import ABC, abstractmethod

from core.models import PatternEvent
from core.pattern_storage.pattern_storage import PatternStorage

logger = logging.getLogger("informer")


class Informer(ABC):
    @abstractmethod
    def inform(self, event: list[PatternEvent], pattern_storage: PatternStorage):
        raise NotImplementedError
