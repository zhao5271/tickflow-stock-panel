from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from app.indicators import candlestick
from app.strategy import research_signals
from app.strategy.engine import StrategyEngine


def _dated(values: list[float], column: str = "rsi") -> pl.DataFrame:
    start = date(2025, 1, 1)
    return pl.DataFrame(
        {
            "symbol": ["A"] * len(values),
            "date": [start + timedelta(days=index) for index in range(len(values))],
            column: values,
        }
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([40, 29, 30], 1),
        ([40, 29, 29], 0),
        ([40, 31, 32], 0),
        ([40, 29, 30, 31], 1),
    ],
)
def test_rsi_reclaim_requires_upward_cross_and_accepts_threshold_equality(values, expected):
    result = research_signals.filter_rsi_reclaim_values(_dated(values), 30)
    assert result.height == expected


def _ohlc(length: int = 30) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    close = np.linspace(20, 12, length)
    open_values = close + 0.4
    high = np.maximum(open_values, close) + 0.3
    low = np.minimum(open_values, close) - 0.3
    return open_values, high, low, close


def test_talib_adapter_detects_fixed_bullish_engulfing_sample():
    open_values, high, low, close = _ohlc()
    open_values[-2], close[-2], high[-2], low[-2] = 12.5, 11.5, 12.7, 11.3
    open_values[-1], close[-1], high[-1], low[-1] = 11.2, 12.8, 13.0, 11.0
    flags = candlestick.bullish_pattern_flags(open_values, high, low, close)
    assert bool(flags["bullish_engulfing"][-1])


def test_talib_adapter_detects_fixed_hammer_sample():
    open_values, high, low, close = _ohlc()
    open_values[-1], close[-1], high[-1], low[-1] = 11.9, 12.1, 12.2, 10.0
    flags = candlestick.bullish_pattern_flags(open_values, high, low, close)
    assert bool(flags["hammer"][-1])


def test_talib_adapter_detects_fixed_morning_star_sample():
    open_values, high, low, close = _ohlc()
    open_values[-3], close[-3], high[-3], low[-3] = 13.0, 11.5, 13.2, 11.3
    open_values[-2], close[-2], high[-2], low[-2] = 11.0, 10.9, 11.1, 10.7
    open_values[-1], close[-1], high[-1], low[-1] = 11.1, 12.7, 12.9, 10.9
    flags = candlestick.bullish_pattern_flags(open_values, high, low, close)
    assert bool(flags["morning_star"][-1])


def _divergence_frame() -> pl.DataFrame:
    lows = [13, 12, 11, 12, 11, 10, 11, 12, 11, 10, 9, 10, 11, 12]
    macd = [-0.2, -0.5, -0.8, -0.7, -1.0, -2.0, -1.5, -1.0, -0.8, -0.9, -1.0, -0.6, -0.3, 0.0]
    start = date(2025, 1, 1)
    return pl.DataFrame(
        {
            "symbol": ["A"] * len(lows),
            "date": [start + timedelta(days=index) for index in range(len(lows))],
            "open": [value + 0.2 for value in lows],
            "high": [value + 0.5 for value in lows],
            "low": lows,
            "close": [value + 0.3 for value in lows],
            "macd_dif": macd,
        }
    )


def test_macd_divergence_uses_macd_on_matching_low_dates_and_no_future(monkeypatch):
    def patterns(frame: pl.DataFrame) -> pl.DataFrame:
        flags = [False] * frame.height
        flags[10] = True
        return frame.with_columns(
            pl.Series("signal_bullish_engulfing", flags),
            pl.Series("signal_hammer", [False] * frame.height),
            pl.Series("signal_morning_star", [False] * frame.height),
        )

    monkeypatch.setattr(research_signals, "add_bullish_patterns", patterns)
    frame = _divergence_frame()
    before = research_signals.filter_macd_divergence_candle(
        frame, recent_low_lookback=8, pivot_window=2
    )
    changed_future = frame.with_columns(
        pl.when(pl.col("date") > date(2025, 1, 11))
        .then(pl.lit(-100.0))
        .otherwise(pl.col("macd_dif"))
        .alias("macd_dif")
    )
    after = research_signals.filter_macd_divergence_candle(
        changed_future, recent_low_lookback=8, pivot_window=2
    )

    assert before["date"].to_list() == [date(2025, 1, 11)]
    assert after["date"].to_list() == before["date"].to_list()


def test_macd_strategy_is_reported_unavailable_when_talib_cannot_load(monkeypatch):
    original = candlestick.importlib.import_module

    def fail(name: str):
        if name == "talib":
            raise ImportError("missing")
        return original(name)

    monkeypatch.setattr(candlestick.importlib, "import_module", fail)
    builtin_dir = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    engine = StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin_dir])

    assert not engine.has("macd_divergence_candle")
    assert any(
        Path(row["file"]).name == "macd_divergence_candle.py"
        and "TA-Lib==0.7.0" in row["error"]
        for row in engine.load_errors()
    )


def test_first_batch_strategies_support_stock_and_etf():
    builtin_dir = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    engine = StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin_dir])
    for strategy_id in ("rsi_reclaim", "macd_divergence_candle"):
        assert engine.get(strategy_id).meta["asset_types"] == ["stock", "etf"]


def test_fibonacci_structure_strategy_is_experimental_only():
    builtin_dir = Path(__file__).parents[2] / "app" / "strategy" / "builtin"
    engine = StrategyEngine(lambda target: pl.DataFrame(), strategy_dirs=[builtin_dir])

    strategy = engine.get("fibonacci_structure_pullback")

    assert strategy.meta["promotion_allowed"] is False
