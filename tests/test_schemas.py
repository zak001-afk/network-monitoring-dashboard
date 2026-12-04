import pytest
from pydantic import ValidationError

from nmd.schemas import ThresholdsIn


def test_thresholds_accept_values_and_null():
    assert ThresholdsIn(latency_warn_ms=250, loss_warn_pct=10).latency_warn_ms == 250
    empty = ThresholdsIn()
    assert empty.latency_warn_ms is None and empty.loss_warn_pct is None


@pytest.mark.parametrize("bad", [{"latency_warn_ms": 0}, {"latency_warn_ms": -5},
                                 {"latency_warn_ms": 999999}, {"loss_warn_pct": -1},
                                 {"loss_warn_pct": 101}, {"latency_warn_ms": "fast"}])
def test_thresholds_reject_bad_values(bad):
    with pytest.raises(ValidationError):
        ThresholdsIn(**bad)
