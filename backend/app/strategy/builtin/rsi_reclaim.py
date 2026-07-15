"""RSI 从超卖区向上穿越确认。"""

import polars as pl

from app.strategy.research_signals import filter_rsi_reclaim

META = {
    "id": "rsi_reclaim",
    "name": "RSI 穿越确认",
    "description": "前一交易日 RSI 低于超卖阈值，当前交易日重新向上穿越",
    "tags": ["RSI", "反转", "确认"],
    "version": "1.0.0",
    "asset_types": ["stock", "etf"],
    "params": [
        {"id": "rsi_period", "label": "RSI 周期", "type": "int", "default": 14, "min": 2, "max": 50, "step": 1},
        {"id": "oversold", "label": "超卖阈值", "type": "float", "default": 30.0, "min": 10.0, "max": 50.0, "step": 1.0},
    ],
    "signal_semantics": {
        "entry": "前一日 RSI < oversold 且当日 RSI >= oversold，收盘确认后下一交易日开盘撮合",
        "future_data": False,
    },
    "data_requirements": {"columns": ["symbol", "date", "close"], "minimum_history_days": 60},
    "minimum_oos_trades": 30,
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

ENTRY_SIGNALS = []
EXIT_SIGNALS = ["signal_ma20_breakdown"]
STOP_LOSS = -0.08
MAX_HOLD_DAYS = 15
LOOKBACK_DAYS = 60
ALERTS = []


def filter_history(df: pl.DataFrame, params: dict) -> pl.DataFrame:
    return filter_rsi_reclaim(
        df,
        int(params.get("rsi_period", 14)),
        float(params.get("oversold", 30.0)),
    )
