from __future__ import annotations

import importlib

import numpy as np
import polars as pl

TA_LIB_VERSION = "0.7.0"


class CandlestickLibraryUnavailable(ImportError):
    pass


def require_talib():
    try:
        module = importlib.import_module("talib")
    except ImportError as exc:
        raise CandlestickLibraryUnavailable(
            f"macd_divergence_candle 需要 TA-Lib=={TA_LIB_VERSION}"
        ) from exc
    version = str(getattr(module, "__version__", ""))
    if version != TA_LIB_VERSION:
        raise CandlestickLibraryUnavailable(
            f"TA-Lib 版本不匹配: 需要 {TA_LIB_VERSION}, 当前 {version or 'unknown'}"
        )
    return module


def bullish_pattern_flags(
    open_values: np.ndarray,
    high_values: np.ndarray,
    low_values: np.ndarray,
    close_values: np.ndarray,
) -> dict[str, np.ndarray]:
    talib = require_talib()
    arrays = [np.asarray(values, dtype=np.float64) for values in (open_values, high_values, low_values, close_values)]
    engulfing = talib.CDLENGULFING(*arrays) > 0
    hammer = talib.CDLHAMMER(*arrays) > 0
    morning_star = talib.CDLMORNINGSTAR(*arrays, penetration=0.3) > 0
    return {
        "bullish_engulfing": engulfing,
        "hammer": hammer,
        "morning_star": morning_star,
    }


def add_bullish_patterns(frame: pl.DataFrame) -> pl.DataFrame:
    required = {"symbol", "date", "open", "high", "low", "close"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"K 线形态缺少字段: {sorted(missing)}")
    work = frame.sort(["symbol", "date"]).with_row_index("_pattern_row")
    pieces: list[pl.DataFrame] = []
    for part in work.partition_by("symbol", maintain_order=True):
        flags = bullish_pattern_flags(
            part["open"].to_numpy(),
            part["high"].to_numpy(),
            part["low"].to_numpy(),
            part["close"].to_numpy(),
        )
        pieces.append(
            part.with_columns(
                pl.Series("signal_bullish_engulfing", flags["bullish_engulfing"]),
                pl.Series("signal_hammer", flags["hammer"]),
                pl.Series("signal_morning_star", flags["morning_star"]),
            )
        )
    if not pieces:
        return work.drop("_pattern_row")
    return pl.concat(pieces).sort("_pattern_row").drop("_pattern_row")
