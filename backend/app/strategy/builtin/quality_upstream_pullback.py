"""Quality upstream candidate: established trend, pullback, then confirmation."""

from __future__ import annotations

import polars as pl

META = {
    "id": "quality_upstream_pullback",
    "name": "优质上游趋势回撤",
    "description": "中长期趋势未破坏, 回撤至 MA60 附近并缩量止跌后确认",
    "tags": ["模拟盘", "趋势回撤", "质量复核"],
    "version": "1.0.0",
    "asset_types": ["stock"],
    "promotion_allowed": False,
    "simulation_only": True,
    "params": [
        {
            "id": "pullback_min",
            "label": "最小回撤",
            "type": "float",
            "default": 0.08,
            "min": 0.08,
            "max": 0.12,
            "step": 0.02,
        }
    ],
    "signal_semantics": {
        "entry": "收盘确认趋势、8%-20% 回撤、MA60 支撑、缩量和三日转强, 下一交易日开盘撮合",
        "exit": "实际成交价下跌 8%, 或连续两日收盘低于 MA60, 或持有满 60 个交易日",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "close", "low", "volume"],
        "minimum_history_days": 140,
        "financial_review_required": True,
    },
    "minimum_oos_trades": 30,
    "order_by": "ma60_distance_pct",
    "descending": False,
    "limit": 30,
}

BASIC_FILTER = {
    "exclude_st": True,
    "exclude_new_days": 365,
    "amount_min": 50_000_000.0,
}
ENTRY_SIGNALS: list[str] = []
EXIT_SIGNALS: list[str] = []
STOP_LOSS = -0.08
MAX_HOLD_DAYS = 60
LOOKBACK_DAYS = 160
ALERTS: list[dict] = []


def _with_trend_columns(frame: pl.DataFrame) -> pl.DataFrame:
    required = {"symbol", "date", "close", "low", "volume"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"优质上游趋势回撤缺少字段: {', '.join(missing)}")
    work = frame.sort(["symbol", "date"]).with_columns(
        pl.col("close").rolling_mean(20).over("symbol").alias("_quality_ma20"),
        pl.col("close").rolling_mean(60).over("symbol").alias("_quality_ma60"),
        pl.col("close").rolling_mean(120).over("symbol").alias("_quality_ma120"),
        pl.col("close").rolling_max(60).over("symbol").alias("_quality_high60"),
        pl.col("low").rolling_min(10).over("symbol").alias("_quality_low10"),
        pl.col("volume").rolling_mean(5).over("symbol").alias("_quality_volume5"),
        pl.col("volume").shift(5).rolling_mean(20).over("symbol").alias("_quality_prior_volume20"),
        pl.col("close").shift(1).rolling_max(3).over("symbol").alias("_quality_prior_close3"),
    )
    return work.with_columns(
        (pl.col("close") / pl.col("_quality_high60") - 1.0).alias("pullback_pct"),
        (pl.col("_quality_low10") / pl.col("_quality_ma60") - 1.0).abs().alias("ma60_distance_pct"),
        (pl.col("_quality_volume5") / pl.col("_quality_prior_volume20")).alias("volume_contraction_ratio"),
        (pl.col("_quality_ma60") / pl.col("_quality_ma60").shift(20).over("symbol") - 1.0).alias("ma60_slope_20d"),
    )


def filter_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    pullback_min = float(params.get("pullback_min", 0.08))
    if pullback_min not in {0.08, 0.10, 0.12}:
        raise ValueError("pullback_min 仅支持 0.08、0.10 或 0.12")
    work = _with_trend_columns(frame)
    signal = (
        (pl.col("close") >= pl.col("_quality_ma120"))
        & (pl.col("_quality_ma60") >= pl.col("_quality_ma120"))
        & (pl.col("ma60_slope_20d") >= 0)
        & (pl.col("pullback_pct") <= -pullback_min)
        & (pl.col("pullback_pct") >= -0.20)
        & (pl.col("ma60_distance_pct") <= 0.03)
        & (pl.col("volume_contraction_ratio") <= 0.85)
        & (pl.col("close") > pl.col("_quality_ma20"))
        & (pl.col("close") > pl.col("_quality_prior_close3"))
    )
    return work.filter(signal)


def exit_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    del params
    required = {"symbol", "date", "close"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"优质上游趋势退出缺少字段: {', '.join(missing)}")
    work = frame.sort(["symbol", "date"]).with_columns(
        pl.col("close").rolling_mean(60).over("symbol").alias("_quality_exit_ma60")
    )
    below = pl.col("close") < pl.col("_quality_exit_ma60")
    return work.filter(below & below.shift(1).over("symbol").fill_null(False))
