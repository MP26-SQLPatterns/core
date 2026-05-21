import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector

from core.models import (
    LogRecord,
    PatternEvent,
    PatternType,
    PatternEndEvent,
)

"""Not merging projection predicates searches for queries that have the different arguments in the SELECT clause but are otherwise the same."""

TRIGGER = 3
STALE = 10_000


class NotMergingProjectionPredicatesBucket(simple_detector.Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__()
        self.entries.append(initial_entry)

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if not self.entries:
            return False

        base = self.entries[0].sql
        current_query = query.sql

        clauses_to_compare_for_exact_match = [
            "FROM",
            "WHERE",
            "GROUP BY",
            "ORDER BY",
            "HAVING",
        ]

        for clause in clauses_to_compare_for_exact_match:
            if simple_detector.extract_clause_set(
                current_query, clause
            ) != simple_detector.extract_clause_set(base, clause):
                return False

        # queries must have different projections (not necessarily disjoint sets)
        proj_current_query = simple_detector.extract_clause_set(current_query, "SELECT")
        proj_base = simple_detector.extract_clause_set(base, "SELECT")
        differences = proj_current_query.symmetric_difference(proj_base)

        if len(differences) >= 1:
            return True
        

class NotMergingProjectionPredicatesDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingProjectionPredicatesBucket
    PATTERN_TYPE = PatternType.NotMergingProjectionPredicates
