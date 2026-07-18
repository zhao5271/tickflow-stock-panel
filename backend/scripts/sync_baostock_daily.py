"""Import plan-scoped Baostock daily history for research backtests."""
from __future__ import annotations

import argparse
import io
import json
import os
from contextlib import redirect_stdout
from datetime import date, datetime, time, timedelta
from pathlib import Path

import polars as pl


_FIELDS = (
    "date,code,open,high,low,close,preclose,volume,amount,turn,"
    "tradestatus,pctChg,isST"
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "data",
    )
    parser.add_argument("--warmup-days", type=int, default=180)
    args = parser.parse_args()

    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    symbols = plan["universe"]["symbols"]
    formal_start = date.fromisoformat(plan["period"]["start"])
    start = formal_start - timedelta(days=args.warmup_days)
    end = date.fromisoformat(plan["period"]["end"])
    frame = _fetch_daily(symbols, start, end)
    if frame.is_empty():
        raise SystemExit("Baostock 未返回日线数据")

    raw = frame.select(
        "symbol", "date", "open", "high", "low", "close", "volume", "amount", "quote_ts"
    )
    enriched = frame.select(
        "symbol",
        "date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "raw_close",
        "raw_high",
        "raw_low",
        "turnover_rate",
        "consecutive_limit_ups",
        "consecutive_limit_downs",
        "quote_ts",
    )
    raw_rows = _replace_partitions(raw, args.data_dir / "kline_daily", symbols)
    enriched_rows = _replace_partitions(
        enriched, args.data_dir / "kline_daily_enriched", symbols
    )
    metadata = {
        "provider": "baostock",
        "frequency": "1d",
        "adjust": "forward",
        "symbols": symbols,
        "start": start.isoformat(),
        "formal_start": formal_start.isoformat(),
        "end": end.isoformat(),
        "rows": frame.height,
        "imported_at": datetime.now().astimezone().isoformat(),
    }
    (args.data_dir / "kline_daily" / "_source.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                **metadata,
                "raw_rows": raw_rows,
                "enriched_rows": enriched_rows,
                "earliest": str(frame["date"].min()),
                "latest": str(frame["date"].max()),
            },
            ensure_ascii=False,
        )
    )


def _fetch_daily(symbols: list[str], start: date, end: date) -> pl.DataFrame:
    import baostock as bs

    with redirect_stdout(io.StringIO()):
        login = bs.login()
    if login.error_code != "0":
        raise RuntimeError(f"Baostock 登录失败: {login.error_msg}")
    rows: list[dict] = []
    try:
        for index, symbol in enumerate(symbols):
            result = bs.query_history_k_data_plus(
                _baostock_symbol(symbol),
                _FIELDS,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                frequency="d",
                adjustflag="2",
            )
            if result.error_code != "0":
                raise RuntimeError(f"{symbol}: {result.error_msg}")
            while result.next():
                values = dict(zip(result.fields, result.get_row_data()))
                row = _normalize_row(symbol, values)
                if row is not None:
                    rows.append(row)
            print(f"[{index + 1}/{len(symbols)}] {start}~{end}", flush=True)
    finally:
        with redirect_stdout(io.StringIO()):
            bs.logout()
    if not rows:
        return pl.DataFrame()
    return (
        pl.DataFrame(rows)
        .with_columns(
            pl.col("consecutive_limit_ups").cast(pl.UInt32),
            pl.col("consecutive_limit_downs").cast(pl.UInt32),
        )
        .sort(["symbol", "date"])
    )


def _normalize_row(symbol: str, values: dict[str, str]) -> dict | None:
    if values.get("tradestatus") != "1":
        return None
    try:
        trade_date = date.fromisoformat(values["date"])
        numeric = {
            key: float(values[key])
            for key in ("open", "high", "low", "close", "volume", "amount")
        }
        turnover = float(values["turn"])
    except (KeyError, TypeError, ValueError):
        return None
    quote_ts = int(datetime.combine(trade_date, time(15)).timestamp() * 1000)
    numeric["volume"] /= 100.0  # 面板统一使用“手”，Baostock 返回“股”。
    return {
        "symbol": symbol,
        "date": trade_date,
        **numeric,
        "raw_close": numeric["close"],
        "raw_high": numeric["high"],
        "raw_low": numeric["low"],
        "turnover_rate": turnover,
        "consecutive_limit_ups": 0,
        "consecutive_limit_downs": 0,
        "quote_ts": quote_ts,
    }


def _replace_partitions(
    frame: pl.DataFrame, directory: Path, symbols: list[str]
) -> int:
    directory.mkdir(parents=True, exist_ok=True)
    written = 0
    for day_frame in frame.partition_by("date"):
        trade_date = day_frame["date"][0]
        out = directory / f"date={trade_date}" / "part.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        combined = day_frame
        if out.exists():
            existing = pl.read_parquet(out).filter(~pl.col("symbol").is_in(symbols))
            combined = pl.concat([existing, day_frame], how="diagonal_relaxed")
        for column in ("consecutive_limit_ups", "consecutive_limit_downs"):
            if column in combined.columns:
                combined = combined.with_columns(pl.col(column).cast(pl.UInt32))
        combined = combined.unique(subset=["symbol", "date"], keep="last").sort("symbol")
        tmp = out.with_suffix(".tmp.parquet")
        combined.write_parquet(tmp, compression="zstd")
        os.replace(tmp, out)
        written += day_frame.height
    return written


def _baostock_symbol(symbol: str) -> str:
    code, market = symbol.upper().split(".", 1)
    return f"{market.lower()}.{code}"


if __name__ == "__main__":
    main()
