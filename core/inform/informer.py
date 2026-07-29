import logging
from abc import ABC
from abc import abstractmethod

from core.models import PatternEvent
from core.pattern_storage import PatternStorage

logger = logging.getLogger("informer")


class Informer(ABC):
    def __init__(self, storage: PatternStorage):
        self.storage = storage

    @abstractmethod
    def inform(
        self,
        events: list[PatternEvent] | None = None,
        final: bool = False,
        benchmarks: dict[int, dict] | None = None,
    ):
        raise NotImplementedError
