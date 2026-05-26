import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
import re
from core.detect.detector import Detector
from core.models import (
    LogRecord,
    PatternEvent,
    PatternStartEvent,
    PatternType,
    PatternEndEvent,
)

TRIGGER = 3
STALE = 10_000


class LoopToJoinBucket(simple_detector.Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__()
        self.entries.append(initial_entry)

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if not self.entries:
            return False

        base = self.entries[0].sql.replace("\n", " ")
        current_query = query.sql.replace("\n", " ")

        clauses_to_compare_for_exact_match = [
            "SELECT",
        ]

        for clause in clauses_to_compare_for_exact_match:
            if simple_detector.extract_clause_set(
                current_query, clause
            ) != simple_detector.extract_clause_set(base, clause):
                return False

        # queries must have the same number of selection predicates in the WHERE clause
        sel_current_query = simple_detector.extract_clause_set(current_query, "WHERE")
        sel_base = simple_detector.extract_clause_set(base, "WHERE")
        if len(sel_current_query) == len(sel_base):
            differences = sel_current_query.symmetric_difference(sel_base)
            # there must be exactly one predicate that is different, therefore there are two elements that are not in both
            if len(differences) == 2:
                parts = [
                    re.split(
                        r"\s*(>=|<=|!=|<>|=|>|<)\s*", d, maxsplit=1, flags=re.IGNORECASE
                    )
                    for d in differences
                ]
                # this predicate must be an '=' predicate where its variable is the same and only the value is different
                if len(parts[0]) > 2 and len(parts[1]) > 2:
                    if (
                        parts[0][1] == "="
                        and parts[1][1] == "="
                        and parts[0][0] == parts[1][0]
                    ):
                        return True
                    
        return False


class LoopToJoinDetector(SimpleDetector):
    BUCKET_CLASS = LoopToJoinBucket
    PATTERN_TYPE = PatternType.LoopToJoin
