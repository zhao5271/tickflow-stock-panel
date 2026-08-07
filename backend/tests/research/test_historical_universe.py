from __future__ import annotations

from datetime import date, datetime

import polars as pl
import pytest

from app.backtest.strategy import StrategyBacktestConfig, StrategyBacktestService
from app.research.historical_universe import (
    HistoricalUniverseError,
    HistoricalUniverseStore,
)


DATASET_ID = "csi300-point-in-time-v1"
INDEX_CODE = "000300.SH"
ALL_A_DATASET_ID = "all-a-pit-v1"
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


def _all_a_frame() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["000001.SZ"],
            "effective_from": [START],
            "effective_to": [END],
            "expected_universe_size": [1],
            "industry_code": ["BANK"],
            "industry_name": ["银行"],
            "listing_source_url": ["https://example.test/listing"],
            "listing_published_at": [datetime(2015, 1, 1)],
            "delisting_source_url": ["https://example.test/delisting"],
            "delisting_checked_at": [datetime(2026, 1, 1)],
            "st_source_url": ["https://example.test/st"],
            "st_published_at": [datetime(2015, 1, 1)],
            "financial_source_url": ["https://example.test/financial"],
            "financial_published_at": [datetime(2015, 1, 1)],
            "financial_qualified": [True],
            "fetched_at": [datetime(2015, 1, 2)],
            "validation_status": ["validated"],
        }
    )


def _write_all_a_dataset(root, frame: pl.DataFrame) -> None:
    path = root / "research_universes" / f"{ALL_A_DATASET_ID}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path)


def _all_a_snapshot(root):
    _write_all_a_dataset(root, _all_a_frame())
    return _store(root).load_all_a(ALL_A_DATASET_ID, START, END)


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


def test_all_a_store_rejects_missing_financial_disclosure_provenance(tmp_path):
    _write_all_a_dataset(tmp_path, _all_a_frame().drop("financial_published_at"))

    with pytest.raises(HistoricalUniverseError, match="financial_published_at"):
        _store(tmp_path).load_all_a(ALL_A_DATASET_ID, START, END)


def test_all_a_store_rejects_unqualified_financial_rows(tmp_path):
    _write_all_a_dataset(
        tmp_path,
        _all_a_frame().with_columns(pl.lit(False).alias("financial_qualified")),
    )

    with pytest.raises(HistoricalUniverseError, match="financial_qualified"):
        _store(tmp_path).load_all_a(ALL_A_DATASET_ID, START, END)


def test_all_a_membership_mask_only_uses_eligible_dates(tmp_path):
    snapshot = _all_a_snapshot(tmp_path)
    panel = pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000001.SZ"],
            "date": [date(2014, 12, 31), START],
        }
    )

    assert snapshot.membership_mask(panel).to_list() == [False, True]


def test_all_a_entry_mask_uses_only_the_validated_dataset(tmp_path):
    _all_a_snapshot(tmp_path)
    config = StrategyBacktestConfig(
        strategy_id="quality_upstream_pullback",
        symbols=["000001.SZ"],
        start=START,
        end=END,
        eligibility_data_dir=str(tmp_path),
        eligibility_dataset_id=ALL_A_DATASET_ID,
    )
    panel = pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000001.SZ"],
            "date": [date(2014, 12, 31), START],
        }
    )

    mask = StrategyBacktestService(None, None)._all_a_entry_mask(panel, config)

    assert mask.to_list() == [False, True]
