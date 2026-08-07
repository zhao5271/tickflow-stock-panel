from __future__ import annotations

from datetime import date, datetime

import polars as pl
import pytest

from app.research.all_a_universe_builder import BuildError, build_all_a_universe


def _listing() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000002.SZ"],
            "listing_date": [date(2020, 1, 1), date(2024, 6, 1)],
            "industry_code": ["BANK", "REALTY"],
            "industry_name": ["银行", "房地产"],
            "source_url": ["https://example.test/listing"] * 2,
            "published_at": [datetime(2020, 1, 1), datetime(2024, 6, 1)],
        }
    )


def _delisting() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000002.SZ"],
            "delisting_date": [None, None],
            "source_url": ["https://example.test/delisting"] * 2,
            "checked_at": [datetime(2025, 1, 31)] * 2,
        }
    )


def _st() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000001.SZ"],
            "effective_from": [date(2025, 1, 1), date(2025, 1, 5)],
            "effective_to": [date(2025, 1, 4), date(2025, 1, 10)],
            "is_st": [False, True],
            "source_url": ["https://example.test/st"] * 2,
            "published_at": [datetime(2024, 12, 31), datetime(2025, 1, 4)],
        }
    )


def _financial() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["000001.SZ"],
            "effective_from": [date(2025, 1, 1)],
            "effective_to": [date(2025, 1, 10)],
            "qualified": [True],
            "source_url": ["https://example.test/financial"],
            "published_at": [datetime(2024, 12, 31)],
        }
    )


def test_builder_intersects_listing_st_and_financial_eligibility():
    rows = build_all_a_universe(
        _listing(),
        _delisting(),
        _st(),
        _financial(),
        start=date(2025, 1, 1),
        end=date(2025, 1, 10),
        fetched_at=datetime(2025, 1, 31),
    )

    assert rows.select("symbol").unique().to_series().to_list() == ["000001.SZ"]
    assert rows.select("effective_from", "effective_to").rows() == [
        (date(2025, 1, 1), date(2025, 1, 4)),
    ]
    assert rows.get_column("financial_qualified").to_list() == [True]
    assert rows.get_column("expected_universe_size").to_list() == [1]


def test_builder_rejects_missing_st_coverage():
    st = _st().head(1)

    with pytest.raises(BuildError, match="ST 覆盖缺失"):
        build_all_a_universe(
            _listing(),
            _delisting(),
            st,
            _financial(),
            start=date(2025, 1, 1),
            end=date(2025, 1, 10),
            fetched_at=datetime(2025, 1, 31),
        )
