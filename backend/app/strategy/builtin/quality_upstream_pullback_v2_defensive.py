"""Quality upstream v2: baseline entry with faster defensive exits."""

from __future__ import annotations

import polars as pl

from app.strategy.builtin._quality_upstream_v2_common import (
    entry_signal,
    exit_after_two_closes_below_ma20,
    with_quality_columns,
)

META = {
    "id": "quality_upstream_pullback_v2_defensive",
    "name": "优质上游趋势回撤 v2 防守版",
    "description": "保留基线入场，使用更短持有、较小敞口和更快趋势退出控制回撤",
    "tags": ["模拟盘", "趋势回撤", "防守退出"],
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
        "entry": "基线趋势回撤收盘确认，下一交易日开盘撮合",
        "exit": "连续两日收盘低于 MA20，或实验计划止损与最长持有约束",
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
STOP_LOSS = -0.06
MAX_HOLD_DAYS = 30
LOOKBACK_DAYS = 160
ALERTS: list[dict] = []


def filter_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    pullback_min = float(params.get("pullback_min", 0.08))
    if pullback_min not in {0.08, 0.10, 0.12}:
        raise ValueError("pullback_min 仅支持 0.08、0.10 或 0.12")
    work = with_quality_columns(frame, prior_close_days=3)
    return work.filter(
        entry_signal(
            pullback_min=pullback_min,
            pullback_max=0.20,
            support_distance_max=0.03,
            volume_contraction_max=0.85,
        )
    )


exit_history = exit_after_two_closes_below_ma20
