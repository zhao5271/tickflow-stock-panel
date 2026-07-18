"""Print the custom_mrlahun5_v2 condition funnel for an experiment plan."""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.backtest.cutoff import rebuild_signal_panel
from app.backtest.engine import BacktestEngine
from app.tickflow.repository import DataStore, KlineRepository


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    symbols = plan["universe"]["symbols"]
    start = date.fromisoformat(plan["period"]["start"])
    end = date.fromisoformat(plan["period"]["end"])

    repo = KlineRepository(DataStore(args.data_dir))
    panel = BacktestEngine(repo).load_panel(
        symbols, start - timedelta(days=180), end, asset_type="stock"
    )
    cutoff = rebuild_signal_panel(
        panel,
        repo,
        start=start,
        end=end,
        cutoff_time="14:35",
        asset_type="stock",
    )
    if cutoff.missing:
        raise SystemExit(f"分钟缺失: {len(cutoff.missing)}")
    frame = cutoff.panel.filter((pl.col("date") >= start) & (pl.col("date") <= end))
    frame = frame.sort(["symbol", "date"]).with_columns(
        pl.col("ma5").shift(1).over("symbol").alias("_prev_ma5"),
        pl.col("ma10").shift(1).over("symbol").alias("_prev_ma10"),
        pl.col("ma20").shift(1).over("symbol").alias("_prev_ma20"),
        pl.col("ma30").shift(1).over("symbol").alias("_prev_ma30"),
        pl.when(pl.col("turnover_rate") > 0)
        .then(pl.col("close") * pl.col("volume") * 10000.0 / pl.col("turnover_rate"))
        .otherwise(None)
        .alias("_float_market_cap"),
        ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias("_typical"),
        pl.col("signal_limit_up")
        .fill_null(False)
        .cast(pl.Int8)
        .rolling_max(window_size=15, min_samples=1)
        .over("symbol")
        .alias("_limit_up_in_15d"),
    )
    conditions = {
        "change_2.5_5.5": pl.col("change_pct").is_between(0.025, 0.055, closed="both"),
        "turnover_4_10": pl.col("turnover_rate").is_between(4.0, 10.0, closed="both"),
        "vol_ratio_1.5_4": pl.col("vol_ratio_5d").is_between(1.5, 4.0, closed="both"),
        "float_cap_50_200e8": pl.col("_float_market_cap").is_between(50e8, 200e8, closed="both"),
        "trend": (
            (pl.col("ma5") > pl.col("ma10"))
            & (pl.col("ma10") > pl.col("ma20"))
            & (pl.col("ma20") > pl.col("ma30"))
            & (pl.col("ma5") > pl.col("_prev_ma5"))
            & (pl.col("ma10") > pl.col("_prev_ma10"))
            & (pl.col("ma20") > pl.col("_prev_ma20"))
            & (pl.col("ma30") > pl.col("_prev_ma30"))
        ),
        "limit_up_in_15d": pl.col("_limit_up_in_15d") >= 1,
        "tail_strength": (
            (pl.col("close") > pl.col("open"))
            & (pl.col("close") > pl.col("_typical"))
            & (pl.col("close") >= pl.col("high") * 0.98)
        ),
        "volume_surge": pl.col("signal_volume_surge").fill_null(False),
    }
    cumulative = pl.lit(True)
    result = {"rows": frame.height, "individual": {}, "cumulative": {}}
    for name, condition in conditions.items():
        result["individual"][name] = frame.filter(condition.fill_null(False)).height
        cumulative = cumulative & condition.fill_null(False)
        result["cumulative"][name] = frame.filter(cumulative).height
    result["leave_one_out"] = {}
    for excluded in conditions:
        combined = pl.lit(True)
        for name, condition in conditions.items():
            if name != excluded:
                combined = combined & condition.fill_null(False)
        result["leave_one_out"][excluded] = frame.filter(combined).height
    first_three = (
        conditions["change_2.5_5.5"]
        & conditions["turnover_4_10"]
        & conditions["vol_ratio_1.5_4"]
    ).fill_null(False)
    result["intersections"] = {
        "first_three": frame.filter(first_three).height,
        "first_three_plus_trend": frame.filter(first_three & conditions["trend"].fill_null(False)).height,
        "first_three_plus_cap": frame.filter(first_three & conditions["float_cap_50_200e8"].fill_null(False)).height,
        "first_three_plus_trend_without_cap": frame.filter(
            first_three
            & conditions["trend"].fill_null(False)
            & conditions["limit_up_in_15d"].fill_null(False)
            & conditions["tail_strength"].fill_null(False)
            & conditions["volume_surge"].fill_null(False)
        ).height,
    }
    result["candidates"] = (
        frame.filter(cumulative)
        .select("symbol", "date", "change_pct", "turnover_rate", "vol_ratio_5d")
        .head(20)
        .to_dicts()
    )
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
