import re
from datetime import datetime

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
from core.detect.simple_detector.simple_detector import cached_extract_clause_set
from core.models import LogRecord
from core.models import PatternType

# Clauses that must be identical across all members of a pattern instance.
# These form both the bucket hash and the fast-path equality check in matches().
_STATIC_CLAUSES = ("FROM", "GROUP BY", "ORDER BY", "HAVING") #TODO: add SELECT here once the log generator bug is fixed, that for group subtype select my differ


def _query_static_signature(record: LogRecord) -> str:
    """Return a normalized string that contains the clauses that must be exact matches.
    Add the user id as well"""

    parts = [f"USER:{record.user_id}"]
    for clause in _STATIC_CLAUSES:
        value = " | ".join(sorted(cached_extract_clause_set(record, clause)))
        parts.append(f"{clause}:{value}")
    return "::".join(parts)


# ---------------------------------------------------------------------------
# REGEX helpers 
# ---------------------------------------------------------------------------

DECOMPOSED_RANGE_REGEX = re.compile(
    r"""
    (?P<col>\w+)\s*
    (?P<op1>>=|<=|>|<)\s*
    DATE\s*'(?P<date1>\d{4}-\d{2}-\d{2})'
    \s+AND\s+
    (?P=col)\s*
    (?P<op2>>=|<=|>|<)\s*
    DATE\s*'(?P<date2>\d{4}-\d{2}-\d{2})'
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

DECOMPOSED_LIST_REGEX = re.compile(
    r"""
    \bWHERE\b
    .*?
    (?P<col1>[\w\.]+)\s*=\s*'(?P<literal1>[A-Z]*)'
    .*?
    AND
    .*?
    (?P<col2>[\w\.]+)\s*=\s*'(?P<literal2>[A-Z]*)'
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

DECOMPOSED_GROUP_REGEX = re.compile(
    r"""
    (?P<col1>[\w.]+)\s*
    =\s*w
    '(?P<literal1>[^']*)'
    \s+AND\s+
    (?P<col2>[\w.]+)\s*
    =\s*
    '(?P<literal2>[^']*)'
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)


def extract_date_range(sql: str):
    match = DECOMPOSED_RANGE_REGEX.search(sql)
    if not match:
        return None

    d1 = datetime.fromisoformat(match.group("date1"))
    d2 = datetime.fromisoformat(match.group("date2"))

    earlier, later = sorted([d1, d2])

    return {
        "column": match.group("col"),
        "earlier_date": earlier,
        "later_date": later,
    }


def extract_list_literal(sql: str):
    match = DECOMPOSED_LIST_REGEX.search(sql)
    if not match:
        return None

    col1, col2 = sorted([match.group("col1"), match.group("col2")])

    return {
        "col1": col1,
        "col2": col2,
        "literal1": match.group("literal1"),
        "literal2": match.group("literal2"),
    }


def extract_group_literal(sql: str):
    match = DECOMPOSED_GROUP_REGEX.search(sql)
    if not match:
        return None

    col1, col2 = sorted([match.group("col1"), match.group("col2")])

    return {
        "col1": col1,
        "col2": col2,
        "literal1": match.group("literal1"),
        "literal2": match.group("literal2"),
    }


def is_range_subpattern(current_sql: str, base_sql: str):
    base_range = extract_date_range(base_sql)
    current_range = extract_date_range(current_sql)

    if not base_range or not current_range:
        return False

    if base_range["column"] != current_range["column"]:
        return False

    dates_match = (
        base_range["later_date"] == current_range["earlier_date"]
        or base_range["earlier_date"] == current_range["later_date"]
    )
    # XOR construction
    if (base_range["later_date"] == current_range["earlier_date"]) and (
        base_range["earlier_date"] == current_range["later_date"]
    ):
        dates_match = False

    return dates_match


def is_list_subpattern(current_sql: str, base_sql: str):
    base_list = extract_list_literal(base_sql)
    current_list = extract_list_literal(current_sql)

    if not base_list or not current_list:
        return False

    lists_match = {base_list["col1"], base_list["col2"]} == {
        current_list["col1"],
        current_list["col2"],
    }

    return lists_match


def is_group_subpattern(current_sql: str, base_sql: str):
    base_group = extract_group_literal(base_sql)
    current_group = extract_group_literal(current_sql)

    if not base_group or not current_group:
        return False

    # invalid cases (degenerate grouping)
    if base_group["col1"] == base_group["col2"]:
        return False
    if current_group["col1"] == current_group["col2"]:
        return False

    # must operate on same grouping columns
    same_columns = {base_group["col1"], base_group["col2"]} == {
        current_group["col1"],
        current_group["col2"],
    }

    if not same_columns:
        return False

    return True


# ---------------------------------------------------------------------------
# Bucket
# ---------------------------------------------------------------------------


class NotMergingSelectionPredicatesBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()

    @classmethod
    def compute_hash(cls, log_record: LogRecord) -> int | None:
        """Return a hash for the static part of log_record"""
        return hash(_query_static_signature(log_record))

    def _base_clauses(self, clause: str) -> frozenset[str]:
        """Return cached clause set for the current base entry"""
    
        if clause not in self.cached_clauses:
            self.cached_clauses[clause] = cached_extract_clause_set(
                self.entries[-1], clause
            )
        return self.cached_clauses[clause]

    def matches(self, query: LogRecord) -> bool:
        if not self.entries:
            return True

        # --- Fast path: static-clause equality check using cached sets -------
        for clause in _STATIC_CLAUSES:
            if cached_extract_clause_set(query, clause) != self._base_clauses(clause):
                return False

        # --- Slow path: subpattern checks (regex-heavy) ----------------------
        base_sql = self.entries[-1].sql.replace("\n", " ")
        current_sql = query.sql.replace("\n", " ")

        range_subpattern = is_range_subpattern(current_sql, base_sql)
        list_subpattern = is_list_subpattern(current_sql, base_sql)
        group_subpattern = is_group_subpattern(current_sql, base_sql)

        return range_subpattern or list_subpattern or group_subpattern


class NotMergingSelectionPredicatesDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingSelectionPredicatesBucket
    PATTERN_TYPE = PatternType.NotMergingSelectionPredicates
    MINIMUM_PATTERN_LEN = 4
    SEND_START_EVENT_THRESHOLD = 5
