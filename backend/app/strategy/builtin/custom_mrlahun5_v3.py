"""14:50 观察、14:55 确认的一夜持股 v3。"""

from __future__ import annotations

import polars as pl

META = {
    "id": "custom_mrlahun5_v3",
    "name": "一夜持股 v3",
    "description": "新高浅回踩后转强为核心, 量能、均线、分时和相对强弱按质量组合筛选。",
    "tags": ["隔夜策略", "尾盘确认", "量能台阶", "相对强弱", "50万模拟盘"],
    "version": "3.1.0",
    "asset_types": ["stock"],
    "params": [
        {"id": "change_min", "label": "最小涨幅(%)", "type": "float", "default": 2.5, "min": 0.0, "max": 10.0, "step": 0.1},
        {"id": "change_max", "label": "最大涨幅(%)", "type": "float", "default": 5.5, "min": 0.0, "max": 10.0, "step": 0.1},
        {"id": "turnover_min", "label": "最小换手率(%)", "type": "float", "default": 4.0, "min": 0.0, "max": 30.0, "step": 0.1},
        {"id": "turnover_max", "label": "最大换手率(%)", "type": "float", "default": 10.0, "min": 0.0, "max": 30.0, "step": 0.1},
        {"id": "volume_ratio_min", "label": "最小量比", "type": "float", "default": 1.5, "min": 0.5, "max": 10.0, "step": 0.1},
        {"id": "volume_ratio_max", "label": "最大量比", "type": "float", "default": 4.0, "min": 0.5, "max": 10.0, "step": 0.1},
        {"id": "float_cap_min", "label": "最小流通市值(亿元)", "type": "float", "default": 50.0, "min": 10.0, "max": 500.0, "step": 5.0},
        {"id": "float_cap_max", "label": "最大流通市值(亿元)", "type": "float", "default": 200.0, "min": 20.0, "max": 1000.0, "step": 10.0},
        {"id": "volume_step_ratio", "label": "三日量能放大倍数", "type": "float", "default": 1.2, "min": 1.0, "max": 2.0, "step": 0.1},
        {"id": "above_vwap_ratio", "label": "均价线上方分钟占比", "type": "float", "default": 0.7, "min": 0.5, "max": 1.0, "step": 0.05},
        {"id": "max_below_minutes", "label": "最长连续跌破分钟数", "type": "int", "default": 15, "min": 0, "max": 30, "step": 1},
        {"id": "resilience_excess", "label": "抗跌最小相对收益", "type": "float", "default": 0.003, "min": 0.0, "max": 0.02, "step": 0.001},
        {"id": "lead_excess", "label": "领涨最小相对收益", "type": "float", "default": 0.002, "min": 0.0, "max": 0.02, "step": 0.001},
        {"id": "pullback_tolerance", "label": "回踩均价线容差", "type": "float", "default": 0.003, "min": 0.001, "max": 0.01, "step": 0.001},
        {"id": "max_deep_breach_pct", "label": "回踩后最大跌破均价线(%)", "type": "float", "default": 0.2, "min": 0.0, "max": 2.0, "step": 0.1},
        {"id": "quality_min_count", "label": "附加强势质量最少命中数(0=全部硬过滤)", "type": "int", "default": 1, "min": 0, "max": 5, "step": 1},
        {"id": "max_position_amount", "label": "单标的最大计划金额(元)", "type": "float", "default": 100000.0, "min": 0.0, "max": 500000.0, "step": 1000.0},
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
        "_v3_relative_strength_score": 0.25,
        "_v3_vwap_score": 0.20,
        "vol_ratio_5d": 0.20,
        "momentum_5d": 0.10,
        "momentum_20d": 0.10,
        "turnover_rate": 0.10,
        "_v3_pullback_score": 0.05,
    },
    "signal_semantics": {
        "entry": "14:50 观察, 历史 5 分钟代理在 14:55 确认新高回踩均价线后转强并成交",
        "exit": "次交易日 09:55 可成交价退出; 停牌或跌停时记录无法成交",
        "future_data": False,
    },
    "data_requirements": {
        "columns": ["symbol", "date", "open", "high", "low", "close", "volume", "amount"],
        "minimum_history_days": 31,
        "minute_cutoffs": ["09:35", "14:50", "14:55", "09:55"],
        "historical_frequency": "5m_proxy",
        "market_proxy": "frozen_universe_equal_weight_intraday",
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
    "只自动筛选、评估和提醒, 不自动下单",
    "长历史复测使用 5 分钟 K 和冻结中盘池等权分钟收益作为大盘代理",
    "隔夜跳空、跌停或停牌可能导致止损无法按 -3% 成交",
]


def filter_history(df: pl.DataFrame, params: dict) -> pl.DataFrame:
    required = {
        "symbol", "date", "close", "volume", "change_pct", "turnover_rate",
        "vol_ratio_5d", "ma5", "ma10", "ma20", "_v3_above_vwap_ratio",
        "_v3_max_below_minutes", "_v3_resilience_excess", "_v3_lead_excess",
        "_v3_last_new_high_minute", "_v3_min_pullback_distance",
        "_v3_min_after_high_vwap_return", "_v3_deep_breach_after_high",
        "_v3_close_1450", "_v3_entry_price",
        "_v3_vwap_1455",
    }
    if df.is_empty() or not required.issubset(df.columns):
        return df.head(0)

    change_min = float(params.get("change_min", 2.5)) / 100.0
    change_max = float(params.get("change_max", 5.5)) / 100.0
    turnover_min = float(params.get("turnover_min", 4.0))
    turnover_max = float(params.get("turnover_max", 10.0))
    volume_ratio_min = float(params.get("volume_ratio_min", 1.5))
    volume_ratio_max = float(params.get("volume_ratio_max", 4.0))
    float_cap_min = float(params.get("float_cap_min", 50.0)) * 1e8
    float_cap_max = float(params.get("float_cap_max", 200.0)) * 1e8
    volume_step_ratio = float(params.get("volume_step_ratio", 1.2))
    above_vwap_ratio = float(params.get("above_vwap_ratio", 0.7))
    max_below_minutes = int(params.get("max_below_minutes", 15))
    resilience_excess = float(params.get("resilience_excess", 0.003))
    lead_excess = float(params.get("lead_excess", 0.002))
    pullback_tolerance = float(params.get("pullback_tolerance", 0.003))
    max_deep_breach = float(params.get("max_deep_breach_pct", 0.2)) / 100.0
    quality_min_count = int(params.get("quality_min_count", 1))
    max_position_amount = float(params.get("max_position_amount", 100000.0))
    lot_size = int(params.get("lot_size", 100))

    if "float_shares" in df.columns:
        float_market_cap = pl.col("close") * pl.col("float_shares")
    elif {"volume", "turnover_rate"}.issubset(df.columns):
        float_market_cap = (
            pl.when(pl.col("turnover_rate") > 0)
            .then(pl.col("close") * pl.col("volume") * 10000.0 / pl.col("turnover_rate"))
            .otherwise(None)
        )
    else:
        float_market_cap = pl.lit(None).cast(pl.Float64)

    history_volume = "_full_day_volume" if "_full_day_volume" in df.columns else "volume"
    hist = df.sort(["symbol", "date"]).with_columns(
        [
            float_market_cap.alias("_v3_float_market_cap"),
            *[
                pl.col(history_volume).shift(offset).over("symbol").alias(f"_v3_volume_{offset}")
                for offset in range(1, 6)
            ],
            *[
                pl.col(period).shift(offset).over("symbol").alias(f"_v3_{period}_{offset}")
                for period in ("ma5", "ma10", "ma20")
                for offset in range(1, 4)
            ],
        ]
    ).with_columns(
        (
            -2.0 * pl.col("_v3_volume_5")
            - pl.col("_v3_volume_4")
            + pl.col("_v3_volume_2")
            + 2.0 * pl.col("_v3_volume_1")
        ).alias("_v3_volume_slope_5d")
    )

    volume_step_ok = (
        (pl.col("_v3_volume_3") < pl.col("_v3_volume_2"))
        & (pl.col("_v3_volume_2") < pl.col("_v3_volume_1"))
        & (pl.col("_v3_volume_1") >= pl.col("_v3_volume_3") * volume_step_ratio)
        & (pl.col("_v3_volume_slope_5d") > 0)
    ).fill_null(False)
    ma_spread_ok = (
        (pl.col("_v3_ma5_1") > pl.col("_v3_ma10_1"))
        & (pl.col("_v3_ma10_1") > pl.col("_v3_ma20_1"))
        & (pl.col("_v3_ma5_1") > pl.col("_v3_ma5_2"))
        & (pl.col("_v3_ma5_2") > pl.col("_v3_ma5_3"))
        & (pl.col("_v3_ma10_1") > pl.col("_v3_ma10_2"))
        & (pl.col("_v3_ma10_2") > pl.col("_v3_ma10_3"))
        & (pl.col("_v3_ma20_1") > pl.col("_v3_ma20_2"))
        & (pl.col("_v3_ma20_2") > pl.col("_v3_ma20_3"))
        & (
            pl.col("_v3_ma5_1") - pl.col("_v3_ma10_1")
            > pl.col("_v3_ma5_3") - pl.col("_v3_ma10_3")
        )
        & (
            pl.col("_v3_ma10_1") - pl.col("_v3_ma20_1")
            > pl.col("_v3_ma10_3") - pl.col("_v3_ma20_3")
        )
    ).fill_null(False)
    relative_strength_ok = (
        (pl.col("_v3_resilience_excess") >= resilience_excess)
        | (pl.col("_v3_lead_excess") >= lead_excess)
    ).fill_null(False)
    confirmation_ok = (
        pl.col("_v3_last_new_high_minute").is_not_null()
        & (pl.col("_v3_min_pullback_distance") <= pullback_tolerance)
        & (pl.col("_v3_min_after_high_vwap_return") >= -max_deep_breach)
        & (pl.col("_v3_entry_price") > pl.col("_v3_close_1450"))
        & (pl.col("_v3_entry_price") > pl.col("_v3_vwap_1455"))
    ).fill_null(False)
    lot_amount_ok = (
        pl.col("_v3_entry_price") * lot_size <= max_position_amount
        if max_position_amount > 0
        else pl.lit(True)
    )

    activity_ok = (
        pl.col("change_pct").is_between(change_min, change_max, closed="both")
        & pl.col("turnover_rate").is_between(turnover_min, turnover_max, closed="both")
        & pl.col("vol_ratio_5d").is_between(volume_ratio_min, volume_ratio_max, closed="both")
        & pl.col("_v3_float_market_cap").is_between(float_cap_min, float_cap_max, closed="both")
    ).fill_null(False)
    vwap_quality_ok = (
        (pl.col("_v3_above_vwap_ratio") >= above_vwap_ratio)
        & (pl.col("_v3_max_below_minutes") <= max_below_minutes)
    ).fill_null(False)
    if quality_min_count > 0:
        quality_count = pl.sum_horizontal(
            activity_ok.cast(pl.Int8),
            volume_step_ok.cast(pl.Int8),
            ma_spread_ok.cast(pl.Int8),
            vwap_quality_ok.cast(pl.Int8),
            relative_strength_ok.cast(pl.Int8),
        )
        return hist.filter(
            confirmation_ok & lot_amount_ok & (quality_count >= quality_min_count)
        )
    return hist.filter(
        activity_ok
        & vwap_quality_ok
        & volume_step_ok
        & ma_spread_ok
        & relative_strength_ok
        & confirmation_ok
        & lot_amount_ok
    )
