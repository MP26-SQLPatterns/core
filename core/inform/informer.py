import logging
from abc import ABC, abstractmethod

from core.models import PatternEvent, PatternEndEvent

logger = logging.getLogger("informer")

class Informer(ABC):

    @abstractmethod
    def inform(self, event: PatternEvent):
        raise NotImplementedError

class StdOutInformer(Informer):

    def inform(self, event: PatternEvent):
        if isinstance(event, PatternEndEvent):
            logger.info(f"PATTERN DETECTED: {event.type.name} with {len(event.records)} queries starting from {event.records[-1].idx}")
