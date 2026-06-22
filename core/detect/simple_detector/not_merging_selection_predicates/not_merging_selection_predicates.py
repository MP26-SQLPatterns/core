import re
from datetime import datetime

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
from core.models import LogRecord
from core.models import PatternType


def _query_static_signature(sql: str) -> str:
    """Return a normalized string that contains the clauses that must be exact matches."""
    from_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "FROM")))
    group_by_part = " | ".join(
        sorted(simple_detector.extract_clause_set(sql, "GROUP BY"))
    )
    order_by_part = " | ".join(
        sorted(simple_detector.extract_clause_set(sql, "ORDER BY"))
    )
    having_part = " | ".join(sorted(simple_detector.extract_clause_set(sql, "HAVING")))

    return f"FROM:{from_part}::GROUP BY:{group_by_part}::ORDER BY:{order_by_part}::HAVING:{having_part}"


# REGEX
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


def remove_newlines(query: str) -> str:
    return query.replace("\n", " ")


class NotMergingSelectionPredicatesBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()

    def compute_hash(self, log_record: LogRecord) -> int | None:
        """Return a hash for the static part of log_record"""
        sql = log_record.sql.replace("\n", " ")
        return hash(_query_static_signature(sql))

    def matches(self, query: LogRecord):
        if not self.entries:
            return True

        base = remove_newlines(self.entries[-1].sql)
        current_query = remove_newlines(query.sql)

        clauses_to_compare_for_exact_match = [
            "FROM",
            "GROUP BY",
            "ORDER BY",
            "HAVING",
        ]

        for clause in clauses_to_compare_for_exact_match:
            if simple_detector.extract_clause_set(
                current_query, clause
            ) != simple_detector.extract_clause_set(base, clause):
                return False

        range_subpattern, list_subpattern, group_subpattern = False, False, False
        range_subpattern = is_range_subpattern(current_query, base)
        list_subpattern = is_list_subpattern(current_query, base)
        group_subpattern = is_group_subpattern(current_query, base)

        is_msp = range_subpattern or list_subpattern or group_subpattern

        return is_msp


class NotMergingSelectionPredicatesDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingSelectionPredicatesBucket
    PATTERN_TYPE = PatternType.NotMergingSelectionPredicates
    MINIMUM_PATTERN_LEN = 4
    SEND_START_EVENT_THRESHOLD = 5
