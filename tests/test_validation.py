"""Analytic validation cases (the same suite `--selftest` runs)."""
import pytest

from core import selftest


@pytest.mark.parametrize("case", selftest.CASES, ids=lambda c: c.__name__)
def test_case(case):
    r = case()
    assert r["passed"], r
