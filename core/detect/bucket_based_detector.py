from abc import ABC
from abc import abstractmethod
from collections import OrderedDict
from collections import defaultdict
from uuid import uuid4

from core.detect.detector import Detector
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternStartEvent
from core.utils import CLAUSE_CONFIG
from core.utils import extract_clause_set


class Bucket(ABC):
    def __init__(self, id=None) -> None:
        self.entries: list[LogRecord] = []
        self.last_updated = None
        self.id = id if id else str(uuid4())
        self.hash: int | None = None
        self.cached_clauses: dict[str, frozenset[str]] = {}
        self.user_id: int | None = None

    @abstractmethod
    def matches(self, query) -> bool:
        raise NotImplementedError

    def add(self, record):
        self.entries.append(record)
        self.last_updated = record.timestamp
        self.cached_clauses = {}

    @staticmethod
    def compute_hash(cls, log_record: LogRecord) -> int | None:
        return None

    def is_complete(self) -> bool:
        """Sanity check run right before a bucket is finalised (i.e. right
        after on_threshold_reached has had a chance to run any retroactive
        search). Return False to discard the bucket's pattern entirely
        instead of emitting an event for it.
        """
        return True


class BucketBasedDetector(Detector):
    def __init__(self, enable_incomplete_knowledge=True):
        super().__init__()
        self.pattern_candidates: dict[str, list[LogRecord]] = defaultdict(list[LogRecord])
        self.buckets = OrderedDict()
        self._hash_index: dict[int, set] = defaultdict(set)
        self._user_index: dict[int, set] = defaultdict(set)
        self.enable_incomplete_knowledge = enable_incomplete_knowledge
        self.started_buckets: set = set()

    # subclasses must define these
    BUCKET_CLASS = None
    PATTERN_TYPE = None
    MINIMUM_PATTERN_LEN = None
    SEND_START_EVENT_THRESHOLD = None

    USE_BUCKET_INDICES = True
    MAX_NUM_BUCKETS = 20
    SINGLE_TIME = 500
    PARTNERED_TIME = 1000
    TIME_TO_DECAY = 100000

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _hash_index_bucket(self, key, bucket: Bucket) -> None:
        if bucket.hash is not None:
            self._hash_index[bucket.hash].add(key)

    def _remove_bucket_from_index(self, key, bucket: Bucket) -> None:
        if bucket.hash is not None:
            keys_for_hash = self._hash_index.get(bucket.hash)
            if keys_for_hash is not None:
                keys_for_hash.discard(key)
                if not keys_for_hash:
                    del self._hash_index[bucket.hash]
        keys_for_user = self._user_index.get(bucket.user_id)
        if keys_for_user is not None:
            keys_for_user.discard(key)
            if not keys_for_user:
                del self._user_index[bucket.user_id]

    def _candidate_buckets(self, query_hash: int | None, user_id: int):
        candidate_keys = self._user_index.get(user_id, set())
        if query_hash is not None:
            hashed_keys = self._hash_index.get(query_hash, set())
            for key in self.buckets:
                if key in hashed_keys and self.buckets[key].user_id == user_id:
                    yield key, self.buckets[key]
            for key in self.buckets:
                if key in candidate_keys and self.buckets[key].hash is None:
                    yield key, self.buckets[key]
        else:
            for key in self.buckets:
                if key in candidate_keys:
                    yield key, self.buckets[key]

    def _finalize_bucket(self, key: int, bucket: Bucket, events: list) -> None:
        """Emit a PatternEndEvent for a bucket if it meets the minimum length
        AND passes its completeness check, then clean up indices and cache.
        """
        if len(bucket.entries) >= self.MINIMUM_PATTERN_LEN:
            if not bucket.is_complete():
                self.on_threshold_reached(bucket)
            if bucket.is_complete():
                events.append(PatternEndEvent(id=bucket.id, type=self.PATTERN_TYPE, records=bucket.entries))
        self.started_buckets.discard(bucket.id)
        self._remove_bucket_from_index(key, bucket)
        for record in bucket.entries:
            evict_clause_cache(record)

    def on_threshold_reached(self, bucket: Bucket) -> None:
        """Called once per bucket, right before it is finalised (decay, cap
        eviction, or clean_up) and also when enable_incomplete_knowledge
        fires mid-stream. Subclasses can override to e.g. retroactively find
        a +1 query for LoopToJoin and set up state for is_complete()."""
        pass

    # ------------------------------------------------------------------
    # Main event-handling loop
    # ------------------------------------------------------------------

    def handle_query(self, log_record: LogRecord) -> list[PatternEvent]:
        events: list[PatternEvent] = []
        self._evict_buckets(log_record, events)

        query_hash = self.BUCKET_CLASS.compute_hash(log_record)
        matched_key = self._find_matching_bucket(log_record, query_hash)

        if matched_key is not None:
            self._update_existing(matched_key, log_record, events)
        else:
            self._create_bucket(log_record)

        return events

    def _evict_buckets(self, log_record: LogRecord, events: list) -> None:
        """Finalise buckets that have decayed (oldest-first) or that push the
        detector over its bucket cap."""
        # ------ bucket time decay (iterate oldest-first from the back) ------
        for key in reversed(list(self.buckets)):
            b = self.buckets[key]

            single_expired = len(b.entries) == 1 and b.last_updated < log_record.timestamp - self.SINGLE_TIME
            partnered_expired = len(b.entries) > 1 and b.last_updated < log_record.timestamp - self.PARTNERED_TIME
            if single_expired or partnered_expired:
                self._finalize_bucket(key, b, events)
                self.buckets.pop(key)
            else:
                break

        # ------ cap: evict oldest buckets if over the limit ------
        while len(self.buckets) > self.MAX_NUM_BUCKETS:
            key, b = self.buckets.popitem(last=True)
            self._finalize_bucket(key, b, events)

    def _find_matching_bucket(self, log_record: LogRecord, query_hash: int | None):
        candidates = (
            self._candidate_buckets(query_hash, log_record.user_id) if self.USE_BUCKET_INDICES else self.buckets.items()
        )
        for key, b in candidates:
            if b.matches(log_record):
                return key
        return None

    def _update_existing(self, matched_key, log_record: LogRecord, events: list) -> None:
        bucket = self.buckets[matched_key]
        bucket.add(log_record)
        self.buckets.move_to_end(matched_key, last=False)
        if self.USE_BUCKET_INDICES and bucket.hash is None:
            new_hash = bucket.compute_hash(log_record)
            if new_hash is not None:
                bucket.hash = new_hash
                self._hash_index_bucket(matched_key, bucket)
        if self.enable_incomplete_knowledge:
            if len(bucket.entries) >= self.SEND_START_EVENT_THRESHOLD and bucket.id not in self.started_buckets:
                self.started_buckets.add(bucket.id)
                self.on_threshold_reached(bucket)
                if bucket.is_complete():
                    events.append(
                        PatternStartEvent(
                            id=bucket.id,
                            type=self.PATTERN_TYPE,
                            records=bucket.entries.copy(),
                        )
                    )

    def _create_bucket(self, log_record: LogRecord) -> None:
        bucket = self.BUCKET_CLASS()
        if bucket.matches(log_record):
            bucket.add(log_record)
            bucket.user_id = log_record.user_id
            key = id(bucket)
            self.buckets[key] = bucket
            self.buckets.move_to_end(key, last=False)
            self._user_index[bucket.user_id].add(key)
            if self.USE_BUCKET_INDICES:
                initial_hash = bucket.compute_hash(log_record)
                if initial_hash is not None:
                    bucket.hash = initial_hash
                    self._hash_index_bucket(key, bucket)
        else:
            evict_clause_cache(log_record)

    def clean_up(self) -> list[PatternEvent]:
        events = []
        for key, b in list(self.buckets.items()):
            self._finalize_bucket(key, b, events)
        return events


#### TOOLS ####

# ---------------------------------------------------------------------------
# Per-record clause cache
# ---------------------------------------------------------------------------
_clause_cache: dict[tuple[int, str], frozenset[str]] = {}


def cached_extract_clause_set(record: LogRecord, clause: str) -> frozenset[str]:
    """Like extract_clause_set but memoised on the record's logical index."""
    key = (record.idx, clause)
    if key not in _clause_cache:
        sql = record.sql.replace("\n", " ")
        _clause_cache[key] = frozenset(extract_clause_set(sql, clause))
    return _clause_cache[key]


def evict_clause_cache(record: LogRecord) -> None:
    """Remove all cached clause sets for a record."""
    for clause in list(CLAUSE_CONFIG):
        _clause_cache.pop((record.idx, clause), None)
