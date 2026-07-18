from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from app.strategy.engine import StrategyEngine


def _engine() -> StrategyEngine:
    builtin = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    return StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin])


def _entry_frame(symbol: str = "A", *, final_volume: float = 500.0) -> pl.DataFrame:
    close = list(np.linspace(10.0, 18.0, 120))
    close += [18.2, 18.5, 19.0, 22.0, 20.0]
    close += [19.5, 19.0, 18.5, 18.0, 17.6, 17.3, 17.2, 17.25, 17.3, 17.35]
    close += [17.2, 17.4, 17.6, 17.8, 18.4]
    start = date(2025, 1, 1)
    volume = [1000.0] * (len(close) - 5) + [final_volume] * 5
    return pl.DataFrame(
        {
            "symbol": [symbol] * len(close),
            "date": [start + timedelta(days=index) for index in range(len(close))],
            "close": close,
            "low": [value - 0.1 for value in close],
            "volume": volume,
        }
    )


def _strategy(strategy_id: str):
    strategy = _engine().get(strategy_id)
    return strategy, strategy.filter_history_fn, strategy.exit_history_fn


def test_v2_strategies_are_independent_simulation_only_definitions():
    engine = _engine()
    ids = {
        "quality_upstream_pullback_v2_defensive",
        "quality_upstream_pullback_v2_balanced",
        "quality_upstream_pullback_v2_ranked",
    }
    strategies = [engine.get(strategy_id) for strategy_id in ids]
    assert engine.load_errors() == []
    assert {strategy.meta["id"] for strategy in strategies} == ids
    assert all(strategy.meta["simulation_only"] is True for strategy in strategies)
    assert all(strategy.meta["promotion_allowed"] is False for strategy in strategies)
    assert all(strategy.stop_loss == -0.06 for strategy in strategies)
    assert all(strategy.max_hold_days == 30 for strategy in strategies)


def test_defensive_entry_matches_baseline_hard_gates_and_uses_fast_exit():
    _, entry, exit_history = _strategy("quality_upstream_pullback_v2_defensive")
    frame = _entry_frame()
    result = entry(frame, {"pullback_min": 0.08})
    assert result["date"].to_list() == [frame["date"][-1]]

    close = [10.0] * 25 + [9.0, 8.9]
    exit_frame = pl.DataFrame(
        {
            "symbol": ["A"] * len(close),
            "date": [date(2025, 1, 1) + timedelta(days=index) for index in range(len(close))],
            "close": close,
        }
    )
    assert exit_history(exit_frame, {})["date"].to_list() == [exit_frame["date"][-1]]


def test_balanced_entry_rejects_excessive_realized_volatility():
    _, entry, _ = _strategy("quality_upstream_pullback_v2_balanced")
    frame = _entry_frame()
    result = entry(frame, {"pullback_min": 0.08})
    assert result.is_empty()
    assert frame["date"][-1] not in result.get_column("date").to_list()


def test_balanced_entry_accepts_same_pattern_below_volatility_cap():
    _, entry, _ = _strategy("quality_upstream_pullback_v2_balanced")
    frame = _entry_frame()
    close = frame["close"].to_list()
    close[123] = 21.0
    frame = frame.with_columns(
        pl.Series("close", close),
        pl.Series("low", [value - 0.1 for value in close]),
    )
    result = entry(frame, {"pullback_min": 0.08})
    assert result["date"].to_list() == [frame["date"][-1]]
    assert result["realized_volatility_20d"][0] <= 0.60


def test_ranked_entry_scores_better_contraction_higher_on_same_day():
    _, entry, _ = _strategy("quality_upstream_pullback_v2_ranked")
    frame = pl.concat(
        [
            _entry_frame("A", final_volume=500.0),
            _entry_frame("B", final_volume=400.0),
        ]
    )
    result = entry(frame, {"pullback_min": 0.08}).sort(
        "quality_rank_score", descending=True
    )
    assert result.height == 2
    assert result["symbol"].to_list() == ["B", "A"]
    assert result["quality_rank_score"][0] > result["quality_rank_score"][1]


def test_v2_historical_signal_does_not_change_with_future_rows():
    _, entry, _ = _strategy("quality_upstream_pullback_v2_ranked")
    frame = _entry_frame()
    cutoff = frame["date"][-1]
    before = entry(frame, {"pullback_min": 0.08}).filter(pl.col("date") <= cutoff)
    future = pl.DataFrame(
        {
            "symbol": ["A"] * 5,
            "date": [cutoff + timedelta(days=index + 1) for index in range(5)],
            "close": [1.0] * 5,
            "low": [0.5] * 5,
            "volume": [100_000.0] * 5,
        }
    )
    after = entry(pl.concat([frame, future]), {"pullback_min": 0.08}).filter(
        pl.col("date") <= cutoff
    )
    assert after.select("date", "quality_rank_score").to_dicts() == before.select(
        "date", "quality_rank_score"
    ).to_dicts()
