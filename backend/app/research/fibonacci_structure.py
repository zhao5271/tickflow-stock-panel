from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from math import floor
from typing import Literal

import polars as pl

from app.backtest.engine import MatcherConfig


ENTRY_VARIANTS = ("fib_0.5", "fib_0.705", "fib_0.79", "structure_baseline")
EXIT_RULES = ("structure_2r", "atr_trailing")
CANDIDATE_COLUMNS = {
    "symbol": pl.Utf8,
    "signal_date": pl.Date,
    "entry_variant": pl.Utf8,
    "ratio": pl.Float64,
    "swing_id": pl.Utf8,
    "swing_low": pl.Float64,
    "swing_high": pl.Float64,
    "swing_low_date": pl.Date,
    "swing_high_date": pl.Date,
    "swing_high_confirmed_date": pl.Date,
    "atr_14": pl.Float64,
    "industry_code": pl.Utf8,
}


def fixed_combinations() -> list[tuple[str, str]]:
    return [
        (entry_variant, exit_rule)
        for entry_variant in ENTRY_VARIANTS
        for exit_rule in EXIT_RULES
    ]


@dataclass
class FibonacciTrade:
    symbol: str
    industry_code: str
    entry_date: date
    exit_date: date
    entry_price: float
    exit_price: float
    shares: int
    exit_reason: str
    exit_signal_date: date
    blocked_exit_days: int
    risk_r: float
    target_price: float
    initial_stop: float
    duration: int
    mae_pct: float
    mfe_pct: float
    net_pnl: float


@dataclass
class CombinationResult:
    trades: list[FibonacciTrade]
    equity_curve: list[dict]
    costs: dict[str, float]
    execution: dict[str, int]
    industry_contribution: list[dict]


class FibonacciDataError(ValueError):
    pass


@dataclass
class OpenPosition:
    symbol: str
    industry_code: str
    entry_date: date
    entry_price: float
    shares: int
    swing_low: float
    entry_atr: float
    highest_close: float
    risk_r: float
    target_price: float
    initial_stop: float
    entry_cost: float
    holding_days: int = 0
    pending_exit_reason: str | None = None
    exit_signal_date: date | None = None
    blocked_exit_days: int = 0
    mae_pct: float = 0.0
    mfe_pct: float = 0.0


def close_exit_reason(
    position: OpenPosition,
    close: float,
    atr: float,
    rule: str,
) -> str | None:
    if rule == "structure_2r":
        if close < position.swing_low:
            return "structure_stop"
        if close >= position.target_price:
            return "take_profit_2r"
        return None
    trailing_line = position.highest_close - 3.0 * atr
    if close < position.initial_stop:
        return "atr_initial_stop"
    if close < trailing_line:
        return "atr_trailing"
    return None


