from abc import ABC
from dataclasses import dataclass
from dataclasses import field
from enum import StrEnum
from typing import Any


@dataclass
class WorkloadEntry:
    idx: int
    ts: int
    user_id: int
    sql: str
    template_id: str
    pattern: str | None = None
    lookalike_for: str | None = None
    burst_id: int | None = None
    position: int | None = None
    equivalent_query_id: str | None = None
    cardinality_profile: str | None = None
    row_id: int | None = None


@dataclass
class Manifest:
    config: Any  # see log_generator
    generator_version: str
    generator_git_sha: str | None
    schema_version: str
    event_count: int
    pattern_counts: dict[str, int]
    burst_count: int
    duckdb_version: str | None = None
    generation_log: list[str] = field(default_factory=list)
    lookalike_counts: dict[str, int] = field(default_factory=dict)
    cardinality_counts: dict[str, int] = field(default_factory=dict)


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


@dataclass
class PatternEvent(ABC):
    id: str
    type: PatternType
    records: list[LogRecord]


@dataclass
class PatternStartEvent(PatternEvent):
    pass


@dataclass
class PatternEndEvent(PatternEvent):
    pass
