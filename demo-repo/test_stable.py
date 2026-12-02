"""Stable tests: these ALWAYS pass on the main branch.

They only fail when the code is really broken (see scenarios/broken-assert),
which is how we show FailFix a REAL failure.
"""

import pytest

from calculator import add, divide, multiply, subtract


def test_add():
    assert add(2, 3) == 5


def test_subtract():
    assert subtract(10, 4) == 6


def test_multiply():
    assert multiply(3, 4) == 12


def test_divide():
    assert divide(10, 4) == 2.5


def test_divide_by_zero():
    with pytest.raises(ValueError):
        divide(1, 0)
