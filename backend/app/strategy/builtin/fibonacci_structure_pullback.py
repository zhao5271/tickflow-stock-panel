"""Metadata-only entry point for the dedicated Fibonacci research executor."""

import polars as pl


META = {
    "id": "fibonacci_structure_pullback",
    "name": "价格结构黄金分割回撤",
    "description": "左右各三根确认分型后的多头结构回撤研究",
    "tags": ["价格结构", "黄金分割", "实验"],
    "version": "1.0.0",
    "asset_types": ["stock"],
    "timeframes": ["1d"],
    "params": [],
    "signal_semantics": {
        "entry": "收盘确认后下一交易日开盘，仅用于固定八组合研究",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "open", "high", "low", "close", "volume"],
        "minimum_history_days": 30,
    },
    "validation_route": "fibonacci_structure_v1",
    "promotion_allowed": False,
}
ENTRY_SIGNALS = []
EXIT_SIGNALS = []
LOOKBACK_DAYS = 30
ALERTS = []
EXECUTION_BACKEND = "python_history_legacy"


def filter_history(frame: pl.DataFrame, params: dict) -> pl.DataFrame:
    return frame.head(0)
