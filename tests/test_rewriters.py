import sqlglot

from core.correct.result_count_checker import ResultCountChecker
from core.correct.rewriter import LTJRewriter
from core.correct.rewriter import MPPRewriter
from core.correct.rewriter import MSPRewriter
from core.correct.rewriter import Rewriters
from core.models import LogRecord
from core.models import PatternEndEvent
from core.models import PatternType

RAW_RECORDS = [
    {
        "position": 0,
        "sql": (
            "SELECT c_custkey, c_name FROM customer, orders "
            "WHERE c_custkey = o_custkey "
            "AND o_orderdate >= DATE '1994-07-01' "
            "AND o_orderdate <  DATE '1994-07-01' + INTERVAL '3' MONTH"
        ),
        "ts": 87898,
        "user_id": 0,
    },
]


LOOP_QUERIES = [
    (1, 57328, 87912),
    (2, 100384, 88041),
    (3, 32802, 88207),
    (4, 147352, 88391),
    (5, 15830, 88579),
    (6, 108995, 88606),
    (7, 2209, 88644),
    (8, 147408, 88647),
    (9, 101161, 88655),
    (10, 81411, 88684),
    (11, 4103, 88826),
    (12, 58458, 88847),
]


def pattern_event(pattern_type: PatternType, sqls: list[str]) -> PatternEndEvent:
    return PatternEndEvent(
        id="test-event",
        type=pattern_type,
        records=[LogRecord(idx=idx, user_id=0, sql=sql, timestamp=idx) for idx, sql in enumerate(sqls)],
    )


def loop_query(customer_key: int) -> str:
    return f"""SELECT
    sum(l_extendedprice * (1 - l_discount)) AS revenue
FROM orders, lineitem
WHERE o_custkey    = {customer_key}
  AND l_orderkey   = o_orderkey
  AND o_orderdate >= DATE '1994-07-01'
  AND o_orderdate <  DATE '1994-07-01' + INTERVAL '3' MONTH
  AND l_returnflag = 'R'"""


def test_ltj_rewriter_replaces_loop_lookup_with_customer_join():
    raw_records = [
        *RAW_RECORDS,
        *[
            {
                "position": position,
                "sql": loop_query(customer_key),
                "ts": ts,
                "user_id": 0,
            }
            for position, customer_key, ts in LOOP_QUERIES
        ],
    ]
    records = [
        LogRecord(
            idx=raw["position"],
            user_id=raw["user_id"],
            sql=raw["sql"],
            timestamp=raw["ts"],
        )
        for raw in raw_records
    ]
    event = PatternEndEvent(id="9", type=PatternType.LoopToJoin, records=records)

    rewritten = LTJRewriter().rewrite_pattern(event)

    assert "FROM orders, lineitem, customer" in rewritten
    assert "orders.o_custkey = customer.c_custkey" in rewritten
    assert "o_custkey = 57328" not in rewritten
    assert "l_orderkey = o_orderkey" in rewritten
    assert "l_returnflag = 'R'" in rewritten
    assert "c_custkey = o_custkey" in rewritten


def test_ltj_rewriter_accepts_initial_lookup_without_where_clause():
    event = pattern_event(
        PatternType.LoopToJoin,
        [
            "SELECT c_custkey FROM customer",
            loop_query(57328),
            loop_query(100384),
        ],
    )

    rewritten = LTJRewriter().rewrite_pattern(event)

    assert "FROM orders, lineitem, customer" in rewritten
    assert "orders.o_custkey = customer.c_custkey" in rewritten
    assert "o_custkey = 57328" not in rewritten
    assert "l_orderkey = o_orderkey" in rewritten
    assert "l_returnflag = 'R'" in rewritten


