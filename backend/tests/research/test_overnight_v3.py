from datetime import date, datetime, timedelta

import polars as pl

from app.backtest.overnight_v3 import build_overnight_v3_features
from app.strategy.builtin.custom_mrlahun5_v3 import filter_history


def _daily_history() -> pl.DataFrame:
    start = date(2026, 1, 1)
    volumes = [100.0, 110.0, 120.0, 140.0, 170.0, 220.0, 300.0, 400.0]
    rows = []
    for index, volume in enumerate(volumes):
        rows.append(
            {
                "symbol": "600000.SH",
                "date": start + timedelta(days=index),
                "close": 10.0 + index * 0.1,
                "volume": volume,
                "float_shares": 1_000_000_000.0,
                "change_pct": 0.04,
                "turnover_rate": 6.0,
                "vol_ratio_5d": 2.5,
                "momentum_5d": 0.05,
                "momentum_20d": 0.10,
                "ma5": 10.0 + index * 0.10,
                "ma10": 9.8 + index * 0.08,
                "ma20": 9.5 + index * 0.05,
                "_v3_above_vwap_ratio": 0.85 if index == 7 else None,
                "_v3_max_below_minutes": 5 if index == 7 else None,
                "_v3_resilience_excess": 0.006 if index == 7 else None,
                "_v3_lead_excess": None,
                "_v3_last_new_high_minute": 880 if index == 7 else None,
                "_v3_min_pullback_distance": 0.002 if index == 7 else None,
                "_v3_min_after_high_vwap_return": -0.001 if index == 7 else None,
                "_v3_deep_breach_after_high": False if index == 7 else None,
                "_v3_close_1450": 10.60 if index == 7 else None,
                "_v3_entry_price": 10.70 if index == 7 else None,
                "_v3_vwap_1455": 10.55 if index == 7 else None,
            }
        )
    return pl.DataFrame(rows)


def test_v3_accepts_recommended_daily_and_intraday_rules() -> None:
    result = filter_history(_daily_history(), {})
    assert result.height == 1
    assert result["date"][0] == date(2026, 1, 8)


def test_v3_rejects_missing_volume_staircase() -> None:
    frame = _daily_history().with_columns(
        pl.when(pl.col("date") == date(2026, 1, 7))
        .then(150.0)
        .otherwise(pl.col("volume"))
        .alias("volume")
    )
    assert filter_history(frame, {"quality_min_count": 0}).is_empty()


def test_v3_rejects_failed_pullback_confirmation() -> None:
    frame = _daily_history().with_columns(
        pl.when(pl.col("date") == date(2026, 1, 8))
        .then(10.50)
        .otherwise(pl.col("_v3_entry_price"))
        .alias("_v3_entry_price")
    )
    assert filter_history(frame, {}).is_empty()


def test_v3_adjusted_mode_accepts_core_pattern_with_one_quality_group() -> None:
    frame = _daily_history().with_columns(
        pl.when(pl.col("date").is_in([date(2026, 1, 6), date(2026, 1, 7)]))
        .then(8.0)
        .otherwise(pl.col("ma5"))
        .alias("ma5")
    )
    result = filter_history(
        frame,
        {
            "quality_min_count": 1,
            "change_min": 0,
            "change_max": 10,
            "turnover_min": 0,
            "turnover_max": 30,
            "volume_ratio_min": 0.5,
            "volume_ratio_max": 10,
            "float_cap_min": 10,
            "float_cap_max": 500,
        },
    )
    assert result.height == 1


def test_intraday_features_capture_new_high_pullback_and_restrengthening() -> None:
    rows = []
    times = []
    current = datetime(2026, 1, 8, 9, 35)
    while current.time() <= datetime(2026, 1, 8, 11, 30).time():
        times.append(current)
        current += timedelta(minutes=5)
    current = datetime(2026, 1, 8, 13, 5)
    while current.time() <= datetime(2026, 1, 8, 14, 55).time():
        times.append(current)
        current += timedelta(minutes=5)

    for symbol in ("600000.SH", "600001.SH"):
        for index, timestamp in enumerate(times):
            close = 10.0 + index * 0.005
            if symbol == "600001.SH" and timestamp.time() == datetime(2026, 1, 8, 10, 0).time():
                close *= 0.97
            if symbol == "600000.SH" and timestamp.time() == datetime(2026, 1, 8, 14, 40).time():
                close = 10.80
            elif symbol == "600000.SH" and timestamp.time() == datetime(2026, 1, 8, 14, 45).time():
                close = 10.55
            elif symbol == "600000.SH" and timestamp.time() == datetime(2026, 1, 8, 14, 50).time():
                close = 10.20
            elif symbol == "600000.SH" and timestamp.time() == datetime(2026, 1, 8, 14, 55).time():
                close = 10.35
            rows.append(
                {
                    "symbol": symbol,
                    "datetime": timestamp,
                    "high": close + 0.01,
                    "close": close,
                    "volume": 100.0,
                    "amount": close * 100.0 * 100.0,
                }
            )

    features = build_overnight_v3_features(pl.DataFrame(rows))
    row = features.filter(pl.col("symbol") == "600000.SH").row(0, named=True)
    assert row["_v3_bar_minutes"] == 5
    assert row["_v3_last_new_high_minute"] == 880
    assert row["_v3_entry_price"] == 10.35
    assert row["_v3_close_1450"] == 10.20
    assert row["_v3_min_pullback_distance"] is not None
    assert row["_v3_min_after_high_vwap_return"] is not None
