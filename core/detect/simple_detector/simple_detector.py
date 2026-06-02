from abc import abstractmethod
import re
from collections import defaultdict

from core.detect.detector import Detector
from core.models import (
    LogRecord,
    PatternEvent,
    PatternStartEvent,
    PatternType,
    PatternEndEvent,
)

#### REGEX ####

CLAUSE_BOUNDARY = r"\bWHERE\b|\bGROUP\s*BY\b|\bHAVING\b|\bORDER\s*BY\b|\bLIMIT\b|\bOFFSET\b|\bUNION\b|\bEXCEPT\b|\bINTERSECT\b"

SELECT_REGEX = re.compile(
    r"\bSELECT\b\s*(?P<select>.*?)(?=\bFROM\b)",
    flags=re.IGNORECASE | re.DOTALL,
)  # TODO/Remark: This assumes simple SQL structure. Queries with a nested structure like this "SELECT ... (SELECT ...) ... FROM" are not represented

FROM_REGEX = re.compile(
    r"\bFROM\b\s*(?P<from>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

WHERE_REGEX = re.compile(
    r"\bWHERE\b\s+(?P<where>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

GROUP_BY_REGEX = re.compile(
    r"\bGROUP\s*BY\b\s+(?P<group_by>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

HAVING_REGEX = re.compile(
    r"\bHAVING\b\s+(?P<having>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

ORDER_BY_REGEX = re.compile(
    r"\bORDER\s*BY\b\s+(?P<order_by>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

CLAUSE_CONFIG = {
    "SELECT": {
        "regex": SELECT_REGEX,
        "group": "select",
        "split": r"\s*,\s*",
    },
    "FROM": {
        "regex": FROM_REGEX,
        "group": None,
        "split": r"\s*,\s*",
    },
    "WHERE": {
        "regex": WHERE_REGEX,
        "group": 1,
        "split": r"\b(?:AND|OR)\b",
    },
    "GROUP BY": {
        "regex": GROUP_BY_REGEX,
        "group": 1,
        "split": r"\s*,\s*",
    },
    "HAVING": {
        "regex": HAVING_REGEX,
        "group": 1,
        "split": r"\b(?:AND|OR)\b",
    },
    "ORDER BY": {
        "regex": ORDER_BY_REGEX,
        "group": 1,
        "split": r"\s*,\s*",
    },
}


class Bucket:
    def __init__(self) -> None:
        self.entries = []

    @abstractmethod
    def matches(query) -> bool:
        raise NotImplementedError


class SimpleDetector(Detector):
    def __init__(self):
        super().__init__()
        # TODO: find / write (lru) data structure to find queries efficiently
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(
            list[LogRecord]
        )
        self.buckets = set()

    # subclasses must define these
    BUCKET_CLASS = None
    PATTERN_TYPE = None
    MINIMUM_PATTERN_LEN = None

    # SPACE_TO_DECAY = 4
    TIME_TO_DECAY = 1000000

    def handle_query(self, log_record: LogRecord) -> list[PatternEvent]:
        events = []
        matched_bucket = None

        for b in list(self.buckets):
            if b.entries[-1].timestamp < log_record.timestamp - self.TIME_TO_DECAY:
                if len(b.entries) >= self.MINIMUM_PATTERN_LEN:
                    events.append(
                        PatternEndEvent(
                            type=self.PATTERN_TYPE,
                            records=b.entries,
                        )
                    )
                self.buckets.remove(b)
                continue

            if matched_bucket is None and b.matches(log_record):
                matched_bucket = b

        if (
            matched_bucket is not None
           # and log_record.idx - matched_bucket.entries[-1].idx < self.SPACE_TO_DECAY
        ):
            # in the MSP Pattern, we need to update the base for handling date ranges, and in the ltj pattern, we also want to look at the last added bucket and not always the +1 query
            if self.PATTERN_TYPE == PatternType.NotMergingSelectionPredicates:
                matched_bucket.entries.insert(0, log_record)
            else:
                matched_bucket.entries.append(log_record)
        else:
            self.buckets.add(self.BUCKET_CLASS(log_record))

        return events

    def clean_up(self) -> list[PatternEvent]:
        events = []
        for b in list(self.buckets):
            if len(b.entries) >= self.MINIMUM_PATTERN_LEN:
                events.append(
                    PatternEndEvent(
                        type=self.PATTERN_TYPE,
                        records=b.entries,
                    )
                )
        return events


#### TOOLS ####


def normalize(token: str) -> str:
    return re.sub(r"\s+", " ", token.strip().lower())


def extract_clause_set(query: str, clause: str) -> set[str]:
    """General function to match a query to a regex to extract certain clauses as a set."""
    config = CLAUSE_CONFIG[clause]
    match = config["regex"].search(query)

    if not match:
        return set()

    if config.get("group") is None:
        content = match.group(0)
    else:
        content = match.group(config["group"])
    parts = re.split(config["split"], content.strip(), flags=re.IGNORECASE)
    return {part.strip() for part in parts if part.strip()}
