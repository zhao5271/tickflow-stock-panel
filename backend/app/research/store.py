from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class ResearchStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "research" / "runs"

    def save(self, record: dict[str, Any]) -> None:
        run_id = str(record["run_id"])
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"{run_id}.json"
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(temporary, target)

    def get(self, run_id: str) -> dict[str, Any] | None:
        path = self.root / f"{run_id}.json"
        if not path.exists():
            return None
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return body if isinstance(body, dict) else None

    def list(self, strategy_id: str | None = None, asset_type: str | None = None) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        records: list[dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            record = self.get(path.stem)
            if record is None:
                continue
            if strategy_id is not None and record.get("strategy_id") != strategy_id:
                continue
            if asset_type is not None and record.get("asset_type") != asset_type:
                continue
            records.append(record)
        return sorted(records, key=lambda item: str(item.get("created_at", "")), reverse=True)

    def latest(
        self,
        strategy_id: str,
        asset_type: str,
        *,
        run_type: str | None = None,
    ) -> dict[str, Any] | None:
        records = self.list(strategy_id, asset_type)
        if run_type is not None:
            records = [record for record in records if record.get("run_type") == run_type]
        return records[0] if records else None
