"""Quality upstream v2: baseline gates with transparent daily ranking."""

from __future__ import annotations

import polars as pl

from app.strategy.builtin._quality_upstream_v2_common import (
    entry_signal,
    exit_after_two_closes_below_ma20,
    with_quality_columns,
)

META = {
    "id": "quality_upstream_pullback_v2_ranked",
    "name": "优质上游趋势回撤 v2 排序版",
    "description": "保留基线硬门槛，按趋势、支撑、缩量、反弹和波动质量选择同日候选",
    "tags": ["模拟盘", "趋势回撤", "透明排序"],
    "version": "2.0.0",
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
        "entry": "基线硬门槛通过后，按五项可解释技术质量进行同日横截面排序",
        "exit": "连续两日收盘低于 MA20，或实验计划止损与最长持有约束",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "close", "low", "volume"],
        "minimum_history_days": 140,
        "financial_review_required": True,
    },
    "minimum_oos_trades": 30,
    "order_by": "quality_rank_score",
    "descending": True,
    "limit": 30,
}

BASIC_FILTER = {
    "exclude_st": True,
    "exclude_new_days": 365,
    "amount_min": 50_000_000.0,
}
ENTRY_SIGNALS: list[str] = []
EXIT_SIGNALS: list[str] = []
STOP_LOSS = -0.06
MAX_HOLD_DAYS = 30
LOOKBACK_DAYS = 160
ALERTS: list[dict] = []


def _percentile(column: str, *, higher_is_better: bool) -> pl.Expr:
    count = pl.len().over("date").cast(pl.Float64)
    percentile = pl.col(column).rank(method="average").over("date") / count
    return percentile if higher_is_better else 1.0 - percentile + 1.0 / count


def filter_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    pullback_min = float(params.get("pullback_min", 0.08))
    if pullback_min not in {0.08, 0.10, 0.12}:
        raise ValueError("pullback_min 仅支持 0.08、0.10 或 0.12")
    work = with_quality_columns(frame, prior_close_days=3).filter(
        entry_signal(
            pullback_min=pullback_min,
            pullback_max=0.20,
            support_distance_max=0.03,
            volume_contraction_max=0.85,
        )
    )
    return work.with_columns(
        (
            _percentile("ma60_slope_20d", higher_is_better=True) * 25
            + _percentile("ma60_distance_pct", higher_is_better=False) * 25
            + _percentile("volume_contraction_ratio", higher_is_better=False) * 20
            + _percentile("rebound_strength", higher_is_better=True) * 20
            + _percentile("realized_volatility_20d", higher_is_better=False) * 10
        ).alias("quality_rank_score")
    )


exit_history = exit_after_two_closes_below_ma20
