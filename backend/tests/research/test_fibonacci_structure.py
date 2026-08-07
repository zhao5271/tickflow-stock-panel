from __future__ import annotations

from datetime import date, timedelta

import polars as pl
import pytest

from app.backtest.engine import MatcherConfig
from app.research.fibonacci_structure import (
    build_candidates,
    confirmed_fractals,
    fixed_combinations,
    simulate_combination,
)
from app.research.validation import evaluate_fibonacci_research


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


def _execution_bars(*, limit_up_on_entry: bool = False) -> pl.DataFrame:
    start = date(2024, 2, 1)
    return pl.DataFrame(
        {
            "symbol": ["600000.SH"] * 7,
            "date": [start + timedelta(days=index) for index in range(7)],
            "open": [10.0, 10.0, 10.0, 12.0, 11.0, 8.5, 8.7],
            "high": [10.2, 10.0 if limit_up_on_entry else 10.4, 12.2, 12.1, 11.2, 8.8, 9.0],
            "low": [9.8, 10.0 if limit_up_on_entry else 9.8, 9.9, 10.8, 10.5, 8.2, 8.5],
            "close": [10.0, 10.0 if limit_up_on_entry else 10.2, 12.0, 11.0, 10.8, 8.5, 8.8],
            "volume": [1_000_000] * 7,
            "atr_14": [1.0] * 7,
            "signal_limit_up": [False, limit_up_on_entry, False, False, False, False, False],
            "signal_limit_down": [False] * 7,
        }
    )


def _candidate(frame: pl.DataFrame, *, swing_low: float = 9.0) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["600000.SH"],
            "signal_date": [frame[0, "date"]],
            "entry_variant": ["fib_0.5"],
            "ratio": [0.5],
            "swing_id": ["swing-1"],
            "swing_low": [swing_low],
            "swing_high": [12.0],
            "swing_low_date": [frame[0, "date"]],
            "swing_high_date": [frame[0, "date"]],
            "swing_high_confirmed_date": [frame[0, "date"]],
            "atr_14": [1.0],
            "industry_code": ["BANK"],
        }
    )


def _config() -> MatcherConfig:
    return MatcherConfig(
        matching="open_t+1",
        commission_pct=0.0003,
        minimum_commission_amount=5,
        stamp_tax_pct=0.0005,
        slippage_bps=5,
        initial_capital=100_000,
        max_positions=10,
        lot_size=100,
    )


def test_signal_enters_next_open_and_skips_locked_limit_up():
    frame = _execution_bars(limit_up_on_entry=True)

    result = simulate_combination(frame, _candidate(frame), _config(), "structure_2r")

    assert result.trades == []
    assert result.execution["buy_limit_up"] == 1


def test_structure_target_is_entry_plus_two_r():
    frame = _execution_bars()

    result = simulate_combination(frame, _candidate(frame, swing_low=9.0), _config(), "structure_2r")

    assert result.trades[0].risk_r == 1.0
    assert result.trades[0].target_price == 12.0
    assert result.trades[0].exit_reason == "take_profit_2r"


def test_t_plus_one_prevents_same_day_exit():
    frame = _execution_bars()

    result = simulate_combination(frame, _candidate(frame), _config(), "structure_2r")

    assert result.trades[0].exit_date > result.trades[0].entry_date


def test_atr_trailing_uses_observed_atr_and_highest_close():
    frame = _execution_bars()

    result = simulate_combination(frame, _candidate(frame), _config(), "atr_trailing")

    assert result.trades[0].initial_stop == 8.0
    assert result.trades[0].exit_reason == "atr_trailing"


def test_exit_signal_fills_next_tradable_open_after_limit_down():
    frame = _execution_bars().with_columns(
        pl.when(pl.col("date") == date(2024, 2, 4))
        .then(pl.lit(True))
        .otherwise(pl.col("signal_limit_down"))
        .alias("signal_limit_down")
    ).with_columns(
        pl.when(pl.col("date") == date(2024, 2, 4))
        .then(pl.lit(12.0))
        .otherwise(pl.col("open"))
        .alias("open"),
        pl.when(pl.col("date") == date(2024, 2, 4))
        .then(pl.lit(12.0))
        .otherwise(pl.col("high"))
        .alias("high"),
        pl.when(pl.col("date") == date(2024, 2, 4))
        .then(pl.lit(12.0))
        .otherwise(pl.col("low"))
        .alias("low"),
        pl.when(pl.col("date") == date(2024, 2, 4))
        .then(pl.lit(12.0))
        .otherwise(pl.col("close"))
        .alias("close"),
    )

    result = simulate_combination(frame, _candidate(frame), _config(), "structure_2r")

    assert result.trades[0].exit_price == 11.0
    assert result.trades[0].blocked_exit_days == 1