def test_ltj_rewriter_uses_fk_table_when_loop_query_starts_with_another_table():
    event = pattern_event(
        PatternType.LoopToJoin,
        [
            "SELECT c_custkey FROM customer",
            ("SELECT sum(l_extendedprice) FROM lineitem, orders WHERE o_custkey = 57328 AND l_orderkey = o_orderkey"),
            ("SELECT sum(l_extendedprice) FROM lineitem, orders WHERE o_custkey = 100384 AND l_orderkey = o_orderkey"),
        ],
    )

    rewritten = LTJRewriter().rewrite_pattern(event)

    assert "FROM lineitem, orders, customer" in rewritten
    assert "orders.o_custkey = customer.c_custkey" in rewritten
    assert "o_custkey = 57328" not in rewritten
    assert "l_orderkey = o_orderkey" in rewritten


def test_ltj_rewriter_uses_sqlglot_table_extraction_with_group_by_columns():
    event = pattern_event(
        PatternType.LoopToJoin,
        [
            "SELECT c_custkey FROM customer WHERE c_mktsegment = 'BUILDING'",
            """SELECT
    l_orderkey,
    sum(l_extendedprice * (1 - l_discount)) AS revenue,
    o_orderdate,
    o_shippriority
FROM orders, lineitem
WHERE o_custkey   = 94115
  AND l_orderkey  = o_orderkey
  AND o_orderdate < DATE '1995-03-09'
  AND l_shipdate  > DATE '1995-03-09'
GROUP BY l_orderkey, o_orderdate, o_shippriority""",
        ],
    )

    rewritten = LTJRewriter().rewrite_pattern(event)

    assert "FROM orders, lineitem, customer" in rewritten
    assert "orders.o_custkey = customer.c_custkey" in rewritten
    assert "o_custkey = 94115" not in rewritten
    assert "c_mktsegment = 'BUILDING'" in rewritten


def test_rewriters_return_none_for_nested_select_queries():
    event = pattern_event(
        PatternType.NotMergingProjectionPredicates,
        [
            "SELECT c_custkey FROM customer WHERE c_custkey IN (SELECT o_custkey FROM orders)",
            "SELECT c_name FROM customer WHERE c_custkey IN (SELECT o_custkey FROM orders)",
        ],
    )

    assert Rewriters().rewrite([event]) == [None]


def test_result_count_accuracy_uses_pattern_specific_constraints():
    ltj_event = pattern_event(PatternType.LoopToJoin, ["SELECT c_custkey FROM customer", "SELECT * FROM orders"])
    mpp_event = pattern_event(
        PatternType.NotMergingProjectionPredicates,
        ["SELECT c_custkey FROM customer", "SELECT c_name FROM customer"],
    )
    msp_event = pattern_event(
        PatternType.NotMergingSelectionPredicates,
        ["SELECT * FROM orders WHERE o_orderstatus = 'F'", "SELECT * FROM orders WHERE o_orderstatus = 'O'"],
    )

    assert ResultCountChecker.expected_rewritten_result_count(ltj_event, [10, 3, 4]) == 7
    assert ResultCountChecker.expected_rewritten_result_count(mpp_event, [5, 5, 5]) == 5
    assert ResultCountChecker.expected_rewritten_result_count(msp_event, [2, 3, 4]) == 9

    assert ResultCountChecker.is_accurate(ltj_event, [10, 3, 4], 7)
    assert ResultCountChecker.is_accurate(mpp_event, [5, 5, 5], 5)
    assert ResultCountChecker.is_accurate(msp_event, [2, 3, 4], 9)


def test_result_count_accuracy_for_scalar_aggregate_msp():
    # aggregate queries collapse to one row; the merged aggregate also returns one row,
    # so the expected count is 1 rather than the summed per-slice counts.
    event = pattern_event(
        PatternType.NotMergingSelectionPredicates,
        [
            "SELECT sum(x) FROM t WHERE a >= 0 AND a < 10",
            "SELECT sum(x) FROM t WHERE a >= 10 AND a < 20",
        ],
    )

    assert ResultCountChecker.expected_rewritten_result_count(event, [1, 1]) == 1
    assert ResultCountChecker.is_accurate(event, [1, 1], 1)


def test_result_count_accuracy_is_unknown_for_mpp_with_mismatched_original_counts():
    event = pattern_event(
        PatternType.NotMergingProjectionPredicates,
        ["SELECT c_custkey FROM customer", "SELECT c_name FROM customer"],
    )

    assert ResultCountChecker.expected_rewritten_result_count(event, [5, 6]) is None
    assert ResultCountChecker.is_accurate(event, [5, 6], 5) is None