def simulate_combination(
    panel: pl.DataFrame,
    candidates: pl.DataFrame,
    config: MatcherConfig,
    exit_rule: Literal["structure_2r", "atr_trailing"],
) -> CombinationResult:
    if exit_rule not in EXIT_RULES:
        raise ValueError("不支持的退出规则")
    required = {"symbol", "date", "open", "high", "low", "close", "volume", "atr_14"}
    if not required.issubset(panel.columns):
        missing = ", ".join(sorted(required - set(panel.columns)))
        raise ValueError(f"专用撮合行情缺少字段: {missing}")
    if candidates.is_empty():
        return CombinationResult([], [], {}, _execution_counts(), [])

    bars = panel.sort(["date", "symbol"])
    by_key = {(row["symbol"], row["date"]): row for row in bars.iter_rows(named=True)}
    next_date: dict[tuple[str, date], date] = {}
    for symbol_frame in bars.sort(["symbol", "date"]).partition_by("symbol", maintain_order=True):
        symbol_rows = list(symbol_frame.iter_rows(named=True))
        for current, following in zip(symbol_rows, symbol_rows[1:]):
            next_date[(current["symbol"], current["date"])] = following["date"]

    scheduled_entries: dict[date, list[dict]] = defaultdict(list)
    for candidate in candidates.iter_rows(named=True):
        following = next_date.get((candidate["symbol"], candidate["signal_date"]))
        if following is not None:
            scheduled_entries[following].append(candidate)

    positions: dict[str, OpenPosition] = {}
    trades: list[FibonacciTrade] = []
    costs: Counter[str] = Counter()
    execution = _execution_counts()
    cash = float(config.initial_capital)
    equity_curve: list[dict] = []
    dates = bars.get_column("date").unique().sort().to_list()
    bars_by_date: dict[date, list[dict]] = defaultdict(list)
    for row in bars.iter_rows(named=True):
        bars_by_date[row["date"]].append(row)

    for trading_date in dates:
        day_rows = {row["symbol"]: row for row in bars_by_date[trading_date]}
        for symbol, position in list(positions.items()):
            row = day_rows.get(symbol)
            if row is None:
                continue
            if position.pending_exit_reason is None or position.entry_date == trading_date:
                continue
            if not _can_trade(row, "sell"):
                execution[_blocked_reason(row, "sell")] += 1
                position.blocked_exit_days += 1
                continue
            exit_price = float(row["open"])
            sell_value = exit_price * position.shares
            sell_costs = config.leg_costs(sell_value, "sell")
            costs.update(sell_costs)
            cash += sell_value - sell_costs["total"]
            gross_pnl = (exit_price - position.entry_price) * position.shares
            net_pnl = gross_pnl - position.entry_cost - sell_costs["total"]
            trades.append(
                FibonacciTrade(
                    symbol=symbol,
                    industry_code=position.industry_code,
                    entry_date=position.entry_date,
                    exit_date=trading_date,
                    entry_price=position.entry_price,
                    exit_price=exit_price,
                    shares=position.shares,
                    exit_reason=position.pending_exit_reason,
                    exit_signal_date=position.exit_signal_date or trading_date,
                    blocked_exit_days=position.blocked_exit_days,
                    risk_r=position.risk_r,
                    target_price=position.target_price,
                    initial_stop=position.initial_stop,
                    duration=position.holding_days + 1,
                    mae_pct=position.mae_pct,
                    mfe_pct=position.mfe_pct,
                    net_pnl=net_pnl,
                )
            )
            del positions[symbol]

        for candidate in scheduled_entries.get(trading_date, []):
            symbol = candidate["symbol"]
            row = day_rows.get(symbol)
            if row is None or symbol in positions:
                continue
            if not _can_trade(row, "buy"):
                execution[_blocked_reason(row, "buy")] += 1
                continue
            slots = max(config.max_positions - len(positions), 1)
            price = float(row["open"])
            shares = floor((cash / slots) / price / config.lot_size) * config.lot_size
            while shares > 0:
                buy_costs = config.leg_costs(price * shares, "buy")
                if price * shares + buy_costs["total"] <= cash:
                    break
                shares -= config.lot_size
            if shares <= 0:
                execution["buy_cash"] += 1
                continue
            buy_value = price * shares
            costs.update(buy_costs)
            cash -= buy_value + buy_costs["total"]
            risk_r = price - float(candidate["swing_low"])
            if risk_r <= 0:
                execution["buy_invalid_risk"] += 1
                cash += buy_value + buy_costs["total"]
                continue
            positions[symbol] = OpenPosition(
                symbol=symbol,
                industry_code=str(candidate["industry_code"]),
                entry_date=trading_date,
                entry_price=price,
                shares=shares,
                swing_low=float(candidate["swing_low"]),
                entry_atr=float(candidate["atr_14"]),
                highest_close=max(price, float(row["close"])),
                risk_r=risk_r,
                target_price=price + 2.0 * risk_r,
                initial_stop=price - 2.0 * float(candidate["atr_14"]),
                entry_cost=buy_costs["total"],
            )

        market_value = 0.0
        for symbol, position in positions.items():
            row = day_rows.get(symbol)
            if row is None:
                continue
            close = float(row["close"])
            position.mae_pct = min(position.mae_pct, float(row["low"]) / position.entry_price - 1)
            position.mfe_pct = max(position.mfe_pct, float(row["high"]) / position.entry_price - 1)
            if position.entry_date != trading_date:
                position.holding_days += 1
                position.highest_close = max(position.highest_close, close)
                reason = close_exit_reason(position, close, float(row["atr_14"]), exit_rule)
                if reason is None and position.holding_days >= 60:
                    reason = "max_hold"
                if reason is not None:
                    position.pending_exit_reason = reason
                    position.exit_signal_date = trading_date
            market_value += close * position.shares
        equity_curve.append({"date": trading_date, "equity": cash + market_value})

    contribution: Counter[str] = Counter()
    for trade in trades:
        contribution[trade.industry_code] += trade.net_pnl
    return CombinationResult(
        trades=trades,
        equity_curve=equity_curve,
        costs=dict(costs),
        execution=execution,
        industry_contribution=[
            {"industry_code": industry, "net_pnl": value}
            for industry, value in sorted(contribution.items())
        ],
    )


