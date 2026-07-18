"""Baostock long-history 5-minute data provider."""
from __future__ import annotations

import io
import logging
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import polars as pl

logger = logging.getLogger(__name__)

_FIELDS = "date,time,code,open,high,low,close,volume,amount,adjustflag"
_CANONICAL = [
    "symbol",
    "datetime",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
]


def availability() -> tuple[bool, str]:
    try:
        import baostock  # noqa: F401
    except ImportError:
        return False, "未安装 baostock"
    return True, "ok"


@dataclass
class _BaostockConfig:
    name: str = "baostock"
    display_name: str = "Baostock（长期 5 分钟研究数据）"
    datasets: dict = field(default_factory=lambda: {"minute": None})
    path: None = None
    builtin: bool = True


class BaostockProvider:
    name = "baostock"
    builtin = True
    replace_existing_minute = True

    def __init__(self) -> None:
        self.config = _BaostockConfig()

    def close(self) -> None:
        pass

    def get_minute(
        self,
        symbols: list[str],
        start_time: datetime | None,
        end_time: datetime | None,
        asset_type: str = "stock",
        on_chunk_done=None,
    ) -> pl.DataFrame:
        if not symbols or asset_type != "stock":
            return pl.DataFrame()

        import baostock as bs

        start = (start_time or datetime.now() - timedelta(days=30)).date().isoformat()
        end = (end_time or datetime.now()).date().isoformat()
        rows: list[dict] = []
        with redirect_stdout(io.StringIO()):
            login = bs.login()
        if login.error_code != "0":
            logger.warning("baostock login failed: %s", login.error_msg)
            return pl.DataFrame()

        try:
            for index, symbol in enumerate(symbols):
                result = bs.query_history_k_data_plus(
                    _baostock_symbol(symbol),
                    _FIELDS,
                    start_date=start,
                    end_date=end,
                    frequency="5",
                    adjustflag="2",
                )
                if result.error_code != "0":
                    logger.warning(
                        "baostock minute failed for %s: %s",
                        symbol,
                        result.error_msg,
                    )
                else:
                    while result.next():
                        values = dict(zip(result.fields, result.get_row_data()))
                        row = _normalize_row(symbol, values)
                        if row is not None:
                            rows.append(row)
                    if result.error_code != "0" or _pagination_incomplete(result):
                        raise RuntimeError(
                            f"baostock minute pagination failed for {symbol}: "
                            f"{result.error_msg or 'connection closed before final page'}"
                        )
                if on_chunk_done:
                    on_chunk_done(index + 1, len(symbols), f"{start}~{end}")
        finally:
            with redirect_stdout(io.StringIO()):
                bs.logout()

        if not rows:
            return pl.DataFrame()
        return (
            pl.DataFrame(rows)
            .select(_CANONICAL)
            .unique(subset=["symbol", "datetime"], keep="last")
            .sort(["symbol", "datetime"])
        )

    def test_dataset(self, dataset: str, symbols: list[str] | None = None) -> dict:
        if dataset != "minute":
            raise ValueError(f"baostock 不支持数据集: {dataset}")
        end = datetime.now()
        frame = self.get_minute(
            symbols or ["600519.SH"],
            start_time=end - timedelta(days=7),
            end_time=end,
        )
        return {
            "provider": self.name,
            "dataset": dataset,
            "rows": frame.height,
            "columns": frame.columns,
            "preview": frame.head(5).to_dicts() if not frame.is_empty() else [],
        }


def _pagination_incomplete(result) -> bool:
    """Detect Baostock silently stopping after a fully consumed data page."""
    try:
        page_size = int(result.per_page_count)
        row_count = len(result.data)
        consumed = int(result.cur_row_num)
    except (AttributeError, TypeError, ValueError):
        return False
    return page_size > 0 and row_count == page_size and consumed >= row_count


def _baostock_symbol(symbol: str) -> str:
    code, market = symbol.upper().split(".", 1)
    if market not in {"SH", "SZ", "BJ"} or not code.isdigit():
        raise ValueError(f"不支持的 A 股代码: {symbol}")
    return f"{market.lower()}.{code}"


def _normalize_row(symbol: str, values: dict[str, str]) -> dict | None:
    raw_time = values.get("time", "")
    try:
        timestamp = datetime.strptime(raw_time[:14], "%Y%m%d%H%M%S")
        prices = {
            key: float(values[key])
            for key in ("open", "high", "low", "close", "volume", "amount")
        }
    except (KeyError, TypeError, ValueError):
        return None
    prices["volume"] /= 100.0  # 面板统一使用“手”，Baostock 返回“股”。
    return {"symbol": symbol, "datetime": timestamp, **prices}
