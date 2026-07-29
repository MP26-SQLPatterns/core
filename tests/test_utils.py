import math

import pytest

from core.utils import geometric_mean
from core.utils import mask_sql


def test_mask_sql_replaces_string_and_numeric_literals():
    sql = "SELECT * FROM orders WHERE o_custkey = 42 AND o_comment = 'urgent' AND price = 3.5"
    assert mask_sql(sql) == "SELECT * FROM orders WHERE o_custkey = ? AND o_comment = ? AND price = ?"


def test_mask_sql_is_stable_across_only_differing_literals():
    a = "SELECT o_orderkey FROM orders WHERE o_custkey = 1"
    b = "SELECT o_orderkey FROM orders WHERE o_custkey = 999"
    assert mask_sql(a) == mask_sql(b)


def test_geometric_mean_of_ratios():
    assert geometric_mean([2, 8]) == pytest.approx(4.0)
    assert geometric_mean([1, 1, 1]) == pytest.approx(1.0)
    assert geometric_mean([5]) == pytest.approx(5.0)


def test_geometric_mean_matches_log_space_average():
    values = [0.5, 2.0, 4.0]
    expected = math.exp(sum(math.log(v) for v in values) / len(values))
    assert geometric_mean(values) == pytest.approx(expected)
