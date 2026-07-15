"""固定盘中截点的信号面板重建。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import polars as pl

from app.indicators.pipeline import compute_all


@dataclass(frozen=True)
class CutoffPanelResult:
    panel: pl.DataFrame
    missing: list[dict[str, str]]


def cutoff_minute(value: str) -> int:
    try:
        hour_text, minute_text = value.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"无效截点时间: {value}") from exc
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError(f"无效截点时间: {value}")
    return hour * 60 + minute


def rebuild_signal_panel(
    panel: pl.DataFrame,
    repo,
    *,
    start: date,
    end: date,
    cutoff_time: str,
    asset_type: str,
) -> CutoffPanelResult:
    """用正式区间内每个交易日截止时点的分钟聚合替换完整日线。"""
    cutoff = cutoff_minute(cutoff_time)
    formal = panel.filter((pl.col("date") >= start) & (pl.col("date") <= end))
    if formal.is_empty():
        return CutoffPanelResult(panel=panel, missing=[])

    keys = formal.select("symbol", "date").unique().sort(["symbol", "date"])
    symbols = keys["symbol"].unique().to_list()
    dates = keys["date"].unique().sort().to_list()
    minute = repo.get_minute_by_dates(symbols, dates, asset_type=asset_type)
    if minute.is_empty() or "datetime" not in minute.columns:
        missing = [
            {"symbol": str(row[0]), "date": str(row[1])[:10]}
            for row in keys.iter_rows()
        ]
        return CutoffPanelResult(panel=pl.DataFrame(), missing=missing)

    minute = minute.with_columns(
        [
            pl.col("datetime").dt.date().alias("date"),
            (
                pl.col("datetime").dt.hour().cast(pl.Int32) * 60
                + pl.col("datetime").dt.minute().cast(pl.Int32)
            ).alias("_minute_of_day"),
        ]
    ).filter(pl.col("_minute_of_day") <= cutoff)

    partial = (
        minute.sort(["symbol", "datetime"])
        .group_by(["symbol", "date"], maintain_order=True)
        .agg(
            [
                pl.col("open").first().alias("_cut_open"),
                pl.col("high").max().alias("_cut_high"),
                pl.col("low").min().alias("_cut_low"),
                pl.col("close").last().alias("_cut_close"),
                pl.col("volume").sum().alias("_cut_volume"),
                pl.col("amount").sum().alias("_cut_amount"),
            ]
        )
    )
    coverage = keys.join(
        partial.select("symbol", "date").with_columns(pl.lit(True).alias("_covered")),
        on=["symbol", "date"],
        how="left",
    )
    missing = [
        {"symbol": str(row[0]), "date": str(row[1])[:10]}
        for row in coverage.filter(pl.col("_covered").is_null()).select("symbol", "date").iter_rows()
    ]
    if missing:
        return CutoffPanelResult(panel=pl.DataFrame(), missing=missing)

    base = panel
    if "raw_close" not in base.columns:
        base = base.with_columns(pl.col("close").alias("raw_close"))
    if "raw_high" not in base.columns:
        base = base.with_columns(pl.col("high").alias("raw_high"))
    if "raw_low" not in base.columns:
        base = base.with_columns(pl.col("low").alias("raw_low"))
    if "raw_open" not in base.columns:
        base = base.with_columns(pl.col("open").alias("raw_open"))

    joined = base.join(partial, on=["symbol", "date"], how="left")
    in_formal = (pl.col("date") >= start) & (pl.col("date") <= end)
    adjustment = pl.when(pl.col("raw_close") > 0).then(
        pl.col("close") / pl.col("raw_close")
    ).otherwise(1.0)
    joined = joined.with_columns(
        [
            pl.when(in_formal).then(pl.col("_cut_open") * adjustment).otherwise(pl.col("open")).alias("open"),
            pl.when(in_formal).then(pl.col("_cut_high") * adjustment).otherwise(pl.col("high")).alias("high"),
            pl.when(in_formal).then(pl.col("_cut_low") * adjustment).otherwise(pl.col("low")).alias("low"),
            pl.when(in_formal).then(pl.col("_cut_close") * adjustment).otherwise(pl.col("close")).alias("close"),
            pl.when(in_formal).then(pl.col("_cut_volume")).otherwise(pl.col("volume")).alias("volume"),
            pl.when(in_formal).then(pl.col("_cut_amount")).otherwise(pl.col("amount")).alias("amount"),
            pl.when(in_formal).then(pl.col("_cut_open")).otherwise(pl.col("raw_open")).alias("raw_open"),
            pl.when(in_formal).then(pl.col("_cut_high")).otherwise(pl.col("raw_high")).alias("raw_high"),
            pl.when(in_formal).then(pl.col("_cut_low")).otherwise(pl.col("raw_low")).alias("raw_low"),
            pl.when(in_formal).then(pl.col("_cut_close")).otherwise(pl.col("raw_close")).alias("raw_close"),
        ]
    ).drop([column for column in joined.columns if column.startswith("_cut_")])

    instrument_columns = [
        column
        for column in ("symbol", "name", "limit_up", "limit_down")
        if column in joined.columns
    ]
    instruments = joined.select(instrument_columns).unique(subset=["symbol"])
    return CutoffPanelResult(
        panel=compute_all(joined.sort(["symbol", "date"]), instruments=instruments),
        missing=[],
    )
