from datetime import datetime
from types import SimpleNamespace

from app.plugins.baostock.provider import (
    _baostock_symbol,
    _normalize_row,
    _pagination_incomplete,
)


def test_baostock_symbol_conversion() -> None:
    assert _baostock_symbol("600105.SH") == "sh.600105"
    assert _baostock_symbol("002115.SZ") == "sz.002115"


def test_baostock_row_normalization() -> None:
    row = _normalize_row(
        "600105.SH",
        {
            "time": "20240102143500000",
            "open": "8.01",
            "high": "8.05",
            "low": "7.99",
            "close": "8.03",
            "volume": "123400",
            "amount": "990000.5",
        },
    )

    assert row == {
        "symbol": "600105.SH",
        "datetime": datetime(2024, 1, 2, 14, 35),
        "open": 8.01,
        "high": 8.05,
        "low": 7.99,
        "close": 8.03,
        "volume": 1234.0,
        "amount": 990000.5,
    }


def test_baostock_row_rejects_incomplete_values() -> None:
    assert _normalize_row("600105.SH", {"time": "20240102143500000"}) is None


def test_baostock_detects_silent_full_page_disconnect() -> None:
    interrupted = SimpleNamespace(
        per_page_count="1000", data=[None] * 1000, cur_row_num=1000
    )
    completed = SimpleNamespace(
        per_page_count="1000", data=[None] * 848, cur_row_num=848
    )

    assert _pagination_incomplete(interrupted) is True
    assert _pagination_incomplete(completed) is False
