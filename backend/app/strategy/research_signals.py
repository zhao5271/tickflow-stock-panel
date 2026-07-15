from __future__ import annotations

import numpy as np
import polars as pl

from app.indicators.candlestick import add_bullish_patterns


def filter_rsi_reclaim(frame: pl.DataFrame, period: int, oversold: float) -> pl.DataFrame:
    if period <= 1:
        raise ValueError("rsi_period 必须大于 1")
    work = frame.sort(["symbol", "date"]).with_columns(
        pl.col("close").diff().over("symbol").alias("_rsi_delta")
    )
    work = work.with_columns(
        pl.when(pl.col("_rsi_delta") > 0).then(pl.col("_rsi_delta")).otherwise(0.0).alias("_rsi_gain"),
        pl.when(pl.col("_rsi_delta") < 0).then(-pl.col("_rsi_delta")).otherwise(0.0).alias("_rsi_loss"),
    )
    alpha = 1.0 / period
    work = work.with_columns(
        pl.col("_rsi_gain").ewm_mean(alpha=alpha, adjust=False, min_samples=period).over("symbol").alias("_rsi_avg_gain"),
        pl.col("_rsi_loss").ewm_mean(alpha=alpha, adjust=False, min_samples=period).over("symbol").alias("_rsi_avg_loss"),
    )
    work = work.with_columns(
        pl.when(pl.col("_rsi_avg_loss") == 0)
        .then(100.0)
        .otherwise(100 - 100 / (1 + pl.col("_rsi_avg_gain") / pl.col("_rsi_avg_loss")))
        .alias("_research_rsi")
    )
    signal = (
        (pl.col("_research_rsi").shift(1).over("symbol") < oversold)
        & (pl.col("_research_rsi") >= oversold)
    )
    return work.filter(signal).drop(
        "_rsi_delta", "_rsi_gain", "_rsi_loss", "_rsi_avg_gain", "_rsi_avg_loss"
    )


def filter_rsi_reclaim_values(frame: pl.DataFrame, oversold: float) -> pl.DataFrame:
    return frame.sort(["symbol", "date"]).filter(
        (pl.col("rsi").shift(1).over("symbol") < oversold)
        & (pl.col("rsi") >= oversold)
    )


def filter_macd_divergence_candle(
    frame: pl.DataFrame,
    *,
    recent_low_lookback: int = 20,
    pivot_window: int = 3,
    pattern: str = "any",
) -> pl.DataFrame:
    if "macd_dif" not in frame.columns:
        raise ValueError("MACD 背离策略要求指标管道提供 macd_dif")
    if recent_low_lookback < 3 or pivot_window < 1:
        raise ValueError("低点窗口参数非法")
    work = add_bullish_patterns(frame).sort(["symbol", "date"]).with_row_index("_research_row")
    matched_rows: list[int] = []
    pattern_columns = {
        "engulfing": "signal_bullish_engulfing",
        "hammer": "signal_hammer",
        "morning_star": "signal_morning_star",
    }
    if pattern != "any" and pattern not in pattern_columns:
        raise ValueError(f"不支持的看涨形态: {pattern}")

    for part in work.partition_by("symbol", maintain_order=True):
        lows = part["low"].to_numpy().astype(float)
        macd = part["macd_dif"].to_numpy().astype(float)
        if pattern == "any":
            candle = np.logical_or.reduce(
                [
                    part["signal_bullish_engulfing"].to_numpy(),
                    part["signal_hammer"].to_numpy(),
                    part["signal_morning_star"].to_numpy(),
                ]
            )
        else:
            candle = part[pattern_columns[pattern]].to_numpy()
        row_ids = part["_research_row"].to_numpy()
        for index in range(len(part)):
            if not bool(candle[index]) or not np.isfinite(lows[index]) or not np.isfinite(macd[index]):
                continue
            recent_start = max(0, index - recent_low_lookback + 1)
            if lows[index] > np.nanmin(lows[recent_start : index + 1]):
                continue
            previous_candidates: list[int] = []
            earliest = max(pivot_window, index - recent_low_lookback * 2)
            latest = index - pivot_window - 1
            for previous in range(earliest, latest + 1):
                window = lows[previous - pivot_window : previous + pivot_window + 1]
                if np.isfinite(window).all() and lows[previous] <= np.min(window):
                    previous_candidates.append(previous)
            if not previous_candidates:
                continue
            previous = previous_candidates[-1]
            if lows[index] < lows[previous] and macd[index] > macd[previous]:
                matched_rows.append(int(row_ids[index]))

    return work.filter(pl.col("_research_row").is_in(matched_rows)).drop("_research_row")
