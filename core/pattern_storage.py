"""
Pattern Storage
Ingests PatternEndEvents, fingerprints SQL, and tracks per-pattern statistics.

"""

import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any

from core.models import LogRecord
from core.models import PatternEvent
from core.models import PatternType
from core.utils import mask_sql

logger = logging.getLogger("pattern_storage")

_mask_cache: dict[int, str] = {}  # keyed by record.idx


def mask_sql_cached(record: LogRecord) -> str:
    key = record.idx
    cached = _mask_cache.get(key)
    if cached is None:
        cached = mask_sql(record.sql)
        _mask_cache[key] = cached
    return cached


def fingerprints_of(records: list[LogRecord], n: int) -> list[str]:
    """Return masked SQL fingerprints for the first n records."""
    return [mask_sql_cached(r) for r in records[:n]]


# ── StorageEntry ───────────────────────────────────────────────────────────────


@dataclass
class StorageEntry:
    pattern_type: PatternType
    representative: list[str]  # masked SQL fingerprints of the first event
    pattern_occurences: int = 0
    total_number_of_queries: int = 0
    events: list[PatternEvent] = field(default_factory=list)  # concrete occurrences of this entry

    @property
    def average_pattern_length(self) -> float:
        """Average number of queries per pattern occurrence."""
        return self.total_number_of_queries / self.pattern_occurences if self.pattern_occurences else 0.0

    def record(self, event: PatternEvent) -> None:
        """Accumulate stats from a matching PatternEndEvent."""
        self.pattern_occurences += 1
        self.total_number_of_queries += len(event.records)
        self.events.append(event)

    def matches(self, event: PatternEvent, match_n: int) -> bool:
        """
        Return True if the first `match_n` masked queries of `event`
        match this entry's representative fingerprints.
        """
        return fingerprints_of(event.records, match_n) == self.representative[:match_n]

    def __repr__(self) -> str:
        return (
            f"PatternEntry(type={self.pattern_type}, "
            f"pattern_occurences={self.pattern_occurences}, "
            f"representative={self.representative})"
        )


class PatternStorage:
    """
    Aggregates detected patterns. Occurrences are grouped first by PatternType
    and then by fingerprint signature (the first `match_n` masked queries), so
    structurally identical occurrences that differ only in literal values
    collapse into a single StorageEntry.

    Usage:
        storage = PatternStorage(match_n=3)
        storage.record(end_event)
        entries = storage.get(PatternType.LoopToJoin)
    """

    def __init__(self, match_n: int = 3):
        """
        Args:
            match_n: Number of leading masked SQL fingerprints used to decide
                     whether an incoming event matches an existing entry.
        """
        self.match_n = match_n
        self._store: dict[PatternType, list[StorageEntry]] = {}

    def record(self, event: PatternEvent) -> StorageEntry:
        """
        Ingest a PatternEvent.

        Finds the first existing PatternEntry for this type whose representative
        matches the event's first `match_n` queries. If none matches, a new
        entry is created using this event as the representative.

        Returns the entry that was updated or created.
        """
        entries = self._store.setdefault(event.type, [])

        for entry in entries:
            if entry.matches(event, self.match_n):
                entry.record(event)
                return entry

        # No match — create a new entry; this event becomes the representative
        new_entry = StorageEntry(
            pattern_type=event.type,
            representative=fingerprints_of(event.records, self.match_n),
        )
        new_entry.record(event)
        entries.append(new_entry)
        return new_entry

    def record_many(self, events: list[PatternEvent]) -> None:
        """Ingest a batch of PatternEvents."""
        for event in events:
            self.record(event)

    def get(self, pattern_type: Any) -> list[StorageEntry]:
        """Return all PatternEntries for a given PatternType (empty list if unseen)."""
        return self._store.get(pattern_type, [])

    def types(self):
        """Return every PatternType that has at least one entry."""
        return self._store.keys()

    def items(self):
        """Return (PatternType, entries) pairs for every recorded type."""
        return self._store.items()

    def all_entries(self, sort_by: str = "pattern_occurences") -> list[StorageEntry]:
        """
        Return every PatternEntry across all types, sorted by a field.

        Args:
            sort_by: 'pattern_occurences' | 'average_pattern_length' | 'pattern_type'
        """
        entries = [e for group in self._store.values() for e in group]
        return sorted(
            entries,
            key=lambda e: getattr(e, sort_by),
            reverse=(sort_by != "pattern_type"),
        )

    def sample_events(self, per_entry: int) -> list[PatternEvent]:
        """Return a representative subset of recorded events: at most `per_entry`
        occurrences per distinct pattern entry, spread across occurrence length
        (shortest, longest, and evenly in between). `per_entry <= 0` returns
        every recorded event.
        """
        sampled: list[PatternEvent] = []
        for entry in self.all_entries():
            events = entry.events
            if per_entry <= 0 or len(events) <= per_entry:
                sampled.extend(events)
                continue

            ordered = sorted(events, key=lambda e: len(e.records))
            if per_entry == 1:
                sampled.append(ordered[len(ordered) // 2])  # median length
                continue

            step = (len(ordered) - 1) / (per_entry - 1)
            picked = sorted({round(i * step) for i in range(per_entry)})
            sampled.extend(ordered[i] for i in picked)
        return sampled

    def __len__(self) -> int:
        """Total number of PatternEntries across all types."""
        return sum(len(group) for group in self._store.values())

    def __contains__(self, pattern_type: Any) -> bool:
        return pattern_type in self._store

    def __repr__(self) -> str:
        return f"PatternStorage(types={len(self._store)}, entries={len(self)}, match_n={self.match_n})"
