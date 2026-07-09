"""
Pattern Storage
Ingests PatternEndEvents, fingerprints SQL, and tracks per-pattern statistics.

"""

import re
from dataclasses import dataclass
from typing import Any
import logging

from core.models import LogRecord
from core.models import PatternEvent
from core.models import PatternType

logger = logging.getLogger("pattern_storage")

_LITERAL_RE = re.compile(
    r"'[^']*'"
    r"|\b0x[0-9a-fA-F]+\b"
    r"|\b\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)

_mask_cache: dict[int, str] = {}  # keyed by id(record) -- oder besser record.idx, falls vorhanden

def mask_sql(sql: str) -> str:
    """Replace all literal values in a SQL string with '?' placeholders."""
    return _LITERAL_RE.sub("?", sql)

def mask_sql_cached(record: "LogRecord") -> str:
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
    representative: list[str]           # masked SQL fingerprints of the first event
    pattern_occurences: int = 0
    total_number_of_queries: int = 0

    @property
    def average_pattern_length(self) -> float:
        """Average number of queries per pattern occurrence."""
        return self.total_number_of_queries / self.pattern_occurences if self.pattern_occurences else 0.0

    def record(self, event: PatternEvent) -> None:
        """Accumulate stats from a matching PatternEndEvent."""
        self.pattern_occurences += 1
        self.total_number_of_queries += len(event.records)

    def matches(self, event: PatternEvent, match_n: int) -> bool:
        """
        Return True if the first `match_n` masked queries of `event`
        match this entry's representative fingerprints.
        """
        return fingerprints_of(event.records, match_n) == self.representative[:match_n]

    def summary(self) -> dict:
        return {
            "pattern_type": str(self.pattern_type),
            "pattern_occurences": self.pattern_occurences,
            "average_pattern_length_queries": round(self.average_pattern_length, 2),
            "representative_fingerprints": self.representative,
        }

    def __repr__(self) -> str:
        return (
            f"PatternEntry(type={self.pattern_type}, "
            f"pattern_occurences={self.pattern_occurences}, "
            f"representative={self.representative})"
        )

class PatternStorage:
    """
    Each distinct SQL fingerprint signature produces a separate StorageEntry.

    Usage:
        db = PatternLearningDB(match_n=3)
        db.record(end_event)

        entries = db.get(PatternType.LoopToJoin)   # all entries for this type
        print(db.summary())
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

    def top(self, n: int = 10) -> list[StorageEntry]:
        """Return the n most frequently occurring entries across all types."""
        return self.all_entries(sort_by="pattern_occurences")[:n]

    def summary(self) -> dict:
        """Database-level summary."""
        all_e = self.all_entries()
        return {
            "total_pattern_types": len(self._store),
            "total_entries": len(all_e),
            "total_events_recorded": sum(e.pattern_occurences for e in all_e),
            "entries": [e.summary() for e in all_e],
        }

    def print_summary(self) -> None:
        sep = "─" * 72
        thick = "═" * 72

        all_entries = self.all_entries()
        total_events = sum(e.pattern_occurences for e in all_entries)

        logger.info(thick)
        logger.info(
            f"  PATTERN LEARNING DB  │  types={len(self._store)}  entries={len(self)}  events={total_events}  match_n={self.match_n}"
        )
        logger.info(thick)

        for pattern_type, entries in self._store.items():
            logger.info("")
            logger.info(f"  ── {pattern_type}  ({len(entries)} distinct entr{'y' if len(entries) == 1 else 'ies'})")
            logger.info(sep)
            logger.info(f"  {'#':<4}  {'OCC':>5}  {'AVG LEN':>7}  REPRESENTATIVE FINGERPRINTS")
            logger.info(sep)

            for idx, entry in enumerate(sorted(entries, key=lambda e: e.pattern_occurences, reverse=True)):
                # First line: index, stats, and first fingerprint
                first_fp = entry.representative[0] if entry.representative else "(none)"
                logger.info(f"  {idx:<4}  {entry.pattern_occurences:>5}  {entry.average_pattern_length:>7.1f}  {first_fp}")
                # Remaining fingerprints indented
                for fp in entry.representative[1:]:
                    logger.info(f"  {'':4}  {'':5}  {'':7}  {fp}")

        logger.info("")
        logger.info(sep)
        logger.info(
            f"  {'TOTAL':<20}  entries={len(self):>4}  events={total_events:>6}  avg_occ={total_events / len(self):.1f}"
            if len(self)
            else "  entries=   0"
        )
        logger.info(thick)

    def __len__(self) -> int:
        """Total number of PatternEntries across all types."""
        return sum(len(group) for group in self._store.values())

    def __contains__(self, pattern_type: Any) -> bool:
        return pattern_type in self._store

    def __repr__(self) -> str:
        return (
            f"PatternLearningDB("
            f"types={len(self._store)}, "
            f"entries={len(self)}, "
            f"match_n={self.match_n})"
        )