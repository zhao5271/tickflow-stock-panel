from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import screener as screener_api
from app.api import strategy as strategy_api
from app.api import kline as kline_api
from app.research.service import ResearchError


class _StrategyEngine:
    def __init__(self) -> None:
        self.strategy = SimpleNamespace(
            meta={"id": "rsi_reclaim", "name": "RSI 超卖回归", "params": []},
            entry_signals=["signal_rsi_reclaim"],
            exit_signals=[],
            lookback_days=60,
            file_path=None,
        )

    def has(self, strategy_id: str) -> bool:
        return strategy_id == "rsi_reclaim"

    def get(self, strategy_id: str):
        if not self.has(strategy_id):
            raise ValueError(strategy_id)
        return self.strategy

    @staticmethod
    def list_strategies() -> list[dict]:
        return []

    @staticmethod
    def load_errors() -> list[dict]:
        return []


def _request(tmp_path):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    state = SimpleNamespace(
        repo=repo,
        strategy_engine=_StrategyEngine(),
        backtest_engine=object(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


def test_strategy_list_filters_by_validation_status(monkeypatch, tmp_path):
    monkeypatch.setattr(
        screener_api,
        "PRESET_STRATEGIES",
        {
            "rsi_reclaim": {
                "name": "RSI 超卖回归",
                "description": "test",
                "asset_types": ["stock", "etf"],
            }
        },
    )
    monkeypatch.setattr(screener_api.strategy_config, "load_override", lambda *args: {})

    class ResearchStub:
        def __init__(self, *args):
            pass

        @staticmethod
        def latest_validation(strategy_id, asset_type):
            return {
                "strategy_id": strategy_id,
                "asset_type": asset_type,
                "validation_status": "experimental",
                "stale": False,
            }

    monkeypatch.setattr("app.research.service.ResearchService", ResearchStub)

    experimental = screener_api.strategies(
        _request(tmp_path), asset_type="etf", status="experimental"
    )
    validated = screener_api.strategies(
        _request(tmp_path), asset_type="etf", status="validated"
    )

    assert [row["id"] for row in experimental["presets"]] == ["rsi_reclaim"]
    assert experimental["presets"][0]["validation_status"] == "experimental"
    assert validated["presets"] == []


def test_strategy_validation_contract(monkeypatch, tmp_path):
    expected = {
        "strategy_id": "rsi_reclaim",
        "asset_type": "etf",
        "validation_status": "experimental",
        "stale": True,
        "reasons": ["策略代码或信号语义已变化"],
        "folds": [{"trades": [{"entry_score": float("nan")}]}],
    }

    class ResearchStub:
        def __init__(self, *args):
            pass

        @staticmethod
        def latest_validation(strategy_id, asset_type):
            assert (strategy_id, asset_type) == ("rsi_reclaim", "etf")
            return expected

    monkeypatch.setattr("app.research.service.ResearchService", ResearchStub)

    result = strategy_api.get_strategy_validation(
        "rsi_reclaim", _request(tmp_path), asset_type="etf"
    )

    assert result["strategy_id"] == expected["strategy_id"]
    assert result["folds"][0]["trades"][0]["entry_score"] is None


def test_strategy_promote_contract_and_error_code(monkeypatch, tmp_path):
    class ResearchStub:
        def __init__(self, *args):
            pass

        @staticmethod
        def promote(strategy_id, asset_type, run_id):
            assert (strategy_id, asset_type, run_id) == (
                "rsi_reclaim",
                "etf",
                "wf1",
            )
            return {"validation_status": "validated", "latest_run": {"run_id": run_id}}

    monkeypatch.setattr("app.research.service.ResearchService", ResearchStub)
    req = strategy_api.PromoteRequest(asset_type="etf", run_id="wf1")

    result = strategy_api.promote_strategy("rsi_reclaim", req, _request(tmp_path))

    assert result["validation_status"] == "validated"

    class StaleResearchStub(ResearchStub):
        @staticmethod
        def promote(strategy_id, asset_type, run_id):
            raise ResearchError("VALIDATION_STALE", "策略代码已变化")

    monkeypatch.setattr("app.research.service.ResearchService", StaleResearchStub)
    with pytest.raises(HTTPException) as caught:
        strategy_api.promote_strategy("rsi_reclaim", req, _request(tmp_path))

    assert caught.value.status_code == 409
    assert caught.value.detail == {
        "code": "VALIDATION_STALE",
        "message": "策略代码已变化",
    }


def test_strategy_router_exposes_validation_before_generic_run_route():
    routes = [(route.path, next(iter(route.methods))) for route in strategy_api.router.routes]

    assert ("/api/strategies/{strategy_id}/validation", "GET") in routes
    assert ("/api/strategies/{strategy_id}/promote", "POST") in routes


def test_minute_coverage_returns_symbol_daily_dates(tmp_path):
    class RepoStub:
        store = SimpleNamespace(data_dir=tmp_path)

        @staticmethod
        def execute_all(sql, params):
            if "FROM kline_minute" in sql:
                return [
                    (
                        "000001.SZ",
                        "2025-01-02",
                        "2025-01-02 09:35:00",
                        "2025-01-02 15:00:00",
                        1,
                    )
                ]
            if "FROM kline_daily" in sql:
                return [
                    ("000001.SZ", "2025-01-02"),
                    ("000001.SZ", "2025-01-06"),
                ]
            raise AssertionError(sql)

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repo=RepoStub()))
    )
    result = kline_api.get_minute_coverage(
        request,
        {
            "symbols": ["000001.SZ"],
            "start": "2025-01-02",
            "end": "2025-01-06",
            "cutoffs": ["14:35"],
        },
    )

    assert result["expected_dates"] == {
        "000001.SZ": ["2025-01-02", "2025-01-06"]
    }
    assert result["rows"][0]["cutoffs"] == {"14:35": True}
