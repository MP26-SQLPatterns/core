import logging

from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import Workload

logger = logging.getLogger("checker")


class GroundTruthChecker:
    def __init__(self, workload: Workload):
        self.workload = workload

    def check(self, pattern_events: list[PatternEvent]):
        end_events = list(
            filter(lambda e: isinstance(e, PatternEndEvent), pattern_events)
        )

        successful_patterns = 0

        for end_event in end_events:
            success = True
            for entry in end_event.records:
                if (
                    end_event.type != self.workload.entries[entry.idx].pattern
                    and end_event.type != self.workload.entries[entry.idx].lookalike_for
                ):
                    logger.warning(
                        f"WRONG PATTERN for index {entry.idx} with pattern {end_event.type} != {self.workload.entries[entry.idx].pattern}"
                    )
                    success = False

            if success:
                successful_patterns += 1

        logger.info("---")
        logger.info(
            f"Number of successful patterns: {successful_patterns}/{len(end_events)}"
        )
