"""14:35 尾盘筛选，次交易日 09:55 人工退出复核。"""

import polars as pl


META = {
    "id": "custom_mrlahun5_v2",
    "name": "一夜持股 v2",
    "description": "使用 14:35 截点数据筛选活跃趋势股，次交易日 09:55 退出复核。",
    "tags": ["隔夜策略", "尾盘选股", "截点回测", "小资金约束"],
    "version": "2.0.0",
    "asset_types": ["stock"],
    "params": [
        {"id": "change_min", "label": "最小涨幅(%)", "type": "float", "default": 3.0, "min": 0.0, "max": 10.0, "step": 0.1},
        {"id": "change_max", "label": "最大涨幅(%)", "type": "float", "default": 5.0, "min": 0.0, "max": 10.0, "step": 0.1},
        {"id": "turnover_min", "label": "最小换手率(%)", "type": "float", "default": 5.0, "min": 0.0, "max": 30.0, "step": 0.1},
        {"id": "turnover_max", "label": "最大换手率(%)", "type": "float", "default": 10.0, "min": 0.0, "max": 30.0, "step": 0.1},
        {"id": "volume_ratio_min", "label": "最小量比", "type": "float", "default": 2.0, "min": 0.5, "max": 10.0, "step": 0.1},
        {"id": "volume_ratio_max", "label": "最大量比", "type": "float", "default": 4.0, "min": 0.5, "max": 10.0, "step": 0.1},
        {"id": "float_cap_min", "label": "最小流通市值(亿元)", "type": "float", "default": 50.0, "min": 10.0, "max": 500.0, "step": 5.0},
        {"id": "float_cap_max", "label": "最大流通市值(亿元)", "type": "float", "default": 200.0, "min": 20.0, "max": 1000.0, "step": 10.0},
        {"id": "max_high_pullback", "label": "截点价距当日高点最大回撤(%)", "type": "float", "default": 1.5, "min": 0.0, "max": 5.0, "step": 0.1},
        {"id": "max_position_amount", "label": "单标的最大计划金额(元，0 不限制)", "type": "float", "default": 0.0, "min": 0.0, "max": 1000000.0, "step": 100.0},
        {"id": "lot_size", "label": "每手股数", "type": "int", "default": 100, "min": 100, "max": 1000, "step": 100},
    ],
    "basic_filter": {
        "price_min": 3,
        "price_max": None,
        "market_cap_min": 50e8,
        "amount_min": 0.5e8,
        "exclude_st": True,
        "exclude_new_days": 30,
    },
    "scoring": {
        "vol_ratio_5d": 0.30,
        "turnover_rate": 0.20,
        "momentum_5d": 0.20,
        "momentum_20d": 0.20,
        "change_pct": 0.10,
    },
    "signal_semantics": {
        "entry": "仅使用交易日 14:35 及以前的分钟数据，按 14:35 可成交价建仓",
        "exit": "次交易日 09:55 可成交价退出；停牌或跌停时记录无法成交",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "open", "high", "low", "close", "volume", "amount"],
        "minimum_history_days": 31,
        "minute_cutoffs": ["14:35", "09:55"],
    },
    "minimum_oos_trades": 30,
    "order_by": "score",
    "descending": True,
    "limit": 5,
    "display_limit": 5,
}

ENTRY_SIGNALS: list[str] = []
EXIT_SIGNALS: list[str] = []
STOP_LOSS = -0.03
MAX_HOLD_DAYS = 1
LOOKBACK_DAYS = 31
ALERTS = [
    "只自动筛选、评估和提醒，不自动下单",
    "14:50 后不新增候选",
    "隔夜跳空、跌停或停牌可能导致止损无法按 -3% 成交",
]


def filter_history(df: pl.DataFrame, params: dict) -> pl.DataFrame:
    if df.is_empty() or "date" not in df.columns:
        return df

    change_min = float(params.get("change_min", 3.0)) / 100.0
    change_max = float(params.get("change_max", 5.0)) / 100.0
    turnover_min = float(params.get("turnover_min", 5.0))
    turnover_max = float(params.get("turnover_max", 10.0))
    volume_ratio_min = float(params.get("volume_ratio_min", 2.0))
    volume_ratio_max = float(params.get("volume_ratio_max", 4.0))
    float_cap_min = float(params.get("float_cap_min", 50.0)) * 1e8
    float_cap_max = float(params.get("float_cap_max", 200.0)) * 1e8
    max_high_pullback = float(params.get("max_high_pullback", 1.5)) / 100.0
    max_position_amount = float(params.get("max_position_amount", 0.0))
    lot_size = int(params.get("lot_size", 100))
    if "float_shares" in df.columns:
        float_market_cap = pl.col("close") * pl.col("float_shares")
    elif {"volume", "turnover_rate"}.issubset(df.columns):
        float_market_cap = (
            pl.when(pl.col("turnover_rate") > 0)
            .then(
                pl.col("close")
                * pl.col("volume")
                * 10000.0
                / pl.col("turnover_rate")
            )
            .otherwise(None)
        )
    else:
        float_market_cap = pl.lit(None).cast(pl.Float64)

    hist = (
        df.sort(["symbol", "date"])
        .with_columns(
            [
                pl.col("ma5").shift(1).over("symbol").alias("_prev_ma5"),
                pl.col("ma10").shift(1).over("symbol").alias("_prev_ma10"),
                pl.col("ma20").shift(1).over("symbol").alias("_prev_ma20"),
                pl.col("ma30").shift(1).over("symbol").alias("_prev_ma30"),
                float_market_cap.alias("_float_market_cap"),
                ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias("_cutoff_typical_price"),
                (
                    pl.col("signal_limit_up")
                    .fill_null(False)
                    .cast(pl.Int8)
                    .rolling_max(window_size=15, min_samples=1)
                    .over("symbol")
                ).alias("_limit_up_in_15d"),
            ]
        )
    )

    trend_ok = (
        (pl.col("ma5") > pl.col("ma10"))
        & (pl.col("ma10") > pl.col("ma20"))
        & (pl.col("ma20") > pl.col("ma30"))
        & (pl.col("ma5") > pl.col("_prev_ma5"))
        & (pl.col("ma10") > pl.col("_prev_ma10"))
        & (pl.col("ma20") > pl.col("_prev_ma20"))
        & (pl.col("ma30") > pl.col("_prev_ma30"))
    ).fill_null(False)
    tail_strength_ok = (
        (pl.col("close") > pl.col("open"))
        & (pl.col("close") > pl.col("_cutoff_typical_price"))
        & (pl.col("close") >= pl.col("high") * (1.0 - max_high_pullback))
    ).fill_null(False)
    lot_amount_ok = (
        (pl.col("close") * lot_size) <= max_position_amount
        if max_position_amount > 0
        else pl.lit(True)
    )

    return hist.filter(
        pl.col("change_pct").is_between(change_min, change_max, closed="both")
        & pl.col("turnover_rate").is_between(turnover_min, turnover_max, closed="both")
        & pl.col("vol_ratio_5d").is_between(volume_ratio_min, volume_ratio_max, closed="both")
        & pl.col("_float_market_cap").is_between(float_cap_min, float_cap_max, closed="both")
        & lot_amount_ok
        & trend_ok
        & (pl.col("_limit_up_in_15d") >= 1).fill_null(False)
        & tail_strength_ok
        & pl.col("signal_volume_surge").fill_null(False)
    )
