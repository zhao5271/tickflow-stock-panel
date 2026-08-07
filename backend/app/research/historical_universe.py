from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import polars as pl
import pyarrow as pa
import pyarrow.ipc as ipc


SCHEMA_VERSION = "1"
REQUIRED_COLUMNS = {
    "index_code": pl.Utf8,
    "symbol": pl.Utf8,
    "effective_from": pl.Date,
    "effective_to": pl.Date,
    "industry_code": pl.Utf8,
    "industry_name": pl.Utf8,
    "source_url": pl.Utf8,
    "source_published_at": pl.Datetime,
    "fetched_at": pl.Datetime,
    "validation_status": pl.Utf8,
}
_DATASET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SYMBOL = re.compile(r"^\d{6}\.(?:SH|SZ|BJ)$")


class HistoricalUniverseError(ValueError):
    pass


@dataclass(frozen=True)
class HistoricalUniverseSnapshot:
    dataset_id: str
    index_code: str
    rows: pl.DataFrame
    dataset_path: Path

    def symbols(self) -> list[str]:
        return sorted(self.rows.get_column("symbol").unique().to_list())

    def membership_mask(self, panel: pl.DataFrame) -> pl.Series:
        if not {"symbol", "date"}.issubset(panel.columns):
            raise HistoricalUniverseError("行情面板必须包含 symbol 和 date")
        keyed = panel.with_row_index("_row_id").join(
            self.rows.select("symbol", "effective_from", "effective_to"),
            on="symbol",
            how="left",
        )
        matched = (
            keyed.filter(
                (pl.col("date") >= pl.col("effective_from"))
                & (pl.col("date") <= pl.col("effective_to"))
            )
            .select("_row_id")
            .unique()
            .with_columns(pl.lit(True).alias("_member"))
        )
        return (
            panel.with_row_index("_row_id")
            .join(matched, on="_row_id", how="left")
            .sort("_row_id")
            .get_column("_member")
            .fill_null(False)
        )

    def assert_complete(self, trading_dates: list[date]) -> None:
        for trading_date in trading_dates:
            count = (
                self.rows.filter(
                    (pl.col("effective_from") <= trading_date)
                    & (pl.col("effective_to") >= trading_date)
                )
                .get_column("symbol")
                .n_unique()
            )
            if count != 300:
                raise HistoricalUniverseError(
                    f"点时成分覆盖不完整，{trading_date} 有效成分数为 {count}，预期 300"
                )

    def fingerprint(self) -> str:
        columns = list(REQUIRED_COLUMNS)
        table = self.rows.sort(columns).select(columns).to_arrow()
        sink = pa.BufferOutputStream()
        with ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
        digest = hashlib.sha256()
        digest.update(self.dataset_id.encode("utf-8"))
        digest.update(b"\0")
        digest.update(SCHEMA_VERSION.encode("ascii"))
        digest.update(b"\0")
        digest.update(sink.getvalue().to_pybytes())
        return digest.hexdigest()


class HistoricalUniverseStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "research_universes"

    def load(
        self,
        dataset_id: str,
        index_code: str,
        start: date,
        end: date,
    ) -> HistoricalUniverseSnapshot:
        if not _DATASET_ID.fullmatch(dataset_id):
            raise HistoricalUniverseError("dataset_id 格式无效")
        if index_code != "000300.SH":
            raise HistoricalUniverseError("本实验仅支持指数 000300.SH")
        if start > end:
            raise HistoricalUniverseError("请求区间起点不能晚于终点")

        path = self.root / f"{dataset_id}.parquet"
        if not path.is_file():
            raise HistoricalUniverseError(f"历史成分数据集不存在: {dataset_id}")
        try:
            rows = pl.read_parquet(path)
        except (OSError, pl.exceptions.PolarsError) as exc:
            raise HistoricalUniverseError(f"历史成分数据集无法读取: {dataset_id}") from exc

        self._validate(rows, index_code, start, end)
        return HistoricalUniverseSnapshot(dataset_id, index_code, rows, path)

    @staticmethod
    def _validate(rows: pl.DataFrame, index_code: str, start: date, end: date) -> None:
        columns = list(REQUIRED_COLUMNS)
        if rows.columns != columns:
            missing = sorted(set(columns) - set(rows.columns))
            if missing:
                raise HistoricalUniverseError(
                    f"历史成分数据集缺少必需字段: {', '.join(missing)}"
                )
            raise HistoricalUniverseError("历史成分数据集 schema 必须与数据契约完全一致")
        for field, expected_type in REQUIRED_COLUMNS.items():
            actual_type = rows.schema[field]
            if expected_type == pl.Datetime:
                valid = actual_type.base_type() == pl.Datetime
            else:
                valid = actual_type == expected_type
            if not valid:
                raise HistoricalUniverseError(
                    f"历史成分数据集 {field} 类型必须为 {expected_type}"
                )
        if rows.is_empty():
            raise HistoricalUniverseError("历史成分数据集不能为空")
        if rows.get_column("index_code").unique().to_list() != [index_code]:
            raise HistoricalUniverseError("历史成分数据集指数代码不一致")
        if rows.get_column("symbol").map_elements(
            lambda value: bool(_SYMBOL.fullmatch(value)), return_dtype=pl.Boolean
        ).not_().any():
            raise HistoricalUniverseError("历史成分数据集包含无效证券代码")
        if rows.filter(pl.col("effective_from") > pl.col("effective_to")).height:
            raise HistoricalUniverseError("历史成分数据集有效期起止顺序无效")
        for field in ("industry_code", "industry_name", "source_url"):
            if rows.filter(pl.col(field).str.strip_chars().eq("")).height:
                raise HistoricalUniverseError(f"历史成分数据集 {field} 不能为空")
        for field in ("source_published_at", "fetched_at"):
            if rows.get_column(field).null_count():
                raise HistoricalUniverseError(f"历史成分数据集 {field} 不能为空")
        if rows.filter(pl.col("validation_status") != "validated").height:
            raise HistoricalUniverseError("历史成分数据集包含未验证记录")
        if rows.get_column("effective_from").min() > start or rows.get_column("effective_to").max() < end:
            raise HistoricalUniverseError("历史成分数据集未覆盖请求区间")

        ordered = rows.sort("symbol", "effective_from")
        previous_by_symbol: dict[str, date] = {}
        for symbol, effective_from, effective_to in ordered.select(
            "symbol", "effective_from", "effective_to"
        ).iter_rows():
            previous_to = previous_by_symbol.get(symbol)
            if previous_to is not None and effective_from <= previous_to:
                raise HistoricalUniverseError(f"历史成分数据集 {symbol} 区间重叠")
            previous_by_symbol[symbol] = effective_to
