from datetime import date, timedelta

import polars as pl

from app.strategy.builtin.custom_mrlahun5_v2 import META, filter_history


def _panel(change_pct: float = 0.04) -> pl.DataFrame:
    rows = []
    start = date(2026, 1, 1)
    for index in range(31):
        rows.append(
            {
                "symbol": "600000.SH",
                "date": start + timedelta(days=index),
                "open": 9.80,
                "high": 10.05,
                "low": 9.70,
                "close": 10.00,
                "change_pct": change_pct,
                "turnover_rate": 7.0,
                "vol_ratio_5d": 3.0,
                "float_shares": 1_000_000_000.0,
                "ma5": 9.50 + index * 0.01,
                "ma10": 9.30 + index * 0.009,
                "ma20": 9.10 + index * 0.008,
                "ma30": 8.90 + index * 0.007,
                "signal_limit_up": index == 25,
                "signal_volume_surge": True,
            }
        )
    return pl.DataFrame(rows)


def test_v2_converts_percentage_params_to_decimal_change() -> None:
    result = filter_history(_panel(), {})

    assert result.height > 0
    assert result["change_pct"].max() == 0.04


def test_v2_rejects_old_whole_number_change_representation() -> None:
    assert filter_history(_panel(change_pct=4.0), {}).is_empty()


def test_v2_enforces_configurable_lot_amount() -> None:
    assert filter_history(_panel(), {"max_position_amount": 500.0}).is_empty()
    assert META["limit"] == 5
    assert "consecutive_limit_ups" not in META["scoring"]

