from __future__ import annotations

from pathlib import Path

import polars as pl

from app.strategy.builtin import quality_upstream_pullback_v2_balanced_paper as paper
from app.strategy.engine import StrategyEngine


def _engine() -> StrategyEngine:
    builtin = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    return StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin])


def test_paper_strategy_is_fixed_and_simulation_only():
    strategy = _engine().get("quality_upstream_pullback_v2_balanced_paper")
    assert strategy.meta["params"] == []
    assert strategy.meta["simulation_only"] is True
    assert strategy.meta["promotion_allowed"] is False
    assert strategy.stop_loss == -0.05
    assert strategy.max_hold_days == 30


def test_paper_strategy_always_uses_ten_percent_pullback(monkeypatch):
    captured: dict = {}

    def fake_filter(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
        captured.update(params)
        return frame

    monkeypatch.setattr(paper.balanced, "filter_history", fake_filter)
    frame = pl.DataFrame({"symbol": ["600000.SH"]})
    assert paper.filter_history(frame, {"pullback_min": 0.06}).equals(frame)
    assert captured == {"pullback_min": 0.10}
