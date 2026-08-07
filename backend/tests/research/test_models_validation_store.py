from __future__ import annotations

from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.research.models import ExperimentPlan
from app.research.service import ResearchError, ResearchService, strategy_identity
from app.research.store import ResearchStore
from app.research.validation import evaluate_research


def _plan() -> dict:
    return {
        "strategy_id": "rsi_reclaim",
        "asset_type": "etf",
        "universe": {"type": "symbols", "symbols": ["510300.SH", "510500.SH", "159915.SZ"]},
        "period": {"start": "2022-01-01", "end": "2026-06-30", "final_holdout_start": "2026-01-01"},
        "walkforward": {
            "train_days": 504,
            "test_days": 126,
            "step_days": 126,
            "minimum_valid_folds": 3,
            "minimum_oos_trades": 30,
        },
        "objective": {"primary": "excess_return_after_cost", "benchmark": "frozen_universe_equal_weight"},
        "parameter_grid": {"rsi_period": [10, 14, 20], "oversold": [25, 30, 35]},
        "profiles": {
            "standard": {"initial_capital": 1_000_000, "max_positions": 10},
            "personal": {
                "initial_capital": 8_000,
                "minimum_commission_amount": 5,
                "lot_size": 100,
                "max_positions": 2,
            },
        },
        "execution": {
            "entry_fill": "open_t+1",
            "exit_fill": "open_t+1",
            "commission_pct": 0.0003,
            "stamp_tax_pct": 0,
            "slippage_bps": 5,
            "adjust": "forward",
        },
    }


def _historical_plan() -> dict:
    plan = _plan()
    plan["strategy_id"] = "fibonacci_structure_pullback"
    plan["asset_type"] = "stock"
    plan["universe"] = {
        "type": "historical_index",
        "index_code": "000300.SH",
        "dataset_id": "csi300-point-in-time-v1",
    }
    plan["period"] = {
        "start": "2015-01-01",
        "end": "2025-12-31",
        "final_holdout_start": "2025-01-01",
    }
    plan["walkforward"] = {
        "train_days": 1008,
        "test_days": 252,
        "step_days": 252,
        "minimum_valid_folds": 3,
        "minimum_oos_trades": 30,
    }
    plan["objective"]["benchmark"] = "structure_pullback_same_exit"
    plan["objective"]["primary"] = "relative_net_expectancy"
    plan["parameter_grid"] = {
        "entry_variant": ["fib_0.5", "fib_0.705", "fib_0.79", "structure_baseline"],
        "exit_rule": ["structure_2r", "atr_trailing"],
    }
    profile = {
        "initial_capital": 1_000_000,
        "max_positions": 10,
        "max_exposure_pct": 1.0,
        "position_sizing": "equal",
        "minimum_commission_amount": 5,
        "lot_size": 100,
    }
    plan["profiles"] = {"standard": dict(profile), "personal": dict(profile)}
    plan["execution"]["holding_days"] = 60
    plan["execution"]["stamp_tax_pct"] = 0.0005
    plan["params"] = {
        "fractal_left": 3,
        "fractal_right": 3,
        "atr_period": 14,
        "structure_reward_r": 2.0,
        "atr_stop_multiple": 2.0,
        "atr_trailing_multiple": 3.0,
    }
    return plan


def _all_a_plan() -> dict:
    plan = _plan()
    plan["strategy_id"] = "quality_upstream_pullback"
    plan["asset_type"] = "stock"
    plan["execution"]["stamp_tax_pct"] = 0.0005
    plan["universe"] = {"type": "historical_all_a", "dataset_id": "all-a-pit-v1"}
    return plan


def _fold(index: int, objective: float, trades: int = 10) -> dict:
    return {
        "index": index,
        "oos_objective": objective,
        "oos_stats": {"excess_return_after_cost": objective, "n_trades": trades},
        "oos_per_symbol_stats": [
            {"symbol": f"S{index}", "total_return": objective},
            {"symbol": f"T{index}", "total_return": objective / 2},
        ],
        "neighbor_results": [{"params": {"p": 1}, "objective": objective * 0.8}],
    }


