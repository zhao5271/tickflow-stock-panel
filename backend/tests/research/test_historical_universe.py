from __future__ import annotations

from datetime import date, datetime

import polars as pl
import pytest

from app.research.historical_universe import (
    HistoricalUniverseError,
    HistoricalUniverseStore,
)


DATASET_ID = "csi300-point-in-time-v1"
INDEX_CODE = "000300.SH"
START = date(2015, 1, 1)
END = date(2025, 12, 31)


def _membership_frame() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "index_code": [INDEX_CODE, INDEX_CODE, INDEX_CODE],
            "symbol": ["600000.SH", "000001.SZ", "000002.SZ"],
            "effective_from": [START, date(2021, 1, 1), START],
            "effective_to": [date(2020, 12, 31), END, END],
            "industry_code": ["BANK", "BANK", "BANK"],
            "industry_name": ["银行", "银行", "银行"],
            "source_url": [
                "https://example.test/a",
                "https://example.test/b",
                "https://example.test/c",
            ],
            "source_published_at": [
                datetime(2015, 1, 1),
                datetime(2021, 1, 1),
                datetime(2015, 1, 1),
            ],
            "fetched_at": [
                datetime(2015, 1, 2),
                datetime(2021, 1, 2),
                datetime(2015, 1, 2),
            ],
            "validation_status": ["validated", "validated", "validated"],
        }
    )


def _write_dataset(root, frame: pl.DataFrame) -> None:
    path = root / "research_universes" / f"{DATASET_ID}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path)


def _store(root) -> HistoricalUniverseStore:
    return HistoricalUniverseStore(root)


def _snapshot(root):
    _write_dataset(root, _membership_frame())
    return _store(root).load(DATASET_ID, INDEX_CODE, START, END)


def test_store_rejects_missing_provenance(tmp_path):
    _write_dataset(tmp_path, _membership_frame().drop("source_url"))

    with pytest.raises(HistoricalUniverseError, match="source_url"):
        _store(tmp_path).load(DATASET_ID, INDEX_CODE, START, END)


def test_store_rejects_gaps_over_requested_trading_dates(tmp_path):
    frame = _membership_frame().filter(pl.col("symbol") != "000001.SZ")
    _write_dataset(tmp_path, frame)
    snapshot = _store(tmp_path).load(DATASET_ID, INDEX_CODE, START, END)

    with pytest.raises(HistoricalUniverseError, match="覆盖不完整"):
        snapshot.assert_complete([date(2020, 12, 31), date(2021, 1, 4)])


def test_membership_mask_uses_effective_dates_without_future_members(tmp_path):
    snapshot = _snapshot(tmp_path)
    panel = pl.DataFrame(
        {
            "symbol": ["600000.SH", "600000.SH", "000001.SZ", "000001.SZ"],
            "date": [
                date(2020, 1, 2),
                date(2021, 1, 4),
                date(2020, 1, 2),
                date(2021, 1, 4),
            ],
        }
    )

    assert snapshot.membership_mask(panel).to_list() == [True, False, False, True]


def test_store_rejects_overlapping_symbol_intervals(tmp_path):
    _write_dataset(tmp_path, pl.concat([_membership_frame(), _membership_frame()]))

    with pytest.raises(HistoricalUniverseError, match="区间重叠"):
        _store(tmp_path).load(DATASET_ID, INDEX_CODE, START, END)


def test_store_rejects_missing_industry_for_formal_validation(tmp_path):
    _write_dataset(
        tmp_path,
        _membership_frame().with_columns(pl.lit("").alias("industry_code")),
    )

    with pytest.raises(HistoricalUniverseError, match="industry_code"):
        _store(tmp_path).load(DATASET_ID, INDEX_CODE, START, END)


def test_fingerprint_is_row_order_independent(tmp_path):
    first = _snapshot(tmp_path / "a")
    _write_dataset(tmp_path / "b", _membership_frame().reverse())
    second = _store(tmp_path / "b").load(DATASET_ID, INDEX_CODE, START, END)

    assert first.fingerprint() == second.fingerprint()
