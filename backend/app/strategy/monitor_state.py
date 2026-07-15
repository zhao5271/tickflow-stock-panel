"""Persistent trigger state for monitor edge and daily policies."""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)
_lock = threading.Lock()


def _path(data_dir: Path) -> Path:
    path = data_dir / "user_data" / "monitor_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def key(rule_id: str, symbol: str) -> str:
    return f"{rule_id}|{symbol}"


def load(data_dir: Path) -> dict[str, dict]:
    path = _path(data_dir)
    if not path.exists():
        return {}
    try:
        with _lock:
            raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        logger.warning("monitor state load failed: %s", exc)
        return {}


def save(data_dir: Path, state: dict[str, dict]) -> None:
    path = _path(data_dir)
    temp = path.with_suffix(".tmp")
    payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
    with _lock:
        temp.write_text(payload, encoding="utf-8")
        os.replace(temp, path)


def clear_rule(data_dir: Path, rule_id: str) -> None:
    state = load(data_dir)
    prefix = f"{rule_id}|"
    cleaned = {k: v for k, v in state.items() if not k.startswith(prefix)}
    if cleaned != state:
        save(data_dir, cleaned)
