from datetime import date, datetime, timedelta

import polars as pl
import pytest

from app.backtest.cutoff import cutoff_minute, rebuild_signal_panel
from app.backtest.engine import MatcherConfig
from app.backtest.strategy import StrategyBacktestConfig


class RepoStub:
    def __init__(self, minute: pl.DataFrame) -> None:
        self.minute = minute

    def get_minute_by_dates(self, symbols, dates, asset_type="stock"):
        del symbols, dates, asset_type
        return self.minute


def _daily() -> pl.DataFrame:
    start = date(2026, 1, 1)
    rows = []
    for index in range(31):
        close = 10.0 + index * 0.01
        rows.append(
            {
                "symbol": "600000.SH",
                "date": start + timedelta(days=index),
                "open": close - 0.1,
                "high": close + 0.2,
                "low": close - 0.2,
                "close": close,
                "raw_open": close - 0.1,
                "raw_high": close + 0.2,
                "raw_low": close - 0.2,
                "raw_close": close,
                "volume": 1000.0,
                "amount": 10000.0,
                "float_shares": 1_000_000_000.0,
                "name": "测试股份",
            }
        )
    return pl.DataFrame(rows)


def test_cutoff_minute_validates_hhmm() -> None:
    assert cutoff_minute("14:35") == 875
    try:
        cutoff_minute("25:00")
    except ValueError as exc:
        assert "无效截点时间" in str(exc)
    else:
        raise AssertionError("invalid cutoff should fail")


def test_rebuild_ignores_bars_after_cutoff() -> None:
    target = date(2026, 1, 31)
    minute = pl.DataFrame(
        {
            "symbol": ["600000.SH", "600000.SH"],
            "datetime": [datetime(2026, 1, 31, 14, 35), datetime(2026, 1, 31, 14, 36)],
            "open": [10.0, 10.5],
            "high": [10.2, 99.0],
            "low": [9.9, 10.4],
            "close": [10.1, 99.0],
            "volume": [100.0, 900.0],
            "amount": [1010.0, 89100.0],
        }
    )

    result = rebuild_signal_panel(
        _daily(), RepoStub(minute), start=target, end=target,
        cutoff_time="14:35", asset_type="stock",
    )

    assert result.missing == []
    row = result.panel.filter(pl.col("date") == target).row(0, named=True)
    assert row["close"] == 10.1
    assert row["high"] == 10.2
    assert row["volume"] == 100.0


def test_rebuild_derives_partial_turnover_from_full_day_storage() -> None:
    target = date(2026, 1, 31)
    daily = _daily().drop("float_shares").with_columns(
        pl.lit(1.0).alias("turnover_rate")
    )
    minute = pl.DataFrame(
        {
            "symbol": ["600000.SH"],
            "datetime": [datetime(2026, 1, 31, 14, 35)],
            "open": [10.0],
            "high": [10.2],
            "low": [9.9],
            "close": [10.1],
            "volume": [100.0],
            "amount": [1010.0],
        }
    )

    result = rebuild_signal_panel(
        daily, RepoStub(minute), start=target, end=target,
        cutoff_time="14:35", asset_type="stock",
    )

    row = result.panel.filter(pl.col("date") == target).row(0, named=True)
    assert row["turnover_rate"] == pytest.approx(0.1)


def test_rebuild_reports_missing_formal_dates() -> None:
    target = date(2026, 1, 31)

    result = rebuild_signal_panel(
        _daily(), RepoStub(pl.DataFrame()), start=target, end=target,
        cutoff_time="14:35", asset_type="stock",
    )

    assert result.panel.is_empty()
    assert result.missing == [{"symbol": "600000.SH", "date": "2026-01-31"}]


def test_rebuild_requires_exact_cutoff_minute() -> None:
    target = date(2026, 1, 31)
    minute = pl.DataFrame(
        {
            "symbol": ["600000.SH"],
            "datetime": [datetime(2026, 1, 31, 14, 30)],
            "open": [10.0],
            "high": [10.1],
            "low": [9.9],
            "close": [10.0],
            "volume": [100.0],
            "amount": [1000.0],
        }
    )

    result = rebuild_signal_panel(
        _daily(), RepoStub(minute), start=target, end=target,
        cutoff_time="14:35", asset_type="stock",
    )

    assert result.panel.is_empty()
    assert result.missing == [{"symbol": "600000.SH", "date": "2026-01-31"}]


def test_cutoff_configs_require_minute_fill() -> None:
    try:
        MatcherConfig(entry_cutoff_time="14:35")
    except ValueError as exc:
        assert "minute_fill" in str(exc)
    else:
        raise AssertionError("matcher cutoff without minute data should fail")

    try:
        StrategyBacktestConfig(
            strategy_id="custom_mrlahun5_v2",
            symbols=["600000.SH"],
            start=date(2026, 1, 1),
            end=date(2026, 1, 31),
            signal_cutoff_time="14:35",
        )
    except ValueError as exc:
        assert "minute_fill" in str(exc)
    else:
        raise AssertionError("signal cutoff without minute data should fail")
