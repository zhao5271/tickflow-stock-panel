"""Import plan-scoped Baostock 5-minute history into panel storage."""
from __future__ import annotations

import argparse
import json
import os
import signal
import time
from datetime import datetime
from pathlib import Path

import polars as pl

from app.plugins.baostock.provider import BaostockProvider


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "data",
    )
    args = parser.parse_args()

    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    symbols = plan["universe"]["symbols"]
    start = datetime.fromisoformat(plan["period"]["start"])
    end = datetime.fromisoformat(f"{plan['period']['end']}T23:59:59")
    minute_dir = args.data_dir / "kline_minute"
    minute_dir.mkdir(parents=True, exist_ok=True)
    progress_path = minute_dir / "_baostock_sync_progress.json"
    progress_state = _load_progress(progress_path, plan)
    completed: dict[str, int] = progress_state["completed"]
    provider = BaostockProvider()
    remaining = [symbol for symbol in symbols if symbol not in completed]
    for chunk in _chunks(remaining, 10):
        frame = _fetch_with_retry(
            provider, chunk, start, end, attempts=1, timeout_seconds=60
        )
        if frame.is_empty() and len(chunk) > 1:
            for symbol in chunk:
                single = _fetch_with_retry(
                    provider, [symbol], start, end, timeout_seconds=60
                )
                _persist_batch(single, [symbol], minute_dir, completed)
        else:
            _persist_batch(frame, chunk, minute_dir, completed)
        progress_path.write_text(
            json.dumps(progress_state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"[{len(completed)}/{len(symbols)}] 完成批次 {','.join(chunk)}",
            flush=True,
        )
    failures = sorted(set(symbols) - set(completed))
    if failures or len(completed) != len(symbols):
        raise SystemExit(f"分钟同步未完成: {failures}")

    written = sum(completed.values())
    source_metadata = {
        "provider": "baostock",
        "frequency": "5m",
        "adjust": "forward",
        "symbols": symbols,
        "start": plan["period"]["start"],
        "end": plan["period"]["end"],
        "rows": written,
        "imported_at": datetime.now().astimezone().isoformat(),
    }
    (minute_dir / "_source.json").write_text(
        json.dumps(source_metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "provider": "baostock",
                "frequency": source_metadata["frequency"],
                "adjust": source_metadata["adjust"],
                "symbols": len(symbols),
                "rows": written,
                "earliest": f"{plan['period']['start']} 09:35:00",
                "latest": f"{plan['period']['end']} 15:00:00",
                "minute_dir": str(minute_dir),
            },
            ensure_ascii=False,
        )
    )


def _fetch_with_retry(
    provider: BaostockProvider,
    symbols: list[str],
    start: datetime,
    end: datetime,
    attempts: int = 3,
    timeout_seconds: int = 180,
) -> pl.DataFrame:
    label = ",".join(symbols)

    def timeout_handler(signum, frame):  # noqa: ARG001
        raise TimeoutError(f"{label} 查询超时")

    previous = signal.signal(signal.SIGALRM, timeout_handler)
    try:
        for attempt in range(1, attempts + 1):
            try:
                signal.alarm(timeout_seconds)
                return provider.get_minute(symbols, start_time=start, end_time=end)
            except (OSError, RuntimeError, TimeoutError) as exc:
                print(f"{label} 第 {attempt}/{attempts} 次失败: {exc}", flush=True)
                if attempt < attempts:
                    time.sleep(2)
            finally:
                signal.alarm(0)
    finally:
        signal.signal(signal.SIGALRM, previous)
    return pl.DataFrame()


def _persist_batch(
    frame: pl.DataFrame,
    symbols: list[str],
    minute_dir: Path,
    completed: dict[str, int],
) -> None:
    if frame.is_empty():
        return
    _write_source_partitions(frame, minute_dir)
    counts = frame.group_by("symbol").len()
    count_map = dict(zip(counts["symbol"].to_list(), counts["len"].to_list()))
    for symbol in symbols:
        rows = int(count_map.get(symbol, 0))
        if rows > 0:
            completed[symbol] = rows


def _chunks(values: list[str], size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def _write_source_partitions(frame: pl.DataFrame, minute_dir: Path) -> None:
    dated = frame.with_columns(pl.col("datetime").dt.date().alias("_trade_date"))
    for day_frame in dated.partition_by("_trade_date"):
        trade_date = day_frame["_trade_date"][0]
        incoming = day_frame.drop("_trade_date")
        out = minute_dir / f"date={trade_date}" / "baostock_midcap.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():
            existing = pl.read_parquet(out)
            incoming = pl.concat([existing, incoming], how="diagonal_relaxed")
        incoming = incoming.unique(subset=["symbol", "datetime"], keep="last").sort(
            ["symbol", "datetime"]
        )
        tmp = out.with_suffix(".tmp.parquet")
        incoming.write_parquet(tmp, compression="zstd")
        os.replace(tmp, out)


def _load_progress(path: Path, plan: dict) -> dict:
    identity = {
        "strategy_id": plan["strategy_id"],
        "start": plan["period"]["start"],
        "end": plan["period"]["end"],
        "symbols": plan["universe"]["symbols"],
    }
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
            if current.get("identity") == identity:
                return current
        except (OSError, ValueError):
            pass
    return {"identity": identity, "completed": {}}


if __name__ == "__main__":
    main()
