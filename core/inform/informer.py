import logging
from abc import ABC
from abc import abstractmethod

from core.models import PatternEvent
from core.pattern_storage.pattern_storage import PatternStorage

logger = logging.getLogger("informer")


class Informer(ABC):
    def __init__(self, storage: PatternStorage):
        self.storage = storage

    @abstractmethod
    def inform(self, event: list[PatternEvent], final: bool = False):
        raise NotImplementedError
