from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from trading_risk_gateway import TradingRiskGateway


@pytest.mark.parametrize(
    "kwargs",
    [
        {"account_equity": float("nan")},
        {"account_equity": float("inf")},
        {"account_equity": 0.0},
        {"account_equity": -500.0},
        {"current_price": float("nan")},
        {"proposed_stop_loss": float("nan")},
        {"atr_value": float("nan")},
        {"atr_value": -1.0},
        {"open_positions_count": -1},
        {"proposed_action": "SELL", "proposed_stop_loss": 105.0, "open_positions_count": 3},
    ],
)
def test_trading_gateway_rejects_non_finite_and_invalid_bounds(kwargs):
    gw = TradingRiskGateway()
    base = {
        "account_equity": 10000.0,
        "current_price": 100.0,
        "proposed_action": "BUY",
        "proposed_entry": 100.0,
        "proposed_stop_loss": 95.0,
        "atr_value": 3.0,
        "open_positions_count": 0,
    }
    base.update(kwargs)
    approved, reason, meta = gw.validate_proposal(**base)
    assert approved is False and reason and meta == {}


@pytest.mark.parametrize(
    "bid, ask",
    [
        (101.0, 100.0),
        (0.0, 100.0),
        (-1.0, 100.0),
        (100.0, None),
        (None, 100.0),
        (float("nan"), 100.0),
        (100.0, float("inf")),
    ],
)
def test_trading_gateway_rejects_crossed_or_zero_spread(bid, ask):
    gw = TradingRiskGateway()
    approved, _, _ = gw.validate_proposal(
        account_equity=10000.0,
        current_price=100.0,
        proposed_action="BUY",
        proposed_entry=100.0,
        proposed_stop_loss=95.0,
        atr_value=3.0,
        open_positions_count=0,
        bid_price=bid,
        ask_price=ask,
    )
    assert approved is False


def test_trading_gateway_approves_valid_and_zero_spread_quotes_and_rejects_bad_quotes():
    gw = TradingRiskGateway()
    base = {
        "account_equity": 10000.0,
        "current_price": 100.0,
        "proposed_action": "BUY",
        "proposed_entry": 100.0,
        "proposed_stop_loss": 95.0,
        "atr_value": 3.0,
        "open_positions_count": 0,
    }

    ok_valid, _, _ = gw.validate_proposal(**base, bid_price=99.9, ask_price=100.1)
    assert ok_valid is True

    ok_zero_spread, _, _ = gw.validate_proposal(**base, bid_price=100.0, ask_price=100.0)
    assert ok_zero_spread is True

    for bid, ask in [
        (float("nan"), 100.5),
        (99.5, float("inf")),
        (0.0, 0.0),
        (0.0, 0.0001),
    ]:
        ok_bad, reason, _ = gw.validate_proposal(**base, bid_price=bid, ask_price=ask)
        assert ok_bad is False and "Bid/Ask" in reason


def test_trading_gateway_floors_shares_with_zero_atr_no_risk_overshoot():
    gw = TradingRiskGateway()
    # 10_000_000 * 0.015 = 150_000 max risk; risk_per_share = 90_000
    # 150_000 / 90_000 = 1.666666... -> round(..., 4) = 1.6667 overshoots by 3.0!
    approved, _, meta = gw.validate_proposal(
        account_equity=10_000_000.0,
        current_price=100_000.0,
        proposed_action="BUY",
        proposed_entry=100_000.0,
        proposed_stop_loss=10_000.0,
        atr_value=0.0,
        open_positions_count=0,
    )
    assert approved is True
    assert meta["shares"] == 1.6666
    assert meta["risk_per_share"] * meta["shares"] <= 10_000_000.0 * gw.max_account_risk


def _float_or_non_finite(min_value: float, max_value: float) -> st.SearchStrategy[float]:
    return st.one_of(
        st.floats(min_value=min_value, max_value=max_value, allow_nan=False, allow_infinity=False),
        st.sampled_from([float("nan"), float("inf"), float("-inf")]),
    )


@given(
    equity=_float_or_non_finite(-1e6, 1e7),
    price=_float_or_non_finite(-1e4, 1e5),
    stop=st.one_of(st.none(), _float_or_non_finite(-1e4, 1e5)),
    atr=_float_or_non_finite(-1e3, 1e4),
    action=st.sampled_from(["BUY", "SELL", "HOLD", "buy", "INVALID"]),
    open_count=st.integers(min_value=-5, max_value=10),
)
def test_trading_gateway_mathematical_invariants(equity, price, stop, atr, action, open_count):
    gw = TradingRiskGateway()
    approved, reason, meta = gw.validate_proposal(
        account_equity=equity,
        current_price=price,
        proposed_action=action,
        proposed_entry=price,
        proposed_stop_loss=stop,
        atr_value=atr,
        open_positions_count=open_count,
    )
    assert isinstance(approved, bool) and isinstance(reason, str) and isinstance(meta, dict)
    if approved:
        assert action.strip().upper() in {"BUY", "SELL"}
        assert math.isfinite(equity) and equity > 0
        assert math.isfinite(price) and price > 0
        assert stop is not None and math.isfinite(stop) and stop > 0
        assert math.isfinite(atr) and atr >= 0
        assert 0 <= open_count < gw.max_concurrent_trades
        assert math.isfinite(meta["shares"]) and meta["shares"] > 0
        assert meta["estimated_notional"] <= equity * 0.35 + 0.05
        assert meta["risk_per_share"] * meta["shares"] <= equity * gw.max_account_risk + 0.05