def _results() -> tuple[dict, dict]:
    standard = {
        "folds": [_fold(0, 0.03), _fold(1, 0.02), _fold(2, 0.01)],
        "final_holdout": {"stats": {"excess_return_after_cost": 0.01, "n_trades": 5}},
        "blocking_warnings": [],
    }
    personal = {
        "folds": [_fold(0, 0.01), _fold(1, 0.008), _fold(2, 0.006)],
        "final_holdout": {"stats": {"excess_return_after_cost": 0.004, "n_trades": 3}},
        "execution": {"buy_lot_size": 1, "buy_cash": 0},
        "costs": {"total_return_impact": 0.01},
    }
    return standard, personal


def test_experiment_plan_requires_explicit_personal_broker_profile():
    plan = _plan()
    plan["profiles"]["personal"]["minimum_commission_amount"] = 0
    with pytest.raises(ValidationError, match="minimum_commission_amount 必须为 5"):
        ExperimentPlan.model_validate(plan)


def test_experiment_plan_accepts_explicit_five_hundred_thousand_capital():
    plan = _plan()
    plan["profiles"]["personal"]["initial_capital"] = 500_000
    parsed = ExperimentPlan.model_validate(plan)
    assert parsed.profiles.personal.initial_capital == 500_000


def test_experiment_plan_accepts_historical_index_universe():
    parsed = ExperimentPlan.model_validate(_historical_plan())

    assert parsed.universe.type == "historical_index"
    assert parsed.universe.index_code == "000300.SH"


def test_experiment_plan_accepts_historical_all_a_universe():
    plan = _plan()
    plan["asset_type"] = "stock"
    plan["execution"]["stamp_tax_pct"] = 0.0005
    plan["universe"] = {"type": "historical_all_a", "dataset_id": "all-a-pit-v1"}

    parsed = ExperimentPlan.model_validate(plan)

    assert parsed.universe.type == "historical_all_a"
    assert parsed.universe.dataset_id == "all-a-pit-v1"


def test_historical_all_a_universe_requires_stock_asset_type():
    plan = _plan()
    plan["universe"] = {"type": "historical_all_a", "dataset_id": "all-a-pit-v1"}

    with pytest.raises(ValidationError, match="historical_all_a 资产池要求 asset_type=stock"):
        ExperimentPlan.model_validate(plan)


def test_historical_index_universe_requires_stock_asset_type():
    plan = _historical_plan()
    plan["asset_type"] = "etf"
    plan["execution"]["stamp_tax_pct"] = 0

    with pytest.raises(ValidationError, match="asset_type=stock"):
        ExperimentPlan.model_validate(plan)


def test_fibonacci_plan_rejects_deviation_from_frozen_parameters():
    plan = _historical_plan()
    plan["execution"]["slippage_bps"] = 10

    with pytest.raises(ValidationError, match="冻结实验参数"):
        ExperimentPlan.model_validate(plan)


def test_service_returns_insufficient_data_when_membership_dataset_is_absent(tmp_path):
    service = ResearchService(object(), object(), tmp_path)

    with pytest.raises(ResearchError) as caught:
        service.run_walkforward(_historical_plan())

    assert caught.value.code == "INSUFFICIENT_DATA"
    assert service.store.list() == []


def test_service_returns_insufficient_data_when_all_a_dataset_is_absent(tmp_path):
    service = ResearchService(object(), object(), tmp_path)

    with pytest.raises(ResearchError) as caught:
        service.run_walkforward(_all_a_plan())

    assert caught.value.code == "INSUFFICIENT_DATA"
    assert service.store.list() == []


def test_etf_plan_rejects_stamp_tax_and_normalizes_symbols():
    plan = _plan()
    plan["universe"]["symbols"] = ["510300", "159915"]
    parsed = ExperimentPlan.model_validate(plan)
    assert parsed.universe.symbols == ["510300.SH", "159915.SZ"]

    plan["execution"]["stamp_tax_pct"] = 0.0005
    with pytest.raises(ValidationError, match="ETF"):
        ExperimentPlan.model_validate(plan)


def test_cutoff_plan_requires_minute_fill_and_preserves_times():
    plan = _plan()
    plan["asset_type"] = "stock"
    plan["execution"].update(
        {
            "entry_fill": "close_t",
            "exit_fill": "close_t",
            "signal_cutoff_time": "14:35",
            "entry_cutoff_time": "14:35",
            "exit_cutoff_time": "09:55",
        }
    )
    with pytest.raises(ValidationError, match="minute_fill"):
        ExperimentPlan.model_validate(plan)

    plan["execution"]["minute_fill"] = True
    parsed = ExperimentPlan.model_validate(plan)
    assert parsed.execution.signal_cutoff_time == "14:35"
    assert parsed.execution.exit_cutoff_time == "09:55"


