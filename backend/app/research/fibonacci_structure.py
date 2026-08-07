from __future__ import annotations

from collections import defaultdict

import polars as pl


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
