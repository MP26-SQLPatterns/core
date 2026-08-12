import argparse

import pytest

from core.cli import _non_negative_int


def test_non_negative_int_accepts_zero_and_positive():
    assert _non_negative_int("0") == 0
    assert _non_negative_int("3") == 3


def test_non_negative_int_rejects_negative():
    with pytest.raises(argparse.ArgumentTypeError):
        _non_negative_int("-1")
