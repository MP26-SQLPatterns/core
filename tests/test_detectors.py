import itertools

import pytest

import core.detect.bucket_based_detector as bucket_detector
from core.detect.loop_to_join import LoopToJoinBucket
from core.detect.loop_to_join import LoopToJoinDetector
from core.detect.not_merging_projection_predicates import NotMergingProjectionPredicatesDetector
from core.detect.not_merging_selection_predicates import NotMergingSelectionPredicatesDetector
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternType

_idx = itertools.count()


@pytest.fixture(autouse=True)
def _clear_clause_cache():
    # clause extraction is memoised on record.idx; keep tests isolated.
    bucket_detector._clause_cache.clear()
    yield
    bucket_detector._clause_cache.clear()


def record(sql: str, ts: int, user_id: int = 0) -> LogRecord:
    return LogRecord(idx=next(_idx), user_id=user_id, sql=sql, timestamp=ts)


def run(detector, records) -> list[PatternEndEvent]:
    events = []
    for r in records:
        events.extend(detector.handle_query(r))
    events.extend(detector.clean_up())
    return [e for e in events if isinstance(e, PatternEndEvent)]


def loop_query(custkey: int) -> str:
    return (
        "SELECT sum(l_extendedprice) FROM orders, lineitem "
        f"WHERE o_custkey = {custkey} "
        "AND l_orderkey = o_orderkey "
        "AND l_returnflag = 'R'"
    )


# ── Not Merging Selection Predicates ────────────────────────────────────────


def test_msp_detects_two_adjacent_date_ranges():
    records = [
        record(
            "SELECT o_orderkey FROM orders WHERE o_orderdate >= DATE '1994-01-01' AND o_orderdate < DATE '1994-02-01'",
            1000,
        ),
        record(
            "SELECT o_orderkey FROM orders WHERE o_orderdate >= DATE '1994-02-01' AND o_orderdate < DATE '1994-03-01'",
            1100,
        ),
    ]
    events = run(NotMergingSelectionPredicatesDetector(), records)

    assert len(events) == 1
    assert events[0].type == PatternType.NotMergingSelectionPredicates
    assert len(events[0].records) == 2


def test_msp_ignores_non_adjacent_date_ranges():
    records = [
        record(
            "SELECT o_orderkey FROM orders WHERE o_orderdate >= DATE '1994-01-01' AND o_orderdate < DATE '1994-02-01'",
            1000,
        ),
        record(
            "SELECT o_orderkey FROM orders WHERE o_orderdate >= DATE '1998-01-01' AND o_orderdate < DATE '1998-02-01'",
            1100,
        ),
    ]
    assert run(NotMergingSelectionPredicatesDetector(), records) == []


# ── Not Merging Projection Predicates ───────────────────────────────────────


def test_mpp_detects_three_queries_with_different_projections():
    where = "WHERE o_custkey = 5"
    records = [
        record(f"SELECT o_orderkey FROM orders {where}", 1000),
        record(f"SELECT o_totalprice FROM orders {where}", 1050),
        record(f"SELECT o_orderstatus FROM orders {where}", 1100),
    ]
    events = run(NotMergingProjectionPredicatesDetector(), records)

    assert len(events) == 1
    assert events[0].type == PatternType.NotMergingProjectionPredicates
    assert len(events[0].records) == 3


def test_mpp_below_minimum_length_emits_nothing():
    where = "WHERE o_custkey = 5"
    records = [
        record(f"SELECT o_orderkey FROM orders {where}", 1000),
        record(f"SELECT o_totalprice FROM orders {where}", 1050),
    ]
    assert run(NotMergingProjectionPredicatesDetector(), records) == []


# ── Loop to Join ────────────────────────────────────────────────────────────


def test_ltj_detects_lookup_followed_by_loop():
    plus_one = record("SELECT c_custkey FROM customer", 1000)
    loops = [record(loop_query(k), 1010 + i * 10) for i, k in enumerate((11, 22, 33, 44, 55, 66, 77))]

    events = run(LoopToJoinDetector(), [plus_one, *loops])

    assert len(events) == 1
    assert events[0].type == PatternType.LoopToJoin
    # the retroactively found +1 lookup is prepended to the 7 loop queries
    assert len(events[0].records) == 8


def test_ltj_schema_match_follows_foreign_key_relationship():
    bucket = LoopToJoinBucket()
    assert bucket.schema_match("SELECT c_custkey FROM customer", loop_query(42)) is True
    # l_partkey has no relationship to c_custkey, so this must not match
    assert (
        bucket.schema_match("SELECT c_custkey FROM customer", "SELECT l_partkey FROM lineitem WHERE l_orderkey = 1")
        is False
    )
