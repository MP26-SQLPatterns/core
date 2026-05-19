import re
from collections import defaultdict

from core.detect.detector import Detector
from core.models import LogRecord, PatternEvent, PatternStartEvent, PatternType, PatternEndEvent

TRIGGER = 5
STALE = 10_000


class LoopToJoinDetector(Detector):
    def __init__(self):
        super().__init__()
        # TODO: find / write (lru) data structure to find queries efficiently
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(list[LogRecord])

    def handle_query(self, log_record: LogRecord) -> PatternEvent | None:

        masked_query = re.sub(r"(=\s*)('[^']*'|\d+|\"[^\"]*\")", r"\1?", log_record.sql, flags=re.IGNORECASE)
        self.pattern_candidates[masked_query].append(log_record)

        if len(self.pattern_candidates[masked_query]) == TRIGGER:
            return PatternStartEvent(type=PatternType.LoopToJoin, records=self.pattern_candidates[masked_query])

        # clean-up stale candidates
        queries_to_delete = []
        event = None
        for masked_query, records in self.pattern_candidates.copy().items():
            if records[-1].timestamp < log_record.timestamp - STALE:
                entries = self.pattern_candidates[masked_query]
                queries_to_delete.append(masked_query)
                if len(entries) >= TRIGGER:
                    event = PatternEndEvent(type=PatternType.LoopToJoin, records=entries)

        for masked_query in queries_to_delete:
            self.pattern_candidates.pop(masked_query)

        return event

    def clean_up(self) -> list[PatternEvent]:
        pass