def test_mpp_rewriter_merges_projection_predicates():
    event = pattern_event(
        PatternType.NotMergingProjectionPredicates,
        [
            "SELECT c_custkey FROM customer WHERE c_mktsegment = 'BUILDING'",
            "SELECT c_name FROM customer WHERE c_mktsegment = 'BUILDING'",
            "SELECT c_acctbal FROM customer WHERE c_mktsegment = 'BUILDING'",
        ],
    )

    rewritten = MPPRewriter().rewrite_pattern(event)
    parsed = sqlglot.parse_one(rewritten)

    assert {projection.sql() for projection in parsed.expressions} == {
        "c_acctbal",
        "c_custkey",
        "c_name",
    }
    assert "FROM customer" in rewritten
    assert "WHERE c_mktsegment = 'BUILDING'" in rewritten


def test_msp_rewriter_merges_adjacent_ranges_and_keeps_common_predicate():
    event = pattern_event(
        PatternType.NotMergingSelectionPredicates,
        [
            (
                "SELECT * FROM orders "
                "WHERE o_orderdate >= DATE '1994-01-01' "
                "AND o_orderdate < DATE '1994-02-01' "
                "AND o_orderstatus = 'F'"
            ),
            (
                "SELECT * FROM orders "
                "WHERE o_orderdate >= DATE '1994-02-01' "
                "AND o_orderdate < DATE '1994-03-01' "
                "AND o_orderstatus = 'F'"
            ),
            (
                "SELECT * FROM orders "
                "WHERE o_orderdate >= DATE '1994-03-01' "
                "AND o_orderdate < DATE '1994-04-01' "
                "AND o_orderstatus = 'F'"
            ),
        ],
    )

    rewritten = MSPRewriter().rewrite_pattern(event)

    assert "o_orderstatus = 'F'" in rewritten
    assert "o_orderdate >= CAST('1994-01-01' AS DATE)" in rewritten
    assert "o_orderdate < CAST('1994-04-01' AS DATE)" in rewritten
    assert "CAST('1994-02-01' AS DATE)" not in rewritten
    assert "CAST('1994-03-01' AS DATE)" not in rewritten


def test_msp_rewriter_keeps_exclusive_touching_ranges_separate():
    event = pattern_event(
        PatternType.NotMergingSelectionPredicates,
        [
            (
                "SELECT * FROM orders "
                "WHERE o_orderdate > DATE '1994-01-01' "
                "AND o_orderdate < DATE '1994-02-01' "
                "AND o_orderstatus = 'F'"
            ),
            (
                "SELECT * FROM orders "
                "WHERE o_orderdate > DATE '1994-02-01' "
                "AND o_orderdate < DATE '1994-03-01' "
                "AND o_orderstatus = 'F'"
            ),
        ],
    )

    rewritten = MSPRewriter().rewrite_pattern(event)

    assert " OR " in rewritten
    assert "o_orderdate > CAST('1994-01-01' AS DATE)" in rewritten
    assert "o_orderdate < CAST('1994-02-01' AS DATE)" in rewritten
    assert "o_orderdate > CAST('1994-02-01' AS DATE)" in rewritten
    assert "o_orderdate < CAST('1994-03-01' AS DATE)" in rewritten


def test_msp_rewriter_merges_numeric_ranges_by_numeric_order():
    event = pattern_event(
        PatternType.NotMergingSelectionPredicates,
        [
            "SELECT * FROM orders WHERE o_totalprice >= 2 AND o_totalprice < 10 AND o_orderstatus = 'F'",
            "SELECT * FROM orders WHERE o_totalprice >= 10 AND o_totalprice < 20 AND o_orderstatus = 'F'",
        ],
    )

    rewritten = MSPRewriter().rewrite_pattern(event)

    assert "o_totalprice >= 2" in rewritten
    assert "o_totalprice < 20" in rewritten
    assert "o_totalprice >= 10" not in rewritten
    assert "o_totalprice < 10" not in rewritten
