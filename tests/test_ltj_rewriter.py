from core.correct.rewriter import LTJRewriter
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

    rewritten = LTJRewriter().rewrite(event)

    assert "JOIN customer ON orders.o_custkey = customer.c_custkey" in rewritten
    assert "o_custkey = 57328" not in rewritten
    assert "l_orderkey = o_orderkey" in rewritten
    assert "l_returnflag = 'R'" in rewritten
    assert "c_custkey = o_custkey" in rewritten
