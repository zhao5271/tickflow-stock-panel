from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from app.research.fibonacci_structure import build_candidates, confirmed_fractals


def _bars(high: list[float], low: list[float]) -> pl.DataFrame:
    start = date(2024, 1, 2)
    return pl.DataFrame(
        {
            "symbol": ["600000.SH"] * len(high),
            "date": [start + timedelta(days=index) for index in range(len(high))],
            "open": [(top + bottom) / 2 for top, bottom in zip(high, low)],
            "high": high,
            "low": low,
            "close": [(top + bottom) / 2 for top, bottom in zip(high, low)],
            "volume": [1_000_000] * len(high),
            "atr_14": [1.0] * len(high),
        }
    )


def _two_leg_uptrend() -> pl.DataFrame:
    high = [15, 14, 13, 12, 13, 14, 15, 20, 19, 18, 17, 16, 17, 18, 19, 25, 24, 23, 22, 21, 22, 23]
    low = [13, 12, 11, 10, 11, 12, 13, 15, 14, 13, 14, 12, 14, 15, 16, 18, 17, 16, 15, 18, 15, 16]
    return _bars(high, low)


def _all_members(frame: pl.DataFrame) -> pl.DataFrame:
    return frame.select("symbol", "date").with_columns(
        pl.lit(True).alias("is_member"),
        pl.lit("BANK").alias("industry_code"),
    )


def _no_members(frame: pl.DataFrame) -> pl.DataFrame:
    return frame.select("symbol", "date").with_columns(
        pl.lit(False).alias("is_member"),
        pl.lit("BANK").alias("industry_code"),
    )


def test_fractal_is_visible_only_after_three_right_bars():
    frame = _bars(high=[8, 9, 10, 15, 11, 10, 9], low=[7, 8, 9, 10, 9, 8, 7])

    result = confirmed_fractals(frame, left=3, right=3)

    high = result.filter(pl.col("fractal_type") == "high").row(0, named=True)
    assert high["pivot_date"] == frame[3, "date"]
    assert high["confirmed_date"] == frame[6, "date"]


def test_equal_neighbor_is_not_a_strict_fractal():
    frame = _bars(high=[8, 9, 10, 15, 15, 10, 9], low=[7, 8, 9, 10, 9, 8, 7])

    assert confirmed_fractals(frame, left=3, right=3).is_empty()


def test_candidates_require_confirmed_higher_high_and_higher_low():
    frame = _two_leg_uptrend()
    result = build_candidates(frame, ratio=0.705, membership=_all_members(frame))

    assert result.select("entry_variant", "ratio").unique().rows() == [("fib_0.705", 0.705)]
    assert result.get_column("signal_date").min() > result.get_column(
        "swing_high_confirmed_date"
    ).min()


def test_same_swing_ratio_emits_only_first_touch():
    frame = _two_leg_uptrend()
    result = build_candidates(frame, ratio=0.705, membership=_all_members(frame))

    assert result.group_by("swing_id").len().get_column("len").max() == 1


def test_non_member_on_signal_date_is_excluded():
    frame = _two_leg_uptrend()

    assert build_candidates(frame, ratio=0.5, membership=_no_members(frame)).is_empty()
