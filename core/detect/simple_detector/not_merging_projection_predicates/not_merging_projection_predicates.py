import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector

from core.models import (
    LogRecord,
    PatternDetector,
    PatternEvent,
    PatternType,
    PatternEndEvent,
)

"""Not merging projection predicates searches for queries that have the different arguments in the SELECT clause but are otherwise the same."""


class NotMergingProjectionPredicatesBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()

    def matches(self, query: LogRecord, parsed=None) -> bool:
        # bucket cannot be empty
        if not self.entries:
            return True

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
            if simple_detector.extract_clause_set(current_query, clause) != simple_detector.extract_clause_set(
                base, clause
            ):
                return False

        # queries must have different projections (not necessarily disjoint sets)
        proj_current_query = simple_detector.extract_clause_set(current_query, "SELECT")
        proj_base = simple_detector.extract_clause_set(base, "SELECT")
        differences = proj_current_query.symmetric_difference(proj_base)

        if len(differences) >= 1:
            return True
        return False


class NotMergingProjectionPredicatesDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingProjectionPredicatesBucket
    PATTERN_DETECTOR = PatternDetector.NotMergingProjectionPredicates
    PATTERN_TYPE = PatternType.NotMergingProjectionPredicates
    MINIMUM_PATTERN_LEN = 3
    SEND_START_EVENT_THRESHOLD = 5
