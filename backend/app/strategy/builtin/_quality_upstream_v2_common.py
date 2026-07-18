"""Shared price-only calculations for quality upstream v2 experiments."""

from __future__ import annotations

import math

import polars as pl


def with_quality_columns(frame: pl.DataFrame, *, prior_close_days: int) -> pl.DataFrame:
    required = {"symbol", "date", "close", "low", "volume"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"优质上游 v2 缺少字段: {', '.join(missing)}")

    work = frame.sort(["symbol", "date"]).with_columns(
        pl.col("close").pct_change().over("symbol").alias("_quality_return_1d"),
        pl.col("close").rolling_mean(20).over("symbol").alias("_quality_ma20"),
        pl.col("close").rolling_mean(60).over("symbol").alias("_quality_ma60"),
        pl.col("close").rolling_mean(120).over("symbol").alias("_quality_ma120"),
        pl.col("close").rolling_max(60).over("symbol").alias("_quality_high60"),
        pl.col("low").rolling_min(10).over("symbol").alias("_quality_low10"),
        pl.col("volume").rolling_mean(5).over("symbol").alias("_quality_volume5"),
        pl.col("volume").shift(5).rolling_mean(20).over("symbol").alias("_quality_prior_volume20"),
        pl.col("close")
        .shift(1)
        .rolling_max(prior_close_days)
        .over("symbol")
        .alias("_quality_prior_close"),
    )
    return work.with_columns(
        (pl.col("close") / pl.col("_quality_high60") - 1.0).alias("pullback_pct"),
        (pl.col("_quality_low10") / pl.col("_quality_ma60") - 1.0).abs().alias("ma60_distance_pct"),
        (pl.col("_quality_volume5") / pl.col("_quality_prior_volume20")).alias("volume_contraction_ratio"),
        (pl.col("_quality_ma60") / pl.col("_quality_ma60").shift(20).over("symbol") - 1.0).alias(
            "ma60_slope_20d"
        ),
        (pl.col("close") / pl.col("_quality_prior_close") - 1.0).alias("rebound_strength"),
        (
            pl.col("_quality_return_1d").rolling_std(20).over("symbol") * math.sqrt(252)
        ).alias("realized_volatility_20d"),
    )


def entry_signal(
    *,
    pullback_min: float,
    pullback_max: float,
    support_distance_max: float,
    volume_contraction_max: float,
    volatility_max: float | None = None,
) -> pl.Expr:
    signal = (
        (pl.col("close") >= pl.col("_quality_ma120"))
        & (pl.col("_quality_ma60") >= pl.col("_quality_ma120"))
        & (pl.col("ma60_slope_20d") >= 0)
        & (pl.col("pullback_pct") <= -pullback_min)
        & (pl.col("pullback_pct") >= -pullback_max)
        & (pl.col("ma60_distance_pct") <= support_distance_max)
        & (pl.col("volume_contraction_ratio") <= volume_contraction_max)
        & (pl.col("close") > pl.col("_quality_ma20"))
        & (pl.col("close") > pl.col("_quality_prior_close"))
    )
    if volatility_max is not None:
        signal &= pl.col("realized_volatility_20d") <= volatility_max
    return signal


def exit_after_two_closes_below_ma20(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    del params
    required = {"symbol", "date", "close"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"优质上游 v2 退出缺少字段: {', '.join(missing)}")
    work = frame.sort(["symbol", "date"]).with_columns(
        pl.col("close").rolling_mean(20).over("symbol").alias("_quality_exit_ma20")
    )
    below = pl.col("close") < pl.col("_quality_exit_ma20")
    return work.filter(below & below.shift(1).over("symbol").fill_null(False))

