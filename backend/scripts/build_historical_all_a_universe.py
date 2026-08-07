from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl

from app.research.all_a_universe_builder import BuildError, build_all_a_universe


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="从带来源字段的 parquet 原始文件构建点时全 A 资格数据集"
    )
    parser.add_argument("--listing", required=True, type=Path)
    parser.add_argument("--delisting", required=True, type=Path)
    parser.add_argument("--st", required=True, type=Path)
    parser.add_argument("--financial", required=True, type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    source_paths = [args.listing, args.delisting, args.st, args.financial]
    missing = [str(path) for path in source_paths if not path.is_file()]
    if missing:
        raise SystemExit(f"原始来源文件不存在: {', '.join(missing)}")
    if args.output.exists():
        raise SystemExit(f"拒绝覆盖既有数据集: {args.output}")
    manifest_path = args.output.with_suffix(".manifest.json")
    if manifest_path.exists():
        raise SystemExit(f"拒绝覆盖既有来源清单: {manifest_path}")

    fetched_at = datetime.now(UTC).replace(tzinfo=None)
    try:
        rows = build_all_a_universe(
            pl.read_parquet(args.listing),
            pl.read_parquet(args.delisting),
            pl.read_parquet(args.st),
            pl.read_parquet(args.financial),
            start=args.start,
            end=args.end,
            fetched_at=fetched_at,
        )
    except (BuildError, OSError, pl.exceptions.PolarsError) as exc:
        raise SystemExit(f"数据集构建失败: {exc}") from exc
    if rows.is_empty():
        raise SystemExit("数据集构建失败: 没有符合资格的全 A 记录")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp.parquet")
    rows.write_parquet(temporary)
    temporary.replace(args.output)
    manifest = {
        "schema_version": "1",
        "dataset_path": str(args.output),
        "start": str(args.start),
        "end": str(args.end),
        "fetched_at": fetched_at.isoformat(),
        "rows": rows.height,
        "source_sha256": {path.name: _sha256(path) for path in source_paths},
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
