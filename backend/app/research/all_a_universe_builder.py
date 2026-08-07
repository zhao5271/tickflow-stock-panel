from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import polars as pl

from app.research.historical_universe import ALL_A_REQUIRED_COLUMNS


class BuildError(ValueError):
    pass


_LISTING_COLUMNS = (
    "symbol",
    "listing_date",
    "industry_code",
    "industry_name",
    "source_url",
    "published_at",
)
_DELISTING_COLUMNS = ("symbol", "delisting_date", "source_url", "checked_at")
_ST_COLUMNS = (
    "symbol",
    "effective_from",
    "effective_to",
    "is_st",
    "source_url",
    "published_at",
)
_FINANCIAL_COLUMNS = (
    "symbol",
    "effective_from",
    "effective_to",
    "qualified",
    "source_url",
    "published_at",
)


def _require_columns(frame: pl.DataFrame, columns: tuple[str, ...], name: str) -> pl.DataFrame:
    if tuple(frame.columns) != columns:
        missing = sorted(set(columns) - set(frame.columns))
        if missing:
            raise BuildError(f"{name} 缺少字段: {', '.join(missing)}")
        raise BuildError(f"{name} schema 必须与数据契约完全一致")
    return frame


def _records_by_symbol(frame: pl.DataFrame) -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = {}
    for row in frame.iter_rows(named=True):
        rows.setdefault(str(row["symbol"]), []).append(dict(row))
    for values in rows.values():
        values.sort(key=lambda item: str(item.get("effective_from") or ""))
    return rows


def _interval_at(rows: list[dict[str, Any]], day: date) -> dict[str, Any] | None:
    for row in rows:
        if row["effective_from"] <= day <= row["effective_to"]:
            return row
    return None


def _text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise BuildError(f"来源字段为空: {field}")
    return text


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise BuildError(f"来源时间无效: {field}")
    return value


def _days(start: date, end: date):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def build_all_a_universe(
    listing: pl.DataFrame,
    delisting: pl.DataFrame,
    st_intervals: pl.DataFrame,
    financial_intervals: pl.DataFrame,
    *,
    start: date,
    end: date,
    fetched_at: datetime,
) -> pl.DataFrame:
    """Build fail-closed all-A eligibility intervals from auditable source files."""
    if start > end:
        raise BuildError("请求区间起点不能晚于终点")
    listing = _require_columns(listing, _LISTING_COLUMNS, "上市来源")
    delisting = _require_columns(delisting, _DELISTING_COLUMNS, "退市来源")
    st_intervals = _require_columns(st_intervals, _ST_COLUMNS, "ST 来源")
    financial_intervals = _require_columns(financial_intervals, _FINANCIAL_COLUMNS, "财务来源")

    listings = {str(row["symbol"]): dict(row) for row in listing.iter_rows(named=True)}
    if len(listings) != listing.height:
        raise BuildError("上市来源包含重复证券代码")
    delistings = {str(row["symbol"]): dict(row) for row in delisting.iter_rows(named=True)}
    if len(delistings) != delisting.height:
        raise BuildError("退市来源包含重复证券代码")
    st_by_symbol = _records_by_symbol(st_intervals)
    financial_by_symbol = _records_by_symbol(financial_intervals)

    daily: dict[str, list[dict[str, Any]]] = {}
    expected_by_day: dict[date, int] = {}
    for symbol, listing_row in sorted(listings.items()):
        delisting_row = delistings.get(symbol)
        if delisting_row is None:
            raise BuildError(f"退市来源缺少证券: {symbol}")
        listing_date = listing_row.get("listing_date")
        if not isinstance(listing_date, date):
            raise BuildError(f"上市日期无效: {symbol}")
        listing_published_at = _timestamp(listing_row.get("published_at"), "listing.published_at")
        if listing_published_at.date() > listing_date:
            raise BuildError(f"上市来源发布时间晚于上市日期: {symbol}")
        delisting_date = delisting_row.get("delisting_date")
        if delisting_date is not None and not isinstance(delisting_date, date):
            raise BuildError(f"终止上市日期无效: {symbol}")
        checked_at = _timestamp(delisting_row.get("checked_at"), "delisting.checked_at")
        eligible_start = max(start, listing_date + timedelta(days=365))
        eligible_end = min(end, delisting_date or end)
        if eligible_start > eligible_end:
            continue
        st_rows = st_by_symbol.get(symbol, [])
        financial_rows = financial_by_symbol.get(symbol, [])
        for day in _days(eligible_start, eligible_end):
            st_row = _interval_at(st_rows, day)
            if st_row is None:
                raise BuildError(f"ST 覆盖缺失: {symbol} {day}")
            financial_row = _interval_at(financial_rows, day)
            if financial_row is None:
                raise BuildError(f"财务覆盖缺失: {symbol} {day}")
            st_published_at = _timestamp(st_row.get("published_at"), "st.published_at")
            financial_published_at = _timestamp(
                financial_row.get("published_at"), "financial.published_at"
            )
            if st_published_at.date() > day:
                raise BuildError(f"ST 信息在生效后才发布: {symbol} {day}")
            if financial_published_at.date() > day:
                raise BuildError(f"财务信息在生效后才发布: {symbol} {day}")
            if bool(st_row["is_st"]) or not bool(financial_row["qualified"]):
                continue
            expected_by_day[day] = expected_by_day.get(day, 0) + 1
            daily.setdefault(symbol, []).append(
                {
                    "symbol": symbol,
                    "effective_from": day,
                    "effective_to": day,
                    "industry_code": _text(listing_row.get("industry_code"), "listing.industry_code"),
                    "industry_name": _text(listing_row.get("industry_name"), "listing.industry_name"),
                    "listing_source_url": _text(listing_row.get("source_url"), "listing.source_url"),
                    "listing_published_at": listing_published_at,
                    "delisting_source_url": _text(delisting_row.get("source_url"), "delisting.source_url"),
                    "delisting_checked_at": checked_at,
                    "st_source_url": _text(st_row.get("source_url"), "st.source_url"),
                    "st_published_at": st_published_at,
                    "financial_source_url": _text(financial_row.get("source_url"), "financial.source_url"),
                    "financial_published_at": financial_published_at,
                    "financial_qualified": True,
                    "fetched_at": fetched_at,
                    "validation_status": "validated",
                }
            )

    output: list[dict[str, Any]] = []
    for _symbol, rows in sorted(daily.items()):
        current: dict[str, Any] | None = None
        for row in rows:
            row["expected_universe_size"] = expected_by_day[row["effective_from"]]
            if (
                current is not None
                and current["effective_to"] + timedelta(days=1) == row["effective_from"]
                and all(
                    current[key] == row[key]
                    for key in row
                    if key not in {"effective_from", "effective_to"}
                )
            ):
                current["effective_to"] = row["effective_to"]
            else:
                if current is not None:
                    output.append(current)
                current = dict(row)
        if current is not None:
            output.append(current)
    return pl.DataFrame(output, schema=ALL_A_REQUIRED_COLUMNS).sort(["symbol", "effective_from"])