def test_strategy_fingerprint_includes_transitive_signal_source(monkeypatch):
    from app.strategy.builtin import rsi_reclaim

    strategy = type(
        "Strategy",
        (),
        {
            "meta": rsi_reclaim.META,
            "entry_signals": rsi_reclaim.ENTRY_SIGNALS,
            "exit_signals": rsi_reclaim.EXIT_SIGNALS,
            "lookback_days": rsi_reclaim.LOOKBACK_DAYS,
            "filter_fn": None,
            "filter_history_fn": rsi_reclaim.filter_history,
            "file_path": None,
        },
    )()
    original = strategy_identity(strategy)["strategy"]
    read_bytes = __import__("pathlib").Path.read_bytes

    def changed_dependency(path):
        body = read_bytes(path)
        if path.name == "research_signals.py":
            return body + b"\n# changed"
        return body

    monkeypatch.setattr("pathlib.Path.read_bytes", changed_dependency)

    assert strategy_identity(strategy)["strategy"] != original


def test_validator_returns_pass_and_feasible_for_stable_evidence():
    standard, personal = _results()
    result = evaluate_research(_plan(), standard, personal)
    assert result["strategy"]["result"] == "pass"
    assert result["personal"]["result"] == "feasible"


def test_validator_distinguishes_fail_from_insufficient_data():
    standard, personal = _results()
    failed = deepcopy(standard)
    failed["folds"][1]["oos_objective"] = -0.2
    failed["folds"][1]["oos_stats"]["excess_return_after_cost"] = -0.2
    result = evaluate_research(_plan(), failed, personal)
    assert result["strategy"]["result"] == "fail"

    insufficient = deepcopy(standard)
    insufficient["folds"] = insufficient["folds"][:2]
    result = evaluate_research(_plan(), insufficient, personal)
    assert result["strategy"]["result"] == "insufficient_data"


def test_research_store_round_trips_and_filters_records(tmp_path):
    store = ResearchStore(tmp_path)
    store.save({"run_id": "r1", "strategy_id": "rsi_reclaim", "asset_type": "etf", "created_at": "2026-01-01"})
    store.save({"run_id": "r2", "strategy_id": "rsi_reclaim", "asset_type": "stock", "created_at": "2026-01-02"})

    assert store.get("r1")["asset_type"] == "etf"
    assert [row["run_id"] for row in store.list("rsi_reclaim", "stock")] == ["r2"]


def test_strategy_monitor_fails_closed_without_promoted_validation(tmp_path):
    service = ResearchService(object(), object(), tmp_path)
    with pytest.raises(ResearchError) as caught:
        service.assert_monitor_allowed(
            {
                "type": "strategy",
                "strategy_id": "rsi_reclaim",
                "asset_type": "etf",
                "strategy_fingerprint": "unknown",
            }
        )
    assert caught.value.code == "PROMOTION_NOT_ALLOWED"


def test_record_optimization_rejects_run_without_valid_result(tmp_path):
    service = ResearchService(object(), object(), tmp_path)

    with pytest.raises(ResearchError) as caught:
        service.record_optimization(
            _plan(),
            {
                "best_params": None,
                "results": [
                    {"error": "在指定区间内未产生买入信号"},
                    {"error": "在指定区间内未产生买入信号"},
                ],
            },
        )

    assert caught.value.code == "INSUFFICIENT_DATA"
    assert "未产生买入信号" in caught.value.message
    assert service.store.list() == []


def test_promotion_is_explicit_and_rechecks_staleness(tmp_path, monkeypatch):
    service = ResearchService(object(), object(), tmp_path)
    service.store.save(
        {
            "run_id": "wf1",
            "strategy_id": "rsi_reclaim",
            "asset_type": "etf",
            "run_type": "walkforward",
            "status": "completed",
            "created_at": "2026-01-01",
            "validation": {
                "strategy": {"result": "pass"},
                "personal": {"result": "feasible"},
            },
            "fingerprints": {"strategy": "fp"},
            "standard": {},
            "warnings": [],
            "promoted_at": None,
        }
    )
    monkeypatch.setattr(service, "stale_reasons", lambda record: [])

    summary = service.promote("rsi_reclaim", "etf", "wf1")
    assert summary["validation_status"] == "validated"
    assert service.store.get("wf1")["promoted_at"] is not None


