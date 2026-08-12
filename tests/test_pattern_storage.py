import itertools

import pytest

import core.pattern_storage as pattern_storage_module
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternType
from core.pattern_storage import PatternStorage

_idx = itertools.count()


@pytest.fixture(autouse=True)
def _clear_mask_cache():
    # mask_sql_cached memoises on record.idx globally; keep tests isolated.
    pattern_storage_module._mask_cache.clear()
    yield
    pattern_storage_module._mask_cache.clear()


def event(pattern_type: PatternType, sqls: list[str]) -> PatternEndEvent:
    return PatternEndEvent(
        id="e",
        type=pattern_type,
        records=[LogRecord(idx=next(_idx), user_id=0, sql=sql, timestamp=0) for sql in sqls],
    )


def test_occurrences_differing_only_in_literals_collapse_into_one_entry():
    storage = PatternStorage(match_n=3)
    sqls_a = [f"SELECT o_orderkey FROM orders WHERE o_custkey = {k}" for k in (1, 2, 3)]
    sqls_b = [f"SELECT o_orderkey FROM orders WHERE o_custkey = {k}" for k in (7, 8, 9)]

    storage.record(event(PatternType.LoopToJoin, sqls_a))
    storage.record(event(PatternType.LoopToJoin, sqls_b))

    entries = storage.get(PatternType.LoopToJoin)
    assert len(entries) == 1
    assert entries[0].pattern_occurences == 2
    assert entries[0].total_number_of_queries == 6
    assert len(entries[0].events) == 2


def test_structurally_different_occurrences_create_separate_entries():
    storage = PatternStorage(match_n=3)
    storage.record(event(PatternType.LoopToJoin, [f"SELECT a FROM t WHERE k = {k}" for k in (1, 2, 3)]))
    storage.record(event(PatternType.LoopToJoin, [f"SELECT x FROM other WHERE j = {k}" for k in (1, 2, 3)]))

    assert len(storage.get(PatternType.LoopToJoin)) == 2


def test_average_pattern_length_is_queries_over_occurrences():
    storage = PatternStorage(match_n=2)
    base = ["SELECT c FROM t WHERE k = 1", "SELECT c FROM t WHERE k = 2"]
    entry = storage.record(event(PatternType.NotMergingSelectionPredicates, base))
    storage.record(event(PatternType.NotMergingSelectionPredicates, [*base, "SELECT c FROM t WHERE k = 3"]))

    # 2 + 3 queries over 2 occurrences
    assert entry.pattern_occurences == 2
    assert entry.average_pattern_length == pytest.approx(2.5)


def test_types_items_and_len_reflect_all_recorded_types():
    storage = PatternStorage(match_n=2)
    storage.record_many(
        [
            event(PatternType.LoopToJoin, ["SELECT a FROM t WHERE k = 1", "SELECT a FROM t WHERE k = 2"]),
            event(PatternType.NotMergingProjectionPredicates, ["SELECT a FROM t", "SELECT b FROM t"]),
        ]
    )

    assert set(storage.types()) == {PatternType.LoopToJoin, PatternType.NotMergingProjectionPredicates}
    assert len(storage) == 2
    assert PatternType.LoopToJoin in storage
    assert dict(storage.items()).keys() == set(storage.types())


def sized_lj_event(n: int) -> PatternEndEvent:
    # n records that all mask to the same fingerprint, so they collapse into one entry
    return event(PatternType.LoopToJoin, [f"SELECT o_orderkey FROM orders WHERE o_custkey = {i}" for i in range(n)])


def test_sample_events_returns_all_when_under_cap():
    storage = PatternStorage(match_n=3)
    for n in (3, 5, 7):
        storage.record(sized_lj_event(n))

    assert len(storage.sample_events(5)) == 3
    assert len(storage.sample_events(0)) == 3  # 0 = no cap


def test_sample_events_caps_and_spreads_by_length():
    storage = PatternStorage(match_n=3)
    for n in (3, 5, 7, 9, 11):
        storage.record(sized_lj_event(n))

    lengths = sorted(len(e.records) for e in storage.sample_events(3))
    assert lengths == [3, 7, 11]  # shortest, median, longest


def test_sample_events_single_picks_median_length():
    storage = PatternStorage(match_n=3)
    for n in (3, 5, 7, 9, 11):
        storage.record(sized_lj_event(n))

    sampled = storage.sample_events(1)
    assert len(sampled) == 1
    assert len(sampled[0].records) == 7


def test_sample_events_caps_each_entry_independently():
    storage = PatternStorage(match_n=3)
    for n in (3, 5, 7):
        storage.record(sized_lj_event(n))
    for n in (3, 5, 7):
        storage.record(
            event(PatternType.NotMergingProjectionPredicates, [f"SELECT c FROM t WHERE k = {i}" for i in range(n)])
        )

    assert len(storage.sample_events(2)) == 4  # 2 per entry across 2 entries


def test_all_entries_sorted_by_occurrences_descending():
    storage = PatternStorage(match_n=2)
    frequent = [f"SELECT a FROM t WHERE k = {k}" for k in (1, 2)]
    rare = [f"SELECT b FROM u WHERE j = {k}" for k in (1, 2)]
    storage.record(event(PatternType.LoopToJoin, frequent))
    storage.record(event(PatternType.LoopToJoin, frequent))
    storage.record(event(PatternType.LoopToJoin, rare))

    ordered = storage.all_entries(sort_by="pattern_occurences")
    assert [e.pattern_occurences for e in ordered] == [2, 1]
