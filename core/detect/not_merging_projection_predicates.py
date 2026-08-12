"""Not merging projection predicates: queries that differ only in their SELECT
arguments but are otherwise identical."""

from core.detect.bucket_based_detector import Bucket
from core.detect.bucket_based_detector import BucketBasedDetector
from core.models import LogRecord
from core.models import PatternType
from core.utils import extract_clause_set


def _query_static_signature(sql: str) -> str:
    """Return a normalized string that contains the clauses that must be exact matches."""
    from_part = " | ".join(sorted(extract_clause_set(sql, "FROM")))
    where_part = " | ".join(sorted(extract_clause_set(sql, "WHERE")))
    group_by_part = " | ".join(sorted(extract_clause_set(sql, "GROUP BY")))
    order_by_part = " | ".join(sorted(extract_clause_set(sql, "ORDER BY")))
    having_part = " | ".join(sorted(extract_clause_set(sql, "HAVING")))

    return (
        f"FROM:{from_part}::WHERE:{where_part}::GROUP BY:{group_by_part}::"
        f"ORDER BY:{order_by_part}::HAVING:{having_part}"
    )


class NotMergingProjectionPredicatesBucket(Bucket):
    def __init__(self) -> None:
        super().__init__()

    @staticmethod
    def compute_hash(self, log_record: LogRecord) -> int | None:
        """Return a hash for the static part of log_record"""
        sql = log_record.sql.replace("\n", " ")
        return hash(_query_static_signature(sql))

    def matches(self, query: LogRecord) -> bool:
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
            if extract_clause_set(current_query, clause) != extract_clause_set(base, clause):
                return False

        # queries must have different projections (not necessarily disjoint sets)
        proj_current_query = extract_clause_set(current_query, "SELECT")
        proj_base = extract_clause_set(base, "SELECT")
        differences = proj_current_query.symmetric_difference(proj_base)

        if len(differences) >= 1:
            return True
        return False


class NotMergingProjectionPredicatesDetector(BucketBasedDetector):
    BUCKET_CLASS = NotMergingProjectionPredicatesBucket
    PATTERN_TYPE = PatternType.NotMergingProjectionPredicates
    MINIMUM_PATTERN_LEN = 3
    SEND_START_EVENT_THRESHOLD = 5
