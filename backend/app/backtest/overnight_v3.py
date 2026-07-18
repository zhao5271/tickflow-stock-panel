"""一夜持股 v3 的盘中原始特征。

历史长周期数据当前为 5 分钟 K; 本模块保留分钟数口径, 使未来切换到
1 分钟 K 时无需改变策略阈值。
"""

from __future__ import annotations

import polars as pl

_SESSION_START = 9 * 60 + 35
_OBSERVE_END = 14 * 60 + 50
_ENTRY_END = 14 * 60 + 55
_NEW_HIGH_START = 14 * 60 + 30
_NEW_HIGH_END = 14 * 60 + 45


def build_overnight_v3_features(minute: pl.DataFrame) -> pl.DataFrame:
    """按标的和交易日聚合 v3 所需的、不含可调阈值的盘中特征。"""
    required = {
        "symbol", "datetime", "high", "close", "volume", "amount",
    }
    if minute.is_empty() or not required.issubset(minute.columns):
        return pl.DataFrame()

    group = ["symbol", "date"]
    work = (
        minute.with_columns(
            [
                pl.col("datetime").dt.date().alias("date"),
                (
                    pl.col("datetime").dt.hour().cast(pl.Int32) * 60
                    + pl.col("datetime").dt.minute().cast(pl.Int32)
                ).alias("_minute_of_day"),
            ]
        )
        .filter(
            pl.col("_minute_of_day").is_between(
                _SESSION_START, _ENTRY_END, closed="both"
            )
        )
        .sort(["symbol", "datetime"])
    )
    if work.is_empty():
        return pl.DataFrame()

    bar_minutes = _infer_bar_minutes(work)
    ten_minute_steps = max(1, round(10 / bar_minutes))
    rolling_window = ten_minute_steps + 1

    work = work.with_columns(
        [
            pl.col("volume").fill_null(0).cum_sum().over(group).alias("_cum_volume"),
            pl.col("amount").fill_null(0).cum_sum().over(group).alias("_cum_amount"),
            pl.col("high").shift(1).cum_max().over(group).alias("_prior_high"),
            (
                pl.col("close")
                / pl.col("close").shift(ten_minute_steps).over(group)
                - 1.0
            ).alias("_return_10m"),
            pl.col("close")
            .rolling_max(window_size=rolling_window, min_samples=1)
            .over(group)
            .alias("_rolling_high_10m"),
        ]
    ).with_columns(
        [
            pl.when(pl.col("_cum_volume") > 0)
            .then(pl.col("_cum_amount") / (pl.col("_cum_volume") * 100.0))
            .otherwise(None)
            .alias("_vwap"),
            (pl.col("close") / pl.col("_rolling_high_10m") - 1.0)
            .alias("_drawdown_10m"),
            (pl.col("high") > pl.col("_prior_high"))
            .fill_null(False)
            .alias("_new_high"),
        ]
    )

    benchmark = work.group_by(["date", "datetime"]).agg(
        pl.col("_return_10m").mean().alias("_benchmark_return_10m")
    )
    work = work.join(benchmark, on=["date", "datetime"], how="left").with_columns(
        [
            (pl.col("_return_10m") - pl.col("_benchmark_return_10m"))
            .alias("_relative_return_10m"),
            (pl.col("close") >= pl.col("_vwap"))
            .fill_null(False)
            .alias("_above_vwap"),
        ]
    )

    observe = work.filter(pl.col("_minute_of_day") <= _OBSERVE_END)
    summary = observe.group_by(group).agg(
        [
            pl.col("_above_vwap").cast(pl.Float64).mean()
            .alias("_v3_above_vwap_ratio"),
            pl.when(
                (pl.col("_benchmark_return_10m") <= -0.007)
                & (pl.col("_drawdown_10m") >= -0.0035)
            )
            .then(pl.col("_relative_return_10m"))
            .otherwise(None)
            .max()
            .alias("_v3_resilience_excess"),
            pl.when(pl.col("_benchmark_return_10m") >= 0.005)
            .then(pl.col("_relative_return_10m"))
            .otherwise(None)
            .max()
            .alias("_v3_lead_excess"),
            pl.when(
                pl.col("_new_high")
                & pl.col("_minute_of_day").is_between(
                    _NEW_HIGH_START, _NEW_HIGH_END, closed="both"
                )
            )
            .then(pl.col("_minute_of_day"))
            .otherwise(None)
            .max()
            .alias("_v3_last_new_high_minute"),
        ]
    )

    runs = (
        observe.with_columns(
            pl.col("_above_vwap").cast(pl.Int64).cum_sum().over(group)
            .alias("_above_block")
        )
        .filter(~pl.col("_above_vwap"))
        .group_by([*group, "_above_block"])
        .agg(pl.len().alias("_below_bars"))
        .group_by(group)
        .agg(pl.col("_below_bars").max().alias("_max_below_bars"))
        .with_columns(
            (pl.col("_max_below_bars") * bar_minutes)
            .alias("_v3_max_below_minutes")
        )
        .select([*group, "_v3_max_below_minutes"])
    )
    summary = summary.join(runs, on=group, how="left").with_columns(
        pl.col("_v3_max_below_minutes").fill_null(0)
    )

    after_high = (
        work.join(
            summary.select([*group, "_v3_last_new_high_minute"]),
            on=group,
            how="left",
        )
        .filter(
            pl.col("_v3_last_new_high_minute").is_not_null()
            & (pl.col("_minute_of_day") > pl.col("_v3_last_new_high_minute"))
            & (pl.col("_minute_of_day") <= _OBSERVE_END)
        )
        .with_columns(
            [
                (pl.col("close") / pl.col("_vwap") - 1.0)
                .alias("_vwap_return"),
                (pl.col("close") / pl.col("_vwap") - 1.0)
                .abs()
                .alias("_vwap_distance"),
            ]
        )
        .group_by(group)
        .agg(
            [
                pl.col("_vwap_distance").min().alias("_v3_min_pullback_distance"),
                pl.col("_vwap_return").min().alias("_v3_min_after_high_vwap_return"),
                (pl.col("close") < pl.col("_vwap") * 0.998)
                .any()
                .alias("_v3_deep_breach_after_high"),
            ]
        )
    )

    exact = work.group_by(group).agg(
        [
            pl.when(pl.col("_minute_of_day") == _OBSERVE_END)
            .then(pl.col("close"))
            .otherwise(None)
            .max()
            .alias("_v3_close_1450"),
            pl.when(pl.col("_minute_of_day") == _ENTRY_END)
            .then(pl.col("close"))
            .otherwise(None)
            .max()
            .alias("_v3_entry_price"),
            pl.when(pl.col("_minute_of_day") == _ENTRY_END)
            .then(pl.col("_vwap"))
            .otherwise(None)
            .max()
            .alias("_v3_vwap_1455"),
        ]
    )

    return (
        summary.join(after_high, on=group, how="left")
        .join(exact, on=group, how="left")
        .with_columns(
            [
                pl.max_horizontal(
                    pl.col("_v3_resilience_excess").fill_null(0.0),
                    pl.col("_v3_lead_excess").fill_null(0.0),
                ).alias("_v3_relative_strength_score"),
                (
                    pl.col("_v3_above_vwap_ratio")
                    - pl.col("_v3_max_below_minutes") / 100.0
                ).clip(0.0, 1.0).alias("_v3_vwap_score"),
                (
                    1.0
                    - pl.col("_v3_min_pullback_distance").fill_null(1.0) / 0.01
                ).clip(0.0, 1.0).alias("_v3_pullback_score"),
                pl.lit(bar_minutes).alias("_v3_bar_minutes"),
            ]
        )
    )


def _infer_bar_minutes(frame: pl.DataFrame) -> int:
    diffs = (
        frame.with_columns(
            pl.col("datetime").diff().over(["symbol", "date"])
            .dt.total_minutes()
            .alias("_bar_minutes")
        )
        .filter(pl.col("_bar_minutes") > 0)
        ["_bar_minutes"]
    )
    if diffs.is_empty():
        return 1
    value = diffs.median()
    try:
        return max(round(float(value)), 1)
    except (TypeError, ValueError):
        return 1
