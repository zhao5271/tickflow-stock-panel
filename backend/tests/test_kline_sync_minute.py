from datetime import datetime, timezone

import polars as pl

from app.services.kline_sync import _normalize_minute


def test_normalize_minute_converts_epoch_to_beijing_wall_clock() -> None:
    timestamp = int(datetime(2026, 7, 10, 1, 55, tzinfo=timezone.utc).timestamp() * 1000)
    raw = pl.DataFrame(
        {
            "timestamp": [timestamp],
            "symbol": ["000001.SZ"],
            "open": [10.0],
            "high": [10.1],
            "low": [9.9],
            "close": [10.0],
            "volume": [100.0],
            "amount": [1000.0],
        }
    )

    normalized = _normalize_minute(raw)

    assert normalized["datetime"].item() == datetime(2026, 7, 10, 9, 55)
    assert normalized.schema["datetime"] == pl.Datetime("us")


def test_normalize_minute_keeps_local_trade_time() -> None:
    local_time = datetime(2026, 7, 10, 14, 35)
    raw = pl.DataFrame(
        {
            "trade_time": [local_time],
            "symbol": ["000001.SZ"],
            "close": [10.0],
        }
    )

    normalized = _normalize_minute(raw)

    assert normalized["datetime"].item() == local_time
