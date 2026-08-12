import duckdb
import pytest

from core.correct.benchmarker import QueryBenchmarker
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternType


@pytest.fixture
def benchmarker() -> QueryBenchmarker:
    conn = duckdb.connect()
    conn.execute("CREATE TABLE t AS SELECT range AS x FROM range(10)")  # x = 0..9
    return QueryBenchmarker(conn)


def event(pattern_type: PatternType, sqls: list[str]) -> PatternEndEvent:
    return PatternEndEvent(
        id="e",
        type=pattern_type,
        records=[LogRecord(idx=i, user_id=0, sql=sql, timestamp=i) for i, sql in enumerate(sqls)],
    )


def test_result_sets_returns_rows_per_query(benchmarker):
    result_sets = benchmarker.result_sets(["SELECT x FROM t WHERE x < 5", "SELECT x FROM t"])
    assert [len(rows) for rows in result_sets] == [5, 10]


def test_benchmark_returns_timing_and_result_rows(benchmarker):
    mean, _variance, _stdev, results = benchmarker.benchmark(["SELECT x FROM t"], repetitions=3)
    assert len(results) == 10
    assert mean > 0


def test_benchmark_event_marks_accurate_range_merge(benchmarker):
    original = event(
        PatternType.NotMergingSelectionPredicates,
        ["SELECT x FROM t WHERE x >= 0 AND x < 5", "SELECT x FROM t WHERE x >= 5 AND x < 10"],
    )
    entry = QueryBenchmarker.benchmark_event(original, "SELECT x FROM t WHERE x >= 0 AND x < 10", benchmarker)

    assert entry["original"]["n_results"] == 10  # 5 + 5 summed over the two queries
    assert entry["rewritten"]["n_results"] == 10
    assert entry["accurate"] is True


def test_benchmark_event_survives_a_broken_original_query(benchmarker):
    entry = QueryBenchmarker.benchmark_event(
        event(PatternType.LoopToJoin, ["SELECT nope FROM missing_table"]),
        None,
        benchmarker,
    )
    assert entry["original"] is None
    assert entry["accurate"] is None
