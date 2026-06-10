import logging
from abc import ABC
from abc import abstractmethod

from core.models import PatternEndEvent
from core.models import PatternEvent

logger = logging.getLogger("informer")


class Informer(ABC):
    @abstractmethod
    def inform(self, event: PatternEvent):
        raise NotImplementedError


class StdOutInformer(Informer):
    def inform(self, events: list[PatternEvent]):
        for event in events:
            if isinstance(event, PatternEndEvent):
                logger.debug(
                    f"PATTERN DETECTED: {event.type.name} detected {event.type.name} with {len(event.records)} queries"
                    f" starting from {event.records[-1].idx}"
                )
