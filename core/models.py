from abc import ABC
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


@dataclass
class WorkloadEntry:
    idx: int
    ts: int
    user_id: int
    sql: str
    pattern: str | None
    lookalike_for: str | None
    burst_id: int | None
    position: int | None
    template_id: str
    equivalent_query_id: str | None
    cardinality_profile: str | None


@dataclass
class Manifest:
    config: Any  # see log_generator
    generator_version: str
    generator_git_sha: str | None
    schema_version: str
    generation_log: list[str]
    event_count: int
    pattern_counts: dict[str, int]
    lookalike_counts: dict[str, int]
    cardinality_counts: dict[str, int]
    burst_count: int


@dataclass
class Workload:
    manifest: Manifest
    entries: list[WorkloadEntry]


@dataclass
class LogRecord:
    idx: int
    user_id: int
    sql: str
    timestamp: int

    @classmethod
    def from_workload_entry(cls, workload_entry: WorkloadEntry) -> LogRecord:
        return cls(
            idx=workload_entry.idx,
            user_id=workload_entry.user_id,
            sql=workload_entry.sql,
            timestamp=workload_entry.ts,
        )


class PatternType(StrEnum):
    LoopToJoin = "LJ"
    NotMergingSelectionPredicates = "MSP"
    NotMergingProjectionPredicates = "MPP"


class PatternDetector(StrEnum):
    LoopToJoin = "LJ"
    NotMergingSelectionPredicates = "MSP"
    NotMergingSelectionPredicatesGlot = "MSP_glot"
    NotMergingProjectionPredicates = "MPP"


@dataclass
class PatternEvent(ABC):
    id: str
    detector: PatternDetector
    type: PatternType
    records: list[LogRecord]


@dataclass
class PatternStartEvent(PatternEvent):
    pass


@dataclass
class PatternEndEvent(PatternEvent):
    pass
