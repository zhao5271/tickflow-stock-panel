"""MACD 底背离并由看涨 K 线形态确认。"""

import polars as pl

from app.indicators.candlestick import require_talib
from app.strategy.research_signals import filter_macd_divergence_candle

require_talib()

META = {
    "id": "macd_divergence_candle",
    "name": "MACD 底背离与看涨形态",
    "description": "价格低点下降、对应 MACD 低点抬高，并出现固定 TA-Lib 看涨形态",
    "tags": ["MACD", "底背离", "K线形态"],
    "version": "1.0.0",
    "asset_types": ["stock", "etf"],
    "params": [
        {"id": "recent_low_lookback", "label": "最近低点窗口", "type": "int", "default": 20, "min": 5, "max": 60, "step": 1},
        {"id": "pattern", "label": "看涨形态", "type": "select", "default": "any", "options": ["any", "engulfing", "hammer", "morning_star"]},
    ],
    "signal_semantics": {
        "entry": "已确认历史低点与信号日可观察滚动低点构成价格更低、MACD DIF 更高的背离，且信号日为看涨吞没、锤子线或早晨之星",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "open", "high", "low", "close", "macd_dif"],
        "minimum_history_days": 120,
        "talib_version": "0.7.0",
    },
    "minimum_oos_trades": 30,
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

ENTRY_SIGNALS = []
EXIT_SIGNALS = ["signal_macd_dead"]
STOP_LOSS = -0.08
MAX_HOLD_DAYS = 20
LOOKBACK_DAYS = 120
ALERTS = []


def filter_history(df: pl.DataFrame, params: dict) -> pl.DataFrame:
    return filter_macd_divergence_candle(
        df,
        recent_low_lookback=int(params.get("recent_low_lookback", 20)),
        pivot_window=3,
        pattern=str(params.get("pattern", "any")),
    )
