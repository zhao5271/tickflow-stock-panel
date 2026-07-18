"""Fixed paper-trading profile for the balanced quality-upstream strategy."""

from __future__ import annotations

import polars as pl

from app.strategy.builtin import quality_upstream_pullback_v2_balanced as balanced

META = {
    "id": "quality_upstream_pullback_v2_balanced_paper",
    "name": "优质上游趋势回撤 v2 平衡版模拟盘",
    "description": "固定 10% 最小回撤和 5% 止损的人工模拟盘研究入口",
    "tags": ["模拟盘", "趋势回撤", "固定参数"],
    "version": "2.0.0-paper.1",
    "asset_types": ["stock"],
    "promotion_allowed": False,
    "simulation_only": True,
    "params": [],
    "signal_semantics": {
        "entry": "10%-18% 趋势回撤、MA60 支撑、缩量、两日转强和年化波动率上限确认",
        "exit": "5% 硬止损、连续两日收盘低于 MA20 或持有满 30 个交易日",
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

BASIC_FILTER = dict(balanced.BASIC_FILTER)
ENTRY_SIGNALS: list[str] = []
EXIT_SIGNALS: list[str] = []
STOP_LOSS = -0.05
MAX_HOLD_DAYS = 30
LOOKBACK_DAYS = 160
ALERTS = list(balanced.ALERTS)
exit_history = balanced.exit_history


def filter_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    del params
    return balanced.filter_history(frame, {"pullback_min": 0.10})
