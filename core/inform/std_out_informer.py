import logging

from core.inform.informer import Informer
from core.models import PatternEndEvent
from core.models import PatternEvent

logger = logging.getLogger("informer")


class StdOutInformer(Informer):
    def inform(self, events: list[PatternEvent]):
        for event in events:
            if isinstance(event, PatternEndEvent):
                logger.debug(
                    "PATTERN DETECTED: %s | records=%s | start_idx=%s",
                    event.type.name,
                    len(event.records),
                    event.records[-1].idx,
                )
