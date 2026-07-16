from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from app.api.screener import _deep_safe
from app.api.strategy import _strategy_detail
from app.research.service import ResearchError, ResearchService
from app.strategy.engine import StrategyEngine


def _module(engine: StrategyEngine):
    strategy = engine.get("quality_upstream_pullback")
    return strategy, strategy.filter_history_fn, strategy.exit_history_fn


def _engine() -> StrategyEngine:
    builtin = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    return StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin])


def _entry_frame() -> pl.DataFrame:
    close = list(np.linspace(10.0, 18.0, 120))
    close += [18.2, 18.5, 19.0, 22.0, 20.0]
    close += [19.5, 19.0, 18.5, 18.0, 17.6, 17.3, 17.2, 17.25, 17.3, 17.35]
    close += [17.2, 17.4, 17.6, 17.8, 18.4]
    start = date(2025, 1, 1)
    volume = [1000.0] * (len(close) - 5) + [500.0] * 5
    return pl.DataFrame(
        {
            "symbol": ["A"] * len(close),
            "date": [start + timedelta(days=index) for index in range(len(close))],
            "close": close,
            "low": [value - 0.1 for value in close],
            "volume": volume,
        }
    )


def test_strategy_is_stock_only_simulation_and_cannot_promote():
    strategy, _, _ = _module(_engine())
    assert strategy.meta["asset_types"] == ["stock"]
    assert strategy.meta["simulation_only"] is True
    assert strategy.meta["promotion_allowed"] is False
    assert strategy.stop_loss == -0.08
    assert strategy.max_hold_days == 60


def test_simulation_strategy_promotion_is_rejected_before_record_lookup(tmp_path):
    service = ResearchService(object(), _engine(), tmp_path)
    with pytest.raises(ResearchError) as caught:
        service.promote("quality_upstream_pullback", "stock", "missing")
    assert caught.value.code == "PROMOTION_NOT_ALLOWED"


def test_simulation_metadata_is_visible_and_non_finite_validation_is_sanitized():
    strategy, _, _ = _module(_engine())
    detail = _strategy_detail(strategy)
    assert detail["simulation_only"] is True
    assert detail["promotion_allowed"] is False
    assert _deep_safe({"validation": {"ratio": float("nan")}}) == {
        "validation": {"ratio": None}
    }


def test_entry_requires_trend_pullback_support_contraction_and_confirmation():
    _, entry, _ = _module(_engine())
    result = entry(_entry_frame(), {"pullback_min": 0.08})
    assert result.height == 1
    row = result.row(0, named=True)
    assert row["date"] == _entry_frame()["date"][-1]
    assert -0.20 <= row["pullback_pct"] <= -0.08
    assert row["ma60_distance_pct"] <= 0.03
    assert row["volume_contraction_ratio"] <= 0.85


def test_entry_does_not_change_when_future_rows_are_appended():
    _, entry, _ = _module(_engine())
    frame = _entry_frame()
    before = entry(frame, {"pullback_min": 0.08})["date"].to_list()
    future_start = frame["date"][-1]
    future = pl.DataFrame(
        {
            "symbol": ["A"] * 5,
            "date": [future_start + timedelta(days=index + 1) for index in range(5)],
            "close": [1.0] * 5,
            "low": [0.5] * 5,
            "volume": [100_000.0] * 5,
        }
    )
    after = entry(pl.concat([frame, future]), {"pullback_min": 0.08})
    assert after.filter(pl.col("date") <= future_start)["date"].to_list() == before


@pytest.mark.parametrize("value", [0.07, 0.09, 0.13])
def test_entry_rejects_unfingerprinted_pullback_values(value):
    _, entry, _ = _module(_engine())
    with pytest.raises(ValueError, match="pullback_min"):
        entry(_entry_frame(), {"pullback_min": value})


def test_exit_requires_two_consecutive_closes_below_ma60():
    _, _, exit_history = _module(_engine())
    close = [10.0] * 65 + [9.0, 8.9]
    start = date(2025, 1, 1)
    frame = pl.DataFrame(
        {
            "symbol": ["A"] * len(close),
            "date": [start + timedelta(days=index) for index in range(len(close))],
            "close": close,
        }
    )
    result = exit_history(frame, {})
    assert result["date"].to_list() == [frame["date"][-1]]