def run_fibonacci_walkforward(
    plan,
    panel: pl.DataFrame,
    snapshot,
    config: MatcherConfig,
) -> dict:
    required = {"symbol", "date", "open", "high", "low", "close", "volume", "atr_14", "signal_limit_up", "signal_limit_down"}
    if not required.issubset(panel.columns) or panel.filter(pl.any_horizontal([pl.col(column).is_null() for column in required - {"signal_limit_up", "signal_limit_down"}])).height:
        raise FibonacciDataError("行情缺少 OHLCV、ATR(14) 或可成交性字段")
    dates = panel.get_column("date").unique().sort().to_list()
    snapshot.assert_complete(dates)
    membership = _membership_frame(panel, snapshot)
    development_dates = [item for item in dates if item < plan.period.final_holdout_start]
    if not development_dates or plan.period.final_holdout_start not in dates:
        raise FibonacciDataError("最终保留区间日期不完整")
    folds = _fold_ranges(development_dates, plan.walkforward.train_days, plan.walkforward.test_days, plan.walkforward.step_days)
    matrix = []
    for entry_variant, exit_rule in fixed_combinations():
        combination = {"entry_variant": entry_variant, "exit_rule": exit_rule, "folds": []}
        for index, train_dates, test_dates in folds:
            train_result = _run_window(panel, membership, entry_variant, exit_rule, config, train_dates)
            test_result = _run_window(panel, membership, entry_variant, exit_rule, config, test_dates)
            combination["folds"].append(
                {"index": index, "train": {"stats": _result_stats(train_result)}, "oos": {"stats": _result_stats(test_result)}}
            )
        holdout_dates = [item for item in dates if item >= plan.period.final_holdout_start]
        holdout = _run_window(panel, membership, entry_variant, exit_rule, config, holdout_dates)
        combination["final_holdout"] = {"stats": _result_stats(holdout)}
        matrix.append(combination)
    return {
        "matrix_version": "fibonacci_structure_v1",
        "combinations": matrix,
        "data_quality": {
            "membership_complete": True,
            "industry_complete": membership.filter(pl.col("industry_code").is_null() | pl.col("industry_code").eq("")).is_empty(),
            "tradability_complete": True,
            "fingerprints_complete": True,
            "stale": False,
        },
    }


def _membership_frame(panel: pl.DataFrame, snapshot) -> pl.DataFrame:
    keyed = panel.select("symbol", "date").with_row_index("_row_id").join(
        snapshot.rows.select("symbol", "effective_from", "effective_to", "industry_code"), on="symbol", how="left"
    )
    return (
        keyed.filter((pl.col("date") >= pl.col("effective_from")) & (pl.col("date") <= pl.col("effective_to")))
        .select("_row_id", "industry_code")
        .with_columns(pl.lit(True).alias("is_member"))
        .join(panel.select("symbol", "date").with_row_index("_row_id"), on="_row_id", how="right")
        .select("symbol", "date", "is_member", "industry_code")
        .with_columns(pl.col("is_member").fill_null(False))
    )


