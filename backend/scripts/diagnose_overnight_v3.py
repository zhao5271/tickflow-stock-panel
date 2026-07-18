"""Print the custom_mrlahun5_v3 condition funnel for an experiment plan."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.backtest.cutoff import rebuild_signal_panel
from app.backtest.engine import BacktestEngine
from app.strategy.builtin.custom_mrlahun5_v3 import filter_history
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
        panel, repo, start=start, end=end, cutoff_time="14:55", asset_type="stock"
    )
    if cutoff.missing:
        raise SystemExit(f"分钟缺失: {len(cutoff.missing)}")
    frame = cutoff.panel.filter(
        (pl.col("date") >= start) & (pl.col("date") <= end)
    )
    history_volume = "_full_day_volume" if "_full_day_volume" in frame.columns else "volume"
    frame = frame.sort(["symbol", "date"]).with_columns(
        [
            pl.when(pl.col("turnover_rate") > 0)
            .then(pl.col("close") * pl.col("volume") * 10000.0 / pl.col("turnover_rate"))
            .otherwise(None)
            .alias("_float_market_cap"),
            *[
                pl.col(history_volume).shift(offset).over("symbol").alias(f"_volume_{offset}")
                for offset in range(1, 6)
            ],
            *[
                pl.col(period).shift(offset).over("symbol").alias(f"_{period}_{offset}")
                for period in ("ma5", "ma10", "ma20")
                for offset in range(1, 4)
            ],
        ]
    ).with_columns(
        (
            -2.0 * pl.col("_volume_5")
            - pl.col("_volume_4")
            + pl.col("_volume_2")
            + 2.0 * pl.col("_volume_1")
        ).alias("_volume_slope")
    )

    volume_step = (
        (pl.col("_volume_3") < pl.col("_volume_2"))
        & (pl.col("_volume_2") < pl.col("_volume_1"))
        & (pl.col("_volume_1") >= pl.col("_volume_3") * 1.3)
        & (pl.col("_volume_slope") > 0)
    )
    ma_spread = (
        (pl.col("_ma5_1") > pl.col("_ma10_1"))
        & (pl.col("_ma10_1") > pl.col("_ma20_1"))
        & (pl.col("_ma5_1") > pl.col("_ma5_2"))
        & (pl.col("_ma5_2") > pl.col("_ma5_3"))
        & (pl.col("_ma10_1") > pl.col("_ma10_2"))
        & (pl.col("_ma10_2") > pl.col("_ma10_3"))
        & (pl.col("_ma20_1") > pl.col("_ma20_2"))
        & (pl.col("_ma20_2") > pl.col("_ma20_3"))
        & (pl.col("_ma5_1") - pl.col("_ma10_1") > pl.col("_ma5_3") - pl.col("_ma10_3"))
        & (pl.col("_ma10_1") - pl.col("_ma20_1") > pl.col("_ma10_3") - pl.col("_ma20_3"))
    )
    conditions = {
        "change_3_5": pl.col("change_pct").is_between(0.03, 0.05, closed="both"),
        "turnover_5_10": pl.col("turnover_rate").is_between(5.0, 10.0, closed="both"),
        "vol_ratio_2_4": pl.col("vol_ratio_5d").is_between(2.0, 4.0, closed="both"),
        "float_cap_50_200e8": pl.col("_float_market_cap").is_between(50e8, 200e8, closed="both"),
        "volume_step": volume_step,
        "ma_spread": ma_spread,
        "above_vwap_80": pl.col("_v3_above_vwap_ratio") >= 0.8,
        "below_vwap_max_5m": pl.col("_v3_max_below_minutes") <= 5,
        "relative_strength": (
            (pl.col("_v3_resilience_excess") >= 0.005)
            | (pl.col("_v3_lead_excess") >= 0.003)
        ),
        "new_high": pl.col("_v3_last_new_high_minute").is_not_null(),
        "pullback_0.3pct": pl.col("_v3_min_pullback_distance") <= 0.003,
        "no_deep_breach": ~pl.col("_v3_deep_breach_after_high").fill_null(True),
        "restrengthen": (
            (pl.col("_v3_entry_price") > pl.col("_v3_close_1450"))
            & (pl.col("_v3_entry_price") > pl.col("_v3_vwap_1455"))
        ),
        "one_lot_under_100k": pl.col("_v3_entry_price") * 100 <= 100000,
    }
    cumulative = pl.lit(True)
    result = {
        "rows": frame.height,
        "null_counts": {
            column: frame[column].null_count()
            for column in (
                "turnover_rate", "vol_ratio_5d", "_v3_above_vwap_ratio",
                "_v3_resilience_excess", "_v3_lead_excess",
                "_v3_min_pullback_distance", "_v3_entry_price",
            )
        },
        "individual": {},
        "cumulative": {},
    }
    for name, condition in conditions.items():
        clean = condition.fill_null(False)
        result["individual"][name] = frame.filter(clean).height
        cumulative = cumulative & clean
        result["cumulative"][name] = frame.filter(cumulative).height

    result["relaxed"] = {}
    relaxed_sets = {
        "market_only": ["change_3_5", "turnover_5_10", "vol_ratio_2_4", "float_cap_50_200e8"],
        "trend_volume": ["volume_step", "ma_spread"],
        "intraday_strength": ["above_vwap_80", "below_vwap_max_5m", "relative_strength"],
        "entry_pattern": ["new_high", "pullback_0.3pct", "no_deep_breach", "restrengthen"],
    }
    for label, names in relaxed_sets.items():
        combined = pl.lit(True)
        for name in names:
            combined = combined & conditions[name].fill_null(False)
        result["relaxed"][label] = frame.filter(combined).height

    adjusted = {
        "change_2.5_5.5": pl.col("change_pct").is_between(0.025, 0.055, closed="both"),
        "turnover_4_10": pl.col("turnover_rate").is_between(4.0, 10.0, closed="both"),
        "vol_ratio_1.5_4": pl.col("vol_ratio_5d").is_between(1.5, 4.0, closed="both"),
        "float_cap": conditions["float_cap_50_200e8"],
        "volume_step_1.2": (
            (pl.col("_volume_3") < pl.col("_volume_2"))
            & (pl.col("_volume_2") < pl.col("_volume_1"))
            & (pl.col("_volume_1") >= pl.col("_volume_3") * 1.2)
            & (pl.col("_volume_slope") > 0)
        ),
        "ma_spread": ma_spread,
        "above_vwap_75": pl.col("_v3_above_vwap_ratio") >= 0.75,
        "below_vwap_max_10m": pl.col("_v3_max_below_minutes") <= 10,
        "relative_strength_relaxed": (
            (pl.col("_v3_resilience_excess") >= 0.003)
            | (pl.col("_v3_lead_excess") >= 0.002)
        ),
        "new_high": conditions["new_high"],
        "pullback_0.5pct": pl.col("_v3_min_pullback_distance") <= 0.005,
        "no_deep_breach": conditions["no_deep_breach"],
        "restrengthen": conditions["restrengthen"],
    }
    result["adjusted_cumulative"] = {}
    adjusted_cumulative = pl.lit(True)
    for name, condition in adjusted.items():
        adjusted_cumulative = adjusted_cumulative & condition.fill_null(False)
        result["adjusted_cumulative"][name] = frame.filter(adjusted_cumulative).height

    result["strategy_scenarios"] = {
        "default": filter_history(frame, {}).height,
        "relaxed": filter_history(
            frame,
            {
                "change_min": 2.5,
                "change_max": 5.5,
                "turnover_min": 4.0,
                "volume_ratio_min": 1.5,
                "volume_step_ratio": 1.2,
                "above_vwap_ratio": 0.75,
                "max_below_minutes": 10,
                "resilience_excess": 0.003,
                "lead_excess": 0.002,
                "pullback_tolerance": 0.005,
            },
        ).height,
        "broad_thresholds": filter_history(
            frame,
            {
                "change_min": 0.0,
                "change_max": 10.0,
                "turnover_min": 0.0,
                "turnover_max": 30.0,
                "volume_ratio_min": 0.5,
                "volume_ratio_max": 10.0,
                "float_cap_min": 10.0,
                "float_cap_max": 500.0,
                "volume_step_ratio": 1.0,
                "above_vwap_ratio": 0.5,
                "max_below_minutes": 30,
                "resilience_excess": 0.0,
                "lead_excess": 0.0,
                "pullback_tolerance": 0.01,
                "max_position_amount": 500000.0,
            },
        ).height,
    }
    broad_conditions = {
        "volume_step": (
            (pl.col("_volume_3") < pl.col("_volume_2"))
            & (pl.col("_volume_2") < pl.col("_volume_1"))
            & (pl.col("_volume_slope") > 0)
        ),
        "ma_spread": ma_spread,
        "above_vwap_50": pl.col("_v3_above_vwap_ratio") >= 0.5,
        "below_vwap_max_30m": pl.col("_v3_max_below_minutes") <= 30,
        "relative_event": (
            pl.col("_v3_resilience_excess").is_not_null()
            | pl.col("_v3_lead_excess").is_not_null()
        ),
        "new_high": conditions["new_high"],
        "pullback_1pct": pl.col("_v3_min_pullback_distance") <= 0.01,
        "no_deep_breach": conditions["no_deep_breach"],
        "restrengthen": conditions["restrengthen"],
    }
    result["broad_hard_cumulative"] = {}
    broad_cumulative = pl.lit(True)
    for name, condition in broad_conditions.items():
        broad_cumulative = broad_cumulative & condition.fill_null(False)
        result["broad_hard_cumulative"][name] = frame.filter(broad_cumulative).height
    result["broad_leave_one_out"] = {}
    for excluded in broad_conditions:
        combined = pl.lit(True)
        for name, condition in broad_conditions.items():
            if name != excluded:
                combined = combined & condition.fill_null(False)
        result["broad_leave_one_out"][excluded] = frame.filter(combined).height
    bundles = {
        "trend_and_pattern": [
            "volume_step", "ma_spread", "new_high", "pullback_1pct",
            "no_deep_breach", "restrengthen",
        ],
        "trend_relative_pattern": [
            "volume_step", "ma_spread", "relative_event", "new_high",
            "pullback_1pct", "no_deep_breach", "restrengthen",
        ],
        "intraday_and_pattern": [
            "above_vwap_50", "below_vwap_max_30m", "relative_event",
            "new_high", "pullback_1pct", "no_deep_breach", "restrengthen",
        ],
        "trend_intraday_without_pattern": [
            "volume_step", "ma_spread", "above_vwap_50",
            "below_vwap_max_30m", "relative_event",
        ],
    }
    result["bundles"] = {}
    for label, names in bundles.items():
        combined = pl.lit(True)
        for name in names:
            combined = combined & broad_conditions[name].fill_null(False)
        result["bundles"][label] = frame.filter(combined).height
    pattern = (
        conditions["new_high"].fill_null(False)
        & (pl.col("_v3_min_pullback_distance") <= 0.005).fill_null(False)
        & conditions["no_deep_breach"].fill_null(False)
        & conditions["restrengthen"].fill_null(False)
    )
    quality_flags = [
        adjusted["volume_step_1.2"].fill_null(False),
        ma_spread.fill_null(False),
        (
            (pl.col("_v3_above_vwap_ratio") >= 0.70)
            & (pl.col("_v3_max_below_minutes") <= 15)
        ).fill_null(False),
        adjusted["relative_strength_relaxed"].fill_null(False),
        (
            adjusted["change_2.5_5.5"]
            & adjusted["turnover_4_10"]
            & adjusted["vol_ratio_1.5_4"]
            & adjusted["float_cap"]
        ).fill_null(False),
    ]
    quality_count = pl.sum_horizontal(
        *[flag.cast(pl.Int8) for flag in quality_flags]
    )
    result["pattern_quality"] = {
        f"at_least_{minimum}": frame.filter(pattern & (quality_count >= minimum)).height
        for minimum in range(1, 6)
    }
    result["adjustment_grid_counts"] = {}
    for pullback in (0.003, 0.005):
        for deep_pct in (0.2, 0.5, 1.0):
            for quality_min in (1, 2):
                key = f"pullback={pullback},deep={deep_pct},quality={quality_min}"
                result["adjustment_grid_counts"][key] = filter_history(
                    frame,
                    {
                        "change_min": 2.5,
                        "change_max": 5.5,
                        "turnover_min": 4.0,
                        "turnover_max": 10.0,
                        "volume_ratio_min": 1.5,
                        "volume_ratio_max": 4.0,
                        "volume_step_ratio": 1.2,
                        "above_vwap_ratio": 0.7,
                        "max_below_minutes": 15,
                        "resilience_excess": 0.003,
                        "lead_excess": 0.002,
                        "pullback_tolerance": pullback,
                        "max_deep_breach_pct": deep_pct,
                        "quality_min_count": quality_min,
                    },
                ).height

    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