def test_latest_validation_ignores_newer_optimization(tmp_path, monkeypatch):
    service = ResearchService(object(), object(), tmp_path)
    base = {
        "strategy_id": "rsi_reclaim",
        "asset_type": "etf",
        "status": "completed",
        "fingerprints": {"strategy": "fp"},
        "standard": {},
        "warnings": [],
    }
    service.store.save(
        {
            **base,
            "run_id": "wf1",
            "run_type": "walkforward",
            "created_at": "2026-01-01",
            "validation": {
                "strategy": {"result": "pass"},
                "personal": {"result": "feasible"},
            },
            "promoted_at": "2026-01-02T00:00:00Z",
        }
    )
    service.store.save(
        {
            **base,
            "run_id": "opt2",
            "run_type": "optimize",
            "created_at": "2026-01-03",
            "validation": None,
            "promoted_at": None,
        }
    )
    monkeypatch.setattr(service, "stale_reasons", lambda record: [])

    summary = service.latest_validation("rsi_reclaim", "etf")

    assert summary["validation_status"] == "validated"
    assert summary["latest_run"]["run_id"] == "wf1"


def test_promotion_rejects_non_walkforward_record(tmp_path):
    service = ResearchService(object(), object(), tmp_path)
    service.store.save(
        {
            "run_id": "opt1",
            "run_type": "optimize",
            "strategy_id": "rsi_reclaim",
            "asset_type": "etf",
            "status": "completed",
            "validation": {
                "strategy": {"result": "pass"},
                "personal": {"result": "feasible"},
            },
        }
    )

    with pytest.raises(ResearchError) as caught:
        service.promote("rsi_reclaim", "etf", "opt1")

    assert caught.value.code == "PROMOTION_NOT_ALLOWED"
    assert "walk-forward" in caught.value.message


def test_promoted_validation_becomes_experimental_when_stale(tmp_path, monkeypatch):
    service = ResearchService(object(), object(), tmp_path)
    record = {
        "run_id": "wf1",
        "run_type": "walkforward",
        "strategy_id": "rsi_reclaim",
        "asset_type": "etf",
        "status": "completed",
        "created_at": "2026-01-01",
        "validation": {
            "strategy": {"result": "pass"},
            "personal": {"result": "feasible"},
        },
        "fingerprints": {"strategy": "old"},
        "standard": {},
        "warnings": [],
        "promoted_at": "2026-01-02T00:00:00Z",
    }
    service.store.save(record)
    monkeypatch.setattr(service, "stale_reasons", lambda value: ["策略代码或信号语义已变化"])

    summary = service.latest_validation("rsi_reclaim", "etf")

    assert summary["validation_status"] == "experimental"
    assert summary["stale"] is True
    assert summary["reasons"] == ["策略代码或信号语义已变化"]


@pytest.mark.parametrize(
    ("summary", "fingerprint", "expected_code"),
    [
        (
            {"validation_status": "experimental", "stale": False, "reasons": ["尚未显式升级"]},
            "fp",
            "PROMOTION_NOT_ALLOWED",
        ),
        (
            {"validation_status": "experimental", "stale": True, "reasons": ["策略代码已变化"]},
            "fp",
            "VALIDATION_STALE",
        ),
        (
            {
                "validation_status": "validated",
                "stale": False,
                "strategy_fingerprint": "current",
                "personal_feasibility": {"result": "feasible"},
            },
            "old",
            "VALIDATION_STALE",
        ),
        (
            {
                "validation_status": "validated",
                "stale": False,
                "strategy_fingerprint": "current",
                "personal_feasibility": {"result": "not_feasible"},
            },
            "current",
            "PROMOTION_NOT_ALLOWED",
        ),
    ],
)
def test_strategy_monitor_gate_rejects_ineligible_validation(
    tmp_path, monkeypatch, summary, fingerprint, expected_code
):
    service = ResearchService(object(), object(), tmp_path)
    monkeypatch.setattr(service, "latest_validation", lambda strategy_id, asset_type: summary)

    with pytest.raises(ResearchError) as caught:
        service.assert_monitor_allowed(
            {
                "type": "strategy",
                "strategy_id": "rsi_reclaim",
                "asset_type": "etf",
                "strategy_fingerprint": fingerprint,
            }
        )

    assert caught.value.code == expected_code