def test_trade_metrics_costs_and_industry_contribution_are_emitted():
    frame = _execution_bars()

    result = simulate_combination(frame, _candidate(frame), _config(), "structure_2r")

    trade = result.trades[0]
    assert trade.mae_pct == pytest.approx(-0.02)
    assert trade.mfe_pct == pytest.approx(0.22)
    assert result.costs["commission"] > 0
    assert result.costs["stamp_tax"] > 0
    assert result.costs["slippage"] > 0
    assert result.industry_contribution[0]["industry_code"] == "BANK"


def _stats(expectancy: float) -> dict:
    return {
        "n_trades": 30,
        "net_expectancy": expectancy,
        "max_drawdown": 0.10,
        "industry_contribution": [
            {"industry_code": "BANK", "net_pnl": 30.0},
            {"industry_code": "TECH", "net_pnl": 30.0},
            {"industry_code": "ENERGY", "net_pnl": 30.0},
        ],
        "year_contribution": [
            {"year": "2022", "net_pnl": 30.0},
            {"year": "2023", "net_pnl": 30.0},
            {"year": "2024", "net_pnl": 30.0},
        ],
    }


def _passing_matrix() -> dict:
    combinations = []
    for entry_variant, exit_rule in fixed_combinations():
        expectancy = 0.20 if entry_variant != "structure_baseline" else 0.10
        combinations.append(
            {
                "entry_variant": entry_variant,
                "exit_rule": exit_rule,
                "folds": [{"index": index, "oos": {"stats": _stats(expectancy)}} for index in range(3)],
                "final_holdout": {"stats": _stats(expectancy)},
            }
        )
    return {
        "matrix_version": "fibonacci_structure_v1",
        "combinations": combinations,
        "data_quality": {
            "membership_complete": True,
            "industry_complete": True,
            "tradability_complete": True,
            "fingerprints_complete": True,
            "stale": False,
        },
    }


def _combo(result: dict, entry_variant: str, exit_rule: str) -> dict:
    return next(
        row
        for row in result["combinations"]
        if row["entry_variant"] == entry_variant and row["exit_rule"] == exit_rule
    )


def test_fixed_matrix_contains_exactly_eight_combinations():
    assert fixed_combinations() == [
        ("fib_0.5", "structure_2r"),
        ("fib_0.5", "atr_trailing"),
        ("fib_0.705", "structure_2r"),
        ("fib_0.705", "atr_trailing"),
        ("fib_0.79", "structure_2r"),
        ("fib_0.79", "atr_trailing"),
        ("structure_baseline", "structure_2r"),
        ("structure_baseline", "atr_trailing"),
    ]


def test_fibonacci_gate_compares_each_combo_with_same_exit_baseline():
    result = evaluate_fibonacci_research(_passing_matrix())
    combo = _combo(result, "fib_0.705", "atr_trailing")

    assert combo["result"] == "pass"
    assert combo["baseline"] == "structure_baseline:atr_trailing"


def test_fibonacci_gate_requires_thirty_trades_in_each_valid_fold_and_holdout():
    matrix = _passing_matrix()
    _combo(matrix, "fib_0.5", "structure_2r")["folds"][0]["oos"]["stats"]["n_trades"] = 29

    result = evaluate_fibonacci_research(matrix)

    assert _combo(result, "fib_0.5", "structure_2r")["result"] == "insufficient_data"


def test_fibonacci_gate_does_not_promote_best_of_eight():
    matrix = _passing_matrix()
    _combo(matrix, "fib_0.79", "atr_trailing")["final_holdout"]["stats"]["net_expectancy"] = -0.1

    result = evaluate_fibonacci_research(matrix)

    assert result["overall_result"] == "mixed"
    assert _combo(result, "fib_0.79", "atr_trailing")["result"] == "fail"