def _fold_ranges(dates: list[date], train_days: int, test_days: int, step_days: int):
    ranges = []
    cursor = train_days
    index = 0
    while cursor + test_days <= len(dates):
        ranges.append((index, dates[cursor - train_days:cursor], dates[cursor:cursor + test_days]))
        cursor += step_days
        index += 1
    return ranges


def _run_window(panel, membership, entry_variant, exit_rule, config, dates):
    window = panel.filter(pl.col("date").is_in(dates))
    window_membership = membership.filter(pl.col("date").is_in(dates))
    if entry_variant == "structure_baseline":
        candidates = build_candidates(window, ratio=0.5, membership=window_membership).with_columns(
            pl.lit("structure_baseline").alias("entry_variant")
        )
    else:
        candidates = build_candidates(
            window,
            ratio=float(entry_variant.removeprefix("fib_")),
            membership=window_membership,
        )
    return simulate_combination(window, candidates, config, exit_rule)


def _result_stats(result: CombinationResult) -> dict:
    net_values = [trade.net_pnl for trade in result.trades]
    equity = [row["equity"] for row in result.equity_curve]
    peak = equity[0] if equity else 0.0
    drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        if peak:
            drawdown = max(drawdown, (peak - value) / peak)
    return {
        "n_trades": len(result.trades),
        "net_expectancy": sum(net_values) / len(net_values) if net_values else 0.0,
        "max_drawdown": drawdown,
        "costs": result.costs,
        "execution": result.execution,
        "industry_contribution": result.industry_contribution,
        "year_contribution": [],
    }


def _execution_counts() -> dict[str, int]:
    return {
        "buy_invalid_price": 0,
        "buy_suspended": 0,
        "buy_limit_up": 0,
        "buy_cash": 0,
        "buy_invalid_risk": 0,
        "sell_invalid_price": 0,
        "sell_suspended": 0,
        "sell_limit_down": 0,
    }


def _can_trade(row: dict, side: str) -> bool:
    prices = [row.get(name) for name in ("open", "high", "low", "close")]
    if any(value is None or float(value) <= 0 for value in prices) or float(row.get("volume") or 0) <= 0:
        return False
    if max(prices) - min(prices) <= max(abs(float(row["close"])) * 1e-4, 0.01):
        return not bool(row.get("signal_limit_up" if side == "buy" else "signal_limit_down", False))
    return True


def _blocked_reason(row: dict, side: str) -> str:
    prices = [row.get(name) for name in ("open", "high", "low", "close")]
    if any(value is None or float(value) <= 0 for value in prices):
        return f"{side}_invalid_price"
    if float(row.get("volume") or 0) <= 0:
        return f"{side}_suspended"
    return f"{side}_limit_{'up' if side == 'buy' else 'down'}"


def confirmed_fractals(
    frame: pl.DataFrame,
    *,
    left: int = 3,
    right: int = 3,
) -> pl.DataFrame:
    required = {"symbol", "date", "high", "low"}
    if not required.issubset(frame.columns):
        missing = ", ".join(sorted(required - set(frame.columns)))
        raise ValueError(f"分型行情缺少字段: {missing}")
    if left <= 0 or right <= 0:
        raise ValueError("分型左右窗口必须为正整数")

    rows: list[dict] = []
    for symbol_frame in frame.sort(["symbol", "date"]).partition_by("symbol", maintain_order=True):
        values = list(symbol_frame.iter_rows(named=True))
        for index in range(left, len(values) - right):
            current = values[index]
            before = values[index - left:index]
            after = values[index + 1:index + right + 1]
            if all(current["high"] > row["high"] for row in before + after):
                rows.append(
                    {
                        "symbol": current["symbol"],
                        "pivot_date": current["date"],
                        "confirmed_date": values[index + right]["date"],
                        "fractal_type": "high",
                        "price": float(current["high"]),
                    }
                )
            if all(current["low"] < row["low"] for row in before + after):
                rows.append(
                    {
                        "symbol": current["symbol"],
                        "pivot_date": current["date"],
                        "confirmed_date": values[index + right]["date"],
                        "fractal_type": "low",
                        "price": float(current["low"]),
                    }
                )
    return pl.DataFrame(
        rows,
        schema={
            "symbol": pl.Utf8,
            "pivot_date": pl.Date,
            "confirmed_date": pl.Date,
            "fractal_type": pl.Utf8,
            "price": pl.Float64,
        },
    ).sort(["symbol", "confirmed_date", "fractal_type"])


