import re

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
from core.models import LogRecord
from core.models import PatternType
from schema.tpch import RELATIONSHIPS

RELATIONSHIP_SET = {(r.source, r.target) for r in RELATIONSHIPS} | {
    (r.target, r.source) for r in RELATIONSHIPS
}

# Matches a single '=' predicate whose RHS is a plain literal (number or
# quoted string), e.g.  "o_custkey = 120114"  or  "status = 'F'"
# Group 1 = column name (with optional table qualifier)
# Group 2 = the literal value
_VARYING_PREDICATE_RE = re.compile(
    r"^([\w.]+)\s*=\s*(\d+|'[^']*')$",
    re.IGNORECASE,
)


def _mask_varying_predicate(predicate: str) -> str:
    """Replace the literal value in a simple equality predicate with a placeholder (?)"""
    m = _VARYING_PREDICATE_RE.match(predicate.strip())
    if m:
        return f"{m.group(1)} = ?"
    return predicate

def _query_static_signature(sql: str) -> str:
    """Return a normalised, masked string that is identical for all 'n'
    queries in a LoopToJoin pattern instance.

    The varying equality predicate (e.g. ``o_custkey = <value>``) is
    replaced with ``o_custkey = ?`` before hashing so that queries that
    differ only in that bound value share the same signature.
    """
    sql = sql.replace("\n", " ")

    select_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "SELECT")))
    from_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "FROM")))

    raw_where = simple_detector.extract_clause_set(sql, "WHERE")
    masked_where = " | ".join(sorted(_mask_varying_predicate(p) for p in raw_where))

    return f"SELECT:{select_part}::FROM:{from_part}::WHERE:{masked_where}"


class LoopToJoinBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()

    @classmethod
    def compute_hash(self, log_record: LogRecord) -> int | None:
        """Return a hash for the static part of log_record if it looks like a n query (not like a +1 query)
        if the query's WHERE clause contains at least one plain-literal equality predicate, treat it as an 'n' query."""
        sql = log_record.sql.replace("\n", " ")
        where_parts = simple_detector.extract_clause_set(sql, "WHERE")
        has_varying = any(_VARYING_PREDICATE_RE.match(p.strip()) for p in where_parts)
        if not has_varying:
            return None

        return hash(_query_static_signature(sql))

    # ------------------------------------------------------------------
    # Schema-level matching (unchanged from original)
    # ------------------------------------------------------------------

    def schema_match(
        self, plus_one_query: str, first_loop_query_candidate: str
    ) -> bool:
        """Check for key/foreign key relationships that look like this:
        plus_one_query: SELECT tableA_PK ... FROM tableA ...
        first_loop_query_candidate: SELECT ... FROM tableB, ... WHERE tableB_FK = ??
        tableB_FK is a foreign key for tableA_PK"""

        plus_one_query_select = simple_detector.extract_clause_set(
            plus_one_query, "SELECT"
        )

        if not plus_one_query_select:
            return False

        first_loop_query_candidate_where = simple_detector.extract_clause_set(
            first_loop_query_candidate, "WHERE"
        )
        if not first_loop_query_candidate_where:
            return False
        else:
            # check that the candidate one has the pattern WHERE FK = ??
            for i in first_loop_query_candidate_where:
                parts = re.split(r"\s*(<=|>=|<>|!=|=|<|>)\s*", i)
                if len(parts) < 3:
                    continue

                col, op, value = parts[0].strip(), parts[1], parts[2].strip()
                if op != "=":
                    continue

                # check if any combination of these columns from base and candidate are in RELATIONSHIPS
                for j in plus_one_query_select:
                    if (j, col) in RELATIONSHIP_SET and (
                        col,
                        value,
                    ) not in RELATIONSHIP_SET:
                        return True
            return False

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if not self.entries:
            return True

        # the base is the query LAST added to the bucket
        base = self.entries[-1].sql.replace("\n", " ")
        current_query = query.sql.replace("\n", " ")

        # CASE 1: only the +1 query is in the bucket
        if len(self.entries) == 1:
            # check that base has a Primary Key of some table or * in the select statement
            matches = self.schema_match(base, current_query)
            return matches

        # CASE 2:
        # after we have found the +1 query and the first of the n queries
        clauses_to_compare_for_exact_match = ["SELECT"]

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
    MINIMUM_PATTERN_LEN = 3
    SEND_START_EVENT_THRESHOLD = 5
