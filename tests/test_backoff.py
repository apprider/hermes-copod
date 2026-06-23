"""Property-based tests for the CoPod plugin reconnection backoff.

Uses Hypothesis to verify Property 12 from the OAR design:
  For any attempt N in [0, 20]:
    compute_backoff(N) == min(1.0 * 2**N, 60.0)
    compute_backoff(N) <= 60.0
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from __init__ import compute_backoff

try:
    from hypothesis import given, settings
    import hypothesis.strategies as st
    HAS_HYPOTHESIS = True
except ImportError:
    HAS_HYPOTHESIS = False


def test_backoff_zero():
    assert compute_backoff(0) == 1.0


def test_backoff_first_few():
    assert compute_backoff(1) == 2.0
    assert compute_backoff(2) == 4.0
    assert compute_backoff(3) == 8.0
    assert compute_backoff(4) == 16.0
    assert compute_backoff(5) == 32.0


def test_backoff_caps_at_60():
    assert compute_backoff(6) == 60.0
    assert compute_backoff(7) == 60.0
    assert compute_backoff(10) == 60.0
    assert compute_backoff(20) == 60.0


def test_backoff_never_exceeds_max():
    for attempt in range(21):
        assert compute_backoff(attempt) <= 60.0


if HAS_HYPOTHESIS:
    @given(st.integers(min_value=0, max_value=20))
    @settings(max_examples=100)
    def test_backoff_property(attempt: int) -> None:
        """Property 12: For any attempt in [0, 20], backoff == min(1 * 2^attempt, 60)."""
        result = compute_backoff(attempt)
        expected = min(1.0 * (2 ** attempt), 60.0)
        assert result == expected, f"compute_backoff({attempt}) = {result}, expected {expected}"
        assert result <= 60.0