def build_candidates(
    frame: pl.DataFrame,
    *,
    ratio: float,
    membership: pl.DataFrame,
) -> pl.DataFrame:
    if ratio not in {0.5, 0.705, 0.79}:
        raise ValueError("黄金分割比例只能是 0.5、0.705 或 0.79")
    required = {"symbol", "date", "high", "low", "close", "atr_14"}
    if not required.issubset(frame.columns):
        missing = ", ".join(sorted(required - set(frame.columns)))
        raise ValueError(f"候选行情缺少字段: {missing}")
    membership_required = {"symbol", "date", "is_member", "industry_code"}
    if not membership_required.issubset(membership.columns):
        missing = ", ".join(sorted(membership_required - set(membership.columns)))
        raise ValueError(f"点时成分缺少字段: {missing}")

    panel = frame.join(
        membership.select("symbol", "date", "is_member", "industry_code"),
        on=["symbol", "date"],
        how="left",
    ).sort(["symbol", "date"])
    events_by_symbol: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for event in confirmed_fractals(panel).iter_rows(named=True):
        events_by_symbol[event["symbol"]][event["confirmed_date"]].append(event)

    candidates: list[dict] = []
    for symbol_frame in panel.partition_by("symbol", maintain_order=True):
        highs: list[dict] = []
        lows: list[dict] = []
        swing: dict | None = None
        emitted: set[str] = set()
        last_fractal_type: str | None = None
        for bar in symbol_frame.iter_rows(named=True):
            for event in events_by_symbol[bar["symbol"]][bar["date"]]:
                points = highs if event["fractal_type"] == "high" else lows
                if points and last_fractal_type == event["fractal_type"]:
                    better = event["price"] > points[-1]["price"] if event["fractal_type"] == "high" else event["price"] < points[-1]["price"]
                    if better:
                        points[-1] = event
                else:
                    points.append(event)
                last_fractal_type = event["fractal_type"]
                if event["fractal_type"] != "high" or len(highs) < 2 or len(lows) < 2:
                    continue
                prior_high, latest_high = highs[-2:]
                prior_low, latest_low = lows[-2:]
                if (
                    latest_high["price"] > prior_high["price"]
                    and latest_low["price"] > prior_low["price"]
                    and prior_low["pivot_date"] < prior_high["pivot_date"] < latest_low["pivot_date"] < latest_high["pivot_date"]
                ):
                    swing = {
                        "id": f"{bar['symbol']}:{latest_low['pivot_date']}:{latest_high['pivot_date']}",
                        "low": latest_low,
                        "high": latest_high,
                    }
            if swing is None or bar["date"] <= swing["high"]["confirmed_date"]:
                continue
            if not bar["is_member"] or bar["industry_code"] is None:
                continue
            level = swing["high"]["price"] - ratio * (
                swing["high"]["price"] - swing["low"]["price"]
            )
            if not (bar["low"] <= level <= bar["high"] and bar["close"] > swing["low"]["price"]):
                continue
            key = f"{swing['id']}:fib_{ratio:g}"
            if key in emitted:
                continue
            emitted.add(key)
            candidates.append(
                {
                    "symbol": bar["symbol"],
                    "signal_date": bar["date"],
                    "entry_variant": f"fib_{ratio:g}",
                    "ratio": ratio,
                    "swing_id": swing["id"],
                    "swing_low": swing["low"]["price"],
                    "swing_high": swing["high"]["price"],
                    "swing_low_date": swing["low"]["pivot_date"],
                    "swing_high_date": swing["high"]["pivot_date"],
                    "swing_high_confirmed_date": swing["high"]["confirmed_date"],
                    "atr_14": float(bar["atr_14"]),
                    "industry_code": bar["industry_code"],
                }
            )
    return pl.DataFrame(candidates, schema=CANDIDATE_COLUMNS).sort(["symbol", "signal_date"])
