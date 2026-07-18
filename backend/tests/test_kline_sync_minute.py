from datetime import date, datetime, timezone

import polars as pl

from app.services.kline_sync import (
    _normalize_minute,
    replace_minute_partition_symbols,
    sync_minute_batch,
)
from app.tickflow.repository import DataStore, KlineRepository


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


def test_custom_minute_provider_flushes_to_segment_callback(monkeypatch) -> None:
    frame = pl.DataFrame(
        {
            "symbol": ["600105.SH"],
            "datetime": [datetime(2024, 1, 2, 14, 35)],
            "open": [10.0],
            "high": [10.1],
            "low": [9.9],
            "close": [10.0],
            "volume": [100.0],
            "amount": [1000.0],
        }
    )

    class Provider:
        def get_minute(self, symbols, start_time, end_time, on_chunk_done=None):
            del symbols, start_time, end_time, on_chunk_done
            return frame

    from app.data_providers import custom as custom_sources
    from app.services import preferences

    monkeypatch.setattr(preferences, "get_minute_data_provider", lambda: "test")
    monkeypatch.setattr(custom_sources, "provider_has_dataset", lambda *args: True)
    monkeypatch.setattr(custom_sources, "get_provider", lambda name: Provider())
    persisted: list[pl.DataFrame] = []

    result = sync_minute_batch(
        ["600105.SH"],
        start_time=datetime(2024, 1, 2),
        end_time=datetime(2024, 1, 3),
        on_segment=persisted.append,
    )

    assert result.is_empty()
    assert len(persisted) == 1
    assert persisted[0].equals(frame)


def test_replace_minute_partition_removes_old_frequency_for_symbols(tmp_path) -> None:
    minute_dir = tmp_path / "kline_minute"
    partition = minute_dir / "date=2024-01-02" / "part.parquet"
    partition.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": ["600105.SH", "600105.SH", "000001.SZ"],
            "datetime": [
                datetime(2024, 1, 2, 14, 31),
                datetime(2024, 1, 2, 14, 35),
                datetime(2024, 1, 2, 14, 31),
            ],
            "close": [8.0, 8.1, 10.0],
        }
    ).write_parquet(partition)
    incoming = pl.DataFrame(
        {
            "symbol": ["600105.SH"],
            "datetime": [datetime(2024, 1, 2, 14, 35)],
            "close": [8.2],
        }
    )

    written = replace_minute_partition_symbols(incoming, minute_dir)
    stored = pl.read_parquet(partition).sort(["symbol", "datetime"])

    assert written == 1
    assert stored.filter(pl.col("symbol") == "600105.SH").height == 1
    assert stored.filter(pl.col("symbol") == "600105.SH")["close"].item() == 8.2
    assert stored.filter(pl.col("symbol") == "000001.SZ").height == 1


def test_get_minute_by_dates_reads_all_partition_parquet_files(tmp_path) -> None:
    partition = tmp_path / "kline_minute" / "date=2024-01-02"
    partition.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": ["600105.SH"],
            "datetime": [datetime(2024, 1, 2, 14, 35)],
            "open": [8.0],
            "high": [8.1],
            "low": [7.9],
            "close": [8.05],
            "volume": [100.0],
            "amount": [80500.0],
        }
    ).write_parquet(partition / "baostock_midcap.parquet")
    repo = KlineRepository(DataStore(tmp_path))

    result = repo.get_minute_by_dates(["600105.SH"], [date(2024, 1, 2)])

    assert result.height == 1
    assert result["symbol"].item() == "600105.SH"
