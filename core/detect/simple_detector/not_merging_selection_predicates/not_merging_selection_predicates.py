"""Not-Merging-Selection-Predicates (MSP) anti-pattern templates.

Pattern recipe (MSP). Three flavors:
    - Range fragmentation: split a date range into N sub-ranges; each
      sub-query handles one slice.
    - IN-list expansion: turn a single `IN (a, b, c, ...)` predicate into
      one query per element.
    - Group-by fragmentation: emit one query per discrete GROUP BY value.
"""

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector

from core.models import (
    LogRecord,
    PatternEvent,
    PatternType,
    PatternEndEvent,
)
import re
from datetime import datetime
import logging

# REGEX
DATE_REGEX = re.compile(r"DATE\s*'(?P<date>\d{4}-\d{2}-\d{2})'", re.IGNORECASE)

BROKEN_RANGE_REGEX = re.compile(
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

BROKEN_LIST_REGEX = re.compile(
    r"""
    \bWHERE\b
    .*?
    (?P<col1>[\w\.]+)\s*=\s*'(?P<literal1>[^']+)'
    .*?
    AND
    .*?
    (?P<col2>[\w\.]+)\s*=\s*'(?P<literal2>[^']+)'
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

BROKEN_GROUP_REGEX = re.compile(
    r"""
    (?P<col1>\w+)\s*
    =\s*w
    '(?P<literal1>\w*)'
    \s+AND\s+
    (?P<col2>\w+)\s*
    =\s*
    '(?P<literal2>\w*)'
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

TRIGGER = 3
STALE = 10_000


def extract_date_range(sql: str):
    match = BROKEN_RANGE_REGEX.search(sql)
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
    match = BROKEN_LIST_REGEX.search(sql)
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
    match = BROKEN_GROUP_REGEX.search(sql)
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
        """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### Not 2 ranges found########\n")"""
        return False

    if base_range["column"] != current_range["column"]:
        """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### Ranges on different columns ########\n")"""
        return False

    dates_match = (
        base_range["later_date"] == current_range["earlier_date"]
        or base_range["earlier_date"] == current_range["later_date"]
    )
    """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### Dates match? ########\n")
        f.write(str(dates_match))
        f.write("\n ##### Base Earlier date, later date: ########\n")
        f.write(str(base_range["earlier_date"]))
        f.write(str(base_range["later_date"]))
        f.write("\n ##### Current Earlier date, later date: ########\n")
        f.write(str(current_range["earlier_date"]))
        f.write(str(current_range["later_date"]))"""
    return dates_match


def is_list_subpattern(current_sql: str, base_sql: str):
    base_list = extract_list_literal(base_sql)
    current_list = extract_list_literal(current_sql)

    if not base_list or not current_list:
        """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### at least one list not found ########\n")"""
        return False

    lists_match = {base_list["col1"], base_list["col2"]} == {
        current_list["col1"],
        current_list["col2"],
    }
    """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### base_list[col1], current_list[col1] ########\n")
        f.write(str(base_list["col1"]))
        f.write(str(current_list["col1"]))
        f.write("\n ##### base_list[col2], current_list[col2] ########\n")
        f.write(str(base_list["col2"]))
        f.write(str(current_list["col2"]))
        f.write("\n ##### Lists match? ########\n")
        f.write(str(lists_match))"""

    return lists_match


def is_group_subpattern(current_sql: str, base_sql: str):
    base_group = extract_group_literal(base_sql)
    current_group = extract_group_literal(current_sql)

    if not base_group or not current_group:
        """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### at least one group not found ########\n")"""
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

    """with open("file.txt", "a", encoding="utf-8") as f:
        f.write("\n ##### Groups match? ########\n")
        f.write(str(same_columns))"""

    if not same_columns:
        return False

    return True


def remove_newlines(query: str) -> str:
    return query.replace("\n", " ")


class NotMergingSelectionPredicatesBucket(simple_detector.Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__()
        self.entries.append(initial_entry)

    def matches(self, query: LogRecord):
        if not self.entries:
            return False

        base = remove_newlines(self.entries[0].sql)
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
                """with open("file.txt", "a", encoding="utf-8") as f:
                f.write("\n #####ELIMITATED THE FOLLOWING PAIR: ########\n")
                f.write("BASE:\n")
                f.write(base)
                f.write("CURRENT QUERY:\n")
                f.write(current_query)
                f.write("FROM:")
                f.write(
                    str(simple_detector.extract_clause_set(current_query, "FROM"))
                )"""
                return False

        """with open("file.txt", "a", encoding="utf-8") as f:
            f.write("\n##### QUERY PAIR #####\n ")
            f.write(base)
            f.write(current_query)
            f.write("---------- \n")"""

        range_subpattern = is_range_subpattern(current_query, base)
        list_subpattern = is_list_subpattern(current_query, base)
        group_subpattern = is_group_subpattern(current_query, base)

        is_msp = range_subpattern or list_subpattern or group_subpattern

        """with open("file.txt", "a", encoding="utf-8") as f:
            f.write("\n##### is MSP? ##### \n ")
            f.write(str(is_msp))"""

        return is_msp


class NotMergingSelectionPredicatesDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingSelectionPredicatesBucket
    PATTERN_TYPE = PatternType.NotMergingSelectionPredicates
