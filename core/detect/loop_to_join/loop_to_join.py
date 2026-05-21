import re
from collections import defaultdict

from core.detect.detector import Detector
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternStartEvent
from core.models import PatternType

TRIGGER = 3
STALE = 10_000

WHERE_REGEX = re.compile(
    r"\bwhere\b\s+(?P<predicate>.*?)(?=\s+(?:group\s*by|order\s*by|having|limit|offset|union|except|intersect)\b|\s*\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)
SELECT_FROM_REGEX = re.compile(
    r"\bSELECT\b.*?(?=\bWHERE\b)",
    flags=re.IGNORECASE,
)

class Bucket:
    def __init__(self) -> None:
        self.entries = []
    
    def matches(query):
        pass

class LoopToJoinBucket(Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__()
        self.entries.append(initial_entry)

    def extract_selection_predicates_set(self, query):
        match = WHERE_REGEX.search(query)
        if match:
            selection_predicates_str = match.group(1)
            conditions = re.split(r"\b(?:AND|OR)\b", selection_predicates_str, flags=re.IGNORECASE)
            return set([c.strip() for c in conditions if c.strip()])
        else:
            return set()
        
    def extract_projection_predicates_str(self, query):
        match = SELECT_FROM_REGEX.search(query)
        if match:
            return match.group(0).strip()
        else:
            return ""

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if len(self.entries) > 0:
            # projection predicates must be identical
            if self.extract_projection_predicates_str(query.sql) != self.extract_projection_predicates_str(self.entries[0].sql):
                return False
            query_selection_predicates = self.extract_selection_predicates_set(query.sql)
            bucket_selection_predicates = self.extract_selection_predicates_set(self.entries[0].sql)
            # the number of predicates must be the same
            if len(query_selection_predicates) == len(bucket_selection_predicates):
                differences = query_selection_predicates.symmetric_difference(bucket_selection_predicates)
                # there must be exactly one predicate that is different, therefore there are two elements that are not in both
                if len(differences) == 2:
                    parts = [re.split(r"\s*(>=|<=|!=|<>|=|>|<)\s*", d, maxsplit=1, flags=re.IGNORECASE) for d in differences]
                    # this predicate must be an '=' predicate where its variable is the same and only the value is different
                    if parts[0][1] == "=" and parts[1][1] == "=" and parts[0][0] == parts[1][0]:
                        return True
        return False

class LoopToJoinDetector(Detector):
    def __init__(self):
        super().__init__()
        # TODO: find / write (lru) data structure to find queries efficiently
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(list[LogRecord])

        self.buckets = set()


    def handle_query(self, log_record: LogRecord) -> PatternEvent | None:
        event = None
        for b in list(self.buckets):
            if b.entries[-1].timestamp < log_record.timestamp - STALE:
                if len(b.entries) >= TRIGGER:
                    event = PatternEndEvent(type=PatternType.LoopToJoin, records=b.entries)
                self.buckets.remove(b)
                continue
            if b.matches(log_record):
                b.entries.append(log_record)
                return
            
        self.buckets.add(LoopToJoinBucket(log_record))
        return event

    def clean_up(self) -> list[PatternEvent]:
        # TODO: necessary?
        pass
