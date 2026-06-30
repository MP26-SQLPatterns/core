import re

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
from core.models import LogRecord
from core.models import PatternType
from schema.tpch import RELATIONSHIPS

RELATIONSHIP_SET = {(r.source, r.target) for r in RELATIONSHIPS} | {
    (r.target, r.source) for r in RELATIONSHIPS
}

_VARYING_PREDICATE_RE = re.compile(
    r"^([\w.]+)\s*=\s*(\d*)$",
    re.IGNORECASE,
)


def _mask_varying_predicate(predicate: str) -> str:
    """Replace the literal value in a simple equality predicate with a placeholder (?)"""
    m = _VARYING_PREDICATE_RE.match(predicate.strip())
    if m:
        return f"{m.group(1)} = ?"
    return predicate


def _query_static_signature(record: LogRecord) -> str:
    """Return a normalised, masked string that is identical for all 'n' queries in a LoopToJoin pattern instance."""
    sql = record.sql.replace("\n", " ")

    select_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "SELECT")))
    from_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "FROM")))

    raw_where = simple_detector.extract_clause_set(sql, "WHERE")
    masked_where = " | ".join(sorted(_mask_varying_predicate(p) for p in raw_where))

    return f"SELECT:{select_part}::FROM:{from_part}::WHERE:{masked_where}"


class LoopToJoinBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()
        self.plus_one_found: bool = False

    @classmethod
    def compute_hash(cls, log_record: LogRecord) -> int | None:
        sql = log_record.sql.replace("\n", " ")
        from_tables = simple_detector.extract_clause_set(sql, "FROM")
        if len(from_tables) < 2:
            return None
        return hash(_query_static_signature(log_record))

    def is_complete(self) -> bool:
        """A LoopToJoin pattern is only valid if a matching +1 query was found."""
        return self.plus_one_found

    # ------------------------------------------------------------------
    # Schema-level matching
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
        if not self.entries:
            return True

        # reject single-table queries (+1 queries) — they join the bucket later, when there are already some loop entries in the bucket
        sql = query.sql.replace("\n", " ")
        if len(simple_detector.extract_clause_set(sql, "FROM")) < 2:
            return False

        base = self.entries[-1].sql.replace("\n", " ")

        for clause in ["SELECT"]:
            if simple_detector.extract_clause_set(
                sql, clause
            ) != simple_detector.extract_clause_set(base, clause):
                return False

        # queries must have the same number of selection predicates in the WHERE clause
        sel_current = simple_detector.extract_clause_set(sql, "WHERE")
        sel_base = simple_detector.extract_clause_set(base, "WHERE")
        if len(sel_current) == len(sel_base):
            differences = sel_current.symmetric_difference(sel_base)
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
    MINIMUM_PATTERN_LEN = 7
    SEND_START_EVENT_THRESHOLD = 7

    def __init__(self) -> None:
        super().__init__()
        self._plus_one_buffer: list[LogRecord] = []

    def handle_query(self, log_record):
        # buffer single-table queries as +1 candidates
        sql = log_record.sql.replace("\n", " ")
        if len(simple_detector.extract_clause_set(sql, "FROM")) < 2:
            self._plus_one_buffer.append(log_record)
            # evict old entries
            cutoff = max(
                (
                    log_record.timestamp
                    - (self.PARTNERED_TIME * self.MINIMUM_PATTERN_LEN)
                    - self.SINGLE_TIME
                ),
                0,
            )
            self._plus_one_buffer = [
                r for r in self._plus_one_buffer if r.timestamp >= cutoff
            ]
        return super().handle_query(log_record)

    def on_threshold_reached(self, bucket: LoopToJoinBucket) -> None:
        if bucket.plus_one_found:
            return

        first_n = bucket.entries[0]
        for candidate in reversed(self._plus_one_buffer):
            if candidate.user_id != first_n.user_id:
                continue
            if candidate.timestamp > first_n.timestamp:
                continue
            if self.schema_match_records(candidate, first_n):
                bucket.entries.insert(0, candidate)
                bucket.plus_one_found = True
                return

        # no matching +1 query found; SimpleDetector will discard this bucket instead of emitting it

    def schema_match_records(self, plus_one, first_n):
        return LoopToJoinBucket().schema_match(
            plus_one.sql.replace("\n", " "), first_n.sql.replace("\n", " ")
        )
