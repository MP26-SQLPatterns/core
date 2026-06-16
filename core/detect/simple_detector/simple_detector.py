import re
from abc import abstractmethod
from collections import OrderedDict
from collections import defaultdict
from uuid import uuid4

import sqlglot

from core.detect.detector import Detector
from core.models import (
    LogRecord,
    PatternDetector,
    PatternEvent,
    PatternStartEvent,
    PatternType,
    PatternEndEvent,
)

#### REGEX ####

CLAUSE_BOUNDARY = (
    r"\bWHERE\b|\bGROUP\s*BY\b|\bHAVING\b|\bORDER\s*BY\b|\bLIMIT\b|\bOFFSET\b|\bUNION\b|\bEXCEPT\b|\bINTERSECT\b"
)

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
    def __init__(self, id=None) -> None:
        self.entries = []
        self.last_updated = None
        self.id = id if id else str(uuid4())

    @abstractmethod
    def matches(self, query, parsed=None) -> bool:
        raise NotImplementedError

    def add(self, record):
        self.entries.append(record)
        self.last_updated = record.timestamp


class SimpleDetector(Detector):
    def __init__(self, enable_incomplete_knowledge=False):
        super().__init__()
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(list[LogRecord])
        self.buckets = OrderedDict()
        self.enable_incomplete_knowledge = enable_incomplete_knowledge

    # subclasses must define these
    BUCKET_CLASS = None
    PATTERN_DETECTOR: PatternDetector | None = None
    PATTERN_TYPE: PatternType | None = None
    MINIMUM_PATTERN_LEN = None
    SEND_START_EVENT_THRESHOLD = None
    GLOTPARSE = False

    # SPACE_TO_DECAY = 4
    TIME_TO_DECAY = 100000

    started_buckets = set()

    def handle_query(self, log_record: LogRecord) -> list[PatternEvent]:
        events = []
        matched_bucket = None
        matched_key = None

        parsed = None
        if self.GLOTPARSE:
            parsed = sqlglot.parse_one(log_record.sql)

        # bucket decay
        for key in reversed(list(self.buckets)):
            b = self.buckets[key]
            # send events
            if b.last_updated < log_record.timestamp - self.TIME_TO_DECAY:
                if len(b.entries) >= self.MINIMUM_PATTERN_LEN:
                    events.append(
                        PatternEndEvent(
                            id=b.id,
                            detector=self.PATTERN_DETECTOR,
                            type=self.PATTERN_TYPE,
                            records=b.entries,
                        )
                    )
                self.started_buckets.discard(b.id)
                self.buckets.pop(key)
            else:
                break  # stop early

            if matched_bucket is None and b.matches(log_record, parsed):
                matched_bucket = b

        # match: read from front to back. the more recently changed buckets are in the front
        for key, b in self.buckets.items():
            if b.matches(log_record, parsed):
                matched_key = key
                break

        # update buckets
        if matched_key is not None:
            bucket = self.buckets[matched_key]
            bucket.add(log_record)
            # move bucket to front
            self.buckets.move_to_end(matched_key, last=False)  # last=False moves matched key to the front

            if self.enable_incomplete_knowledge:
                if len(bucket.entries) >= self.SEND_START_EVENT_THRESHOLD and bucket.id not in self.started_buckets:
                    self.started_buckets.add(bucket.id)
                    events.append(
                        PatternStartEvent(
                            id=bucket.id,
                            detector=self.PATTERN_DETECTOR,
                            type=self.PATTERN_TYPE,
                            records=bucket.entries.copy(),
                        )
                    )

        # no matching bucket was found; create a new one
        else:
            bucket = self.BUCKET_CLASS()
            if bucket.matches(log_record, parsed):
                bucket.add(log_record)
                key = id(bucket)
                self.buckets[key] = bucket
                self.buckets.move_to_end(key, last=False)  # last=False moves matched key to the front

        return events

    def clean_up(self) -> list[PatternEvent]:
        events = []
        for b in self.buckets.values():
            if len(b.entries) >= self.MINIMUM_PATTERN_LEN:
                events.append(
                    PatternEndEvent(
                        id=b.id,
                        detector=self.PATTERN_DETECTOR,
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
