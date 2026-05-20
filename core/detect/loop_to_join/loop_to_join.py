import re
from collections import defaultdict

from core.detect.detector import Detector
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternStartEvent
from core.models import PatternType

TRIGGER = 5
STALE = 10_000


class LoopToJoinDetector(Detector):
    def __init__(self):
        super().__init__()
        # TODO: find / write (lru) data structure to find queries efficiently
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(list[LogRecord])

    def handle_query(self, log_record: LogRecord) -> list[PatternEvent]:
        events = []

        masked_query = re.sub(r"(=\s*)('[^']*'|\d+|\"[^\"]*\")", r"\1?", log_record.sql, flags=re.IGNORECASE)
        self.pattern_candidates[masked_query].append(log_record)

        if len(self.pattern_candidates[masked_query]) == TRIGGER:
            events.append(PatternStartEvent(type=PatternType.LoopToJoin, records=self.pattern_candidates[masked_query]))

        # clean-up stale candidates
        queries_to_delete = []
        for masked_query, records in self.pattern_candidates.copy().items():
            if records[-1].timestamp < log_record.timestamp - STALE:
                entries = self.pattern_candidates[masked_query]
                queries_to_delete.append(masked_query)
                if len(entries) >= TRIGGER:
                    events.append(PatternEndEvent(type=PatternType.LoopToJoin, records=entries))

        for masked_query in queries_to_delete:
            self.pattern_candidates.pop(masked_query)

        return events

    def clean_up(self) -> list[PatternEvent]:
        # TODO: necessary?
        pass
