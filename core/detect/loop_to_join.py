import re
from collections import deque

from core.detect.bucket_based_detector import Bucket
from core.detect.bucket_based_detector import BucketBasedDetector
from core.detect.bucket_based_detector import cached_extract_clause_set
from core.models import LogRecord
from core.models import PatternType
from core.utils import extract_clause_set
from schema.tpch import RELATIONSHIPS

RELATIONSHIP_SET = {(r.source, r.target) for r in RELATIONSHIPS} | {(r.target, r.source) for r in RELATIONSHIPS}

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

    select_part = " | ".join(sorted(extract_clause_set(sql, "SELECT")))
    from_part = " | ".join(sorted(extract_clause_set(sql, "FROM")))

    raw_where = extract_clause_set(sql, "WHERE")
    masked_where = " | ".join(sorted(_mask_varying_predicate(p) for p in raw_where))

    return f"SELECT:{select_part}::FROM:{from_part}::WHERE:{masked_where}"


class LoopToJoinBucket(Bucket):
    def __init__(self) -> None:
        super().__init__()
        self.plus_one_found: bool = False

    @staticmethod
    def compute_hash(cls, log_record: LogRecord) -> int | None:
        sql = log_record.sql.replace("\n", " ")
        from_tables = extract_clause_set(sql, "FROM")
        if len(from_tables) < 2:
            return None
        return hash(_query_static_signature(log_record))

    def is_complete(self) -> bool:
        """A LoopToJoin pattern is only valid if a matching +1 query was found."""
        return self.plus_one_found

    # ------------------------------------------------------------------
    # Schema-level matching
    # ------------------------------------------------------------------

    @staticmethod
    def schema_match(plus_one_query: str, first_loop_query_candidate: str) -> bool:
        """Check for key/foreign key relationships that look like this:
        plus_one_query: SELECT tableA_PK ... FROM tableA ...
        first_loop_query_candidate: SELECT ... FROM tableB, ... WHERE tableB_FK = ??
        tableB_FK is a foreign key for tableA_PK"""

        plus_one_query_select = extract_clause_set(plus_one_query, "SELECT")

        if not plus_one_query_select:
            return False

        first_loop_query_candidate_where = extract_clause_set(first_loop_query_candidate, "WHERE")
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

        # reject single-table queries (+1 queries) — they join the bucket later,
        # once there are already some loop entries in the bucket
        sql = query.sql.replace("\n", " ")
        if len(extract_clause_set(sql, "FROM")) < 2:
            return False

        base = self.entries[-1]

        if cached_extract_clause_set(query, "SELECT") != cached_extract_clause_set(base, "SELECT"):
            return False

        # queries must have the same number of selection predicates in the WHERE clause
        sel_current = cached_extract_clause_set(query, "WHERE")
        sel_base = cached_extract_clause_set(base, "WHERE")
        if len(sel_current) == len(sel_base):
            differences = sel_current.symmetric_difference(sel_base)
            # exactly one predicate differs, so two elements are not shared by both sets
            if len(differences) == 2:
                parts = [
                    re.split(r"\s*(>=|<=|!=|<>|=|>|<)\s*", d, maxsplit=1, flags=re.IGNORECASE) for d in differences
                ]
                # this predicate must be an '=' predicate where its variable is the same and only the value is different
                if len(parts[0]) > 2 and len(parts[1]) > 2:
                    if parts[0][1] == "=" and parts[1][1] == "=" and parts[0][0] == parts[1][0]:
                        return True

        return False


class LoopToJoinDetector(BucketBasedDetector):
    BUCKET_CLASS = LoopToJoinBucket
    PATTERN_TYPE = PatternType.LoopToJoin
    MINIMUM_PATTERN_LEN = 7
    SEND_START_EVENT_THRESHOLD = 8

    def __init__(self) -> None:
        super().__init__()
        self._plus_one_buffer: deque[LogRecord] = deque()

    def handle_query(self, log_record):
        self._plus_one_buffer.append(log_record)
        cutoff = max(
            log_record.timestamp - (self.PARTNERED_TIME * self.MINIMUM_PATTERN_LEN) - self.SINGLE_TIME,
            0,
        )
        while self._plus_one_buffer and self._plus_one_buffer[0].timestamp < cutoff:
            self._plus_one_buffer.popleft()
        return super().handle_query(log_record)

    def on_threshold_reached(self, bucket: LoopToJoinBucket) -> None:
        if bucket.plus_one_found:
            return

        first_n = bucket.entries[0]
        bucket_entry_ids = {e.idx for e in bucket.entries}

        for candidate in reversed(self._plus_one_buffer):
            if candidate.idx in bucket_entry_ids:
                continue
            if candidate.user_id != first_n.user_id:
                continue
            if candidate.timestamp > first_n.timestamp:
                continue
            if self.schema_match_records(candidate, first_n):
                bucket.entries.insert(0, candidate)
                bucket.plus_one_found = True
                return

        # no matching +1 query found; BucketBasedDetector will discard this bucket instead of emitting it

    @staticmethod
    def schema_match_records(plus_one, first_n):
        return LoopToJoinBucket().schema_match(plus_one.sql.replace("\n", " "), first_n.sql.replace("\n", " "))
