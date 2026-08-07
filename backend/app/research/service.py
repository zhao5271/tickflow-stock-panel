from __future__ import annotations

import hashlib
import inspect
import json
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.backtest.engine import MatcherConfig
from app.backtest.strategy import StrategyBacktestConfig, StrategyBacktestService
from app.backtest.walkforward import WalkForwardConfig, WalkForwardService
from app.research.fibonacci_structure import FibonacciDataError, run_fibonacci_walkforward
from app.research.historical_universe import (
    HistoricalUniverseError,
    HistoricalUniverseSnapshot,
    HistoricalUniverseStore,
)
from app.research.models import ExperimentPlan
from app.research.store import ResearchStore
from app.research.validation import evaluate_fibonacci_research, evaluate_research
from app.services.screener import PRESET_STRATEGIES, strategy_supports_asset

COST_MODEL_VERSION = "minimum-commission-v1"
RESEARCH_RECORD_VERSION = "1.0"


class ResearchError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolvedUniverse:
    symbols: list[str]
    snapshot: HistoricalUniverseSnapshot | None


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _dependency_source_hashes(*functions: Any) -> dict[str, str]:
    hashes: dict[str, str] = {}
    visited: set[int] = set()

    def visit(function: Any) -> None:
        if not callable(function) or id(function) in visited:
            return
        visited.add(id(function))
        module_name = str(getattr(function, "__module__", ""))
        if not module_name.startswith("app."):
            return
        source_path = inspect.getsourcefile(function)
        if source_path:
            path = Path(source_path)
            if path.exists():
                hashes[module_name] = hashlib.sha256(path.read_bytes()).hexdigest()
        code = getattr(function, "__code__", None)
        globals_map = getattr(function, "__globals__", {})
        if code is None or not isinstance(globals_map, dict):
            return
        for name in code.co_names:
            visit(globals_map.get(name))

    for function in functions:
        visit(function)
    return dict(sorted(hashes.items()))


def strategy_identity(strategy) -> dict[str, str]:
    payload = {
        "meta": strategy.meta,
        "entry_signals": strategy.entry_signals,
        "exit_signals": strategy.exit_signals,
        "lookback_days": strategy.lookback_days,
        "dependency_sources": _dependency_source_hashes(
            getattr(strategy, "filter_fn", None),
            getattr(strategy, "filter_history_fn", None),
        ),
    }
    if strategy.file_path and strategy.file_path.exists():
        payload["source_sha256"] = hashlib.sha256(strategy.file_path.read_bytes()).hexdigest()
    return {
        "strategy": _canonical_hash(payload),
        "parameter_space": _canonical_hash(strategy.meta.get("params", [])),
    }


class ResearchService:
    def __init__(self, engine, strategy_engine, data_dir: Path) -> None:
        self.engine = engine
        self.strategy_engine = strategy_engine
        self.data_dir = Path(data_dir)
        self.store = ResearchStore(self.data_dir)

    def run_walkforward(
        self,
        raw_plan: dict[str, Any],
        *,
        progress_cb: Callable[[dict], None] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        try:
            plan = ExperimentPlan.model_validate(raw_plan)
        except Exception as exc:
            raise ResearchError("EXPERIMENT_INVALID", str(exc)) from exc

        resolved = self._resolve_universe(plan)
        strategy = self._strategy(plan.strategy_id)
        self._ensure_asset_support(plan, strategy)
        if plan.strategy_id == "fibonacci_structure_pullback":
            if resolved.snapshot is None:
                raise ResearchError("EXPERIMENT_INVALID", "该策略必须使用 historical_index 资产池")
            return self._run_fibonacci_research(plan, strategy, resolved)
        if plan.universe.type == "historical_index":
            raise ResearchError(
                "EXPERIMENT_INVALID",
                "点时指数资产池只能用于价格结构黄金分割专用研究",
            )
        standard_kwargs = self._backtest_kwargs(plan, "standard")
        personal_kwargs = self._backtest_kwargs(plan, "personal")
        if plan.universe.type == "historical_all_a":
            eligibility = {
                "eligibility_data_dir": str(self.data_dir),
                "eligibility_dataset_id": plan.universe.dataset_id,
            }
            standard_kwargs.update(eligibility)
            personal_kwargs.update(eligibility)
        training_end = plan.period.final_holdout_start - timedelta(days=1)
        if training_end <= plan.period.start:
            raise ResearchError("EXPERIMENT_INVALID", "最终保留区间之前没有可用训练区间")

        from app.backtest.optimizer import StrategyOptimizer

        backtest_service = StrategyBacktestService(self.engine, self.strategy_engine)
        optimizer = StrategyOptimizer(backtest_service, self.strategy_engine)
        walkforward = WalkForwardService(optimizer, backtest_service, self.strategy_engine)
        wf_cfg = WalkForwardConfig(
            strategy_id=plan.strategy_id,
            symbols=plan.universe.symbols,
            start=plan.period.start,
            end=training_end,
            param_grid=plan.parameter_grid,
            objective=plan.objective.primary,
            direction=plan.direction,
            train_days=plan.walkforward.train_days,
            test_days=plan.walkforward.test_days,
            step_days=plan.walkforward.step_days,
            max_workers=plan.max_workers,
            base_params=plan.params,
            overrides=plan.overrides,
            backtest_kwargs=standard_kwargs,
        )
        standard = walkforward.run(wf_cfg, progress_cb=progress_cb, cancel_event=cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise ResearchError("RESEARCH_STREAM_FAILED", "研究任务已取消")

        self._add_neighbor_results(plan, standard, backtest_service, standard_kwargs, cancel_event)
        selected_params = self._select_params(standard.get("folds", []), plan.params)
        standard["selected_params"] = selected_params
        standard["final_holdout"] = self._run_holdout(
            plan, selected_params, backtest_service, standard_kwargs, cancel_event
        )

        personal = self._evaluate_personal(
            plan,
            standard.get("folds", []),
            selected_params,
            backtest_service,
            personal_kwargs,
            cancel_event,
        )
        fingerprints = self.fingerprints(plan, strategy)
        asset_snapshot = self._asset_snapshot(plan)
        warnings = self._warnings(personal)
        standard["blocking_warnings"] = [warning for warning in warnings if warning.get("blocking")]
        validation = evaluate_research(plan.canonical(), standard, personal)

        run_id = uuid.uuid4().hex[:12]
        record = {
            "schema_version": RESEARCH_RECORD_VERSION,
            "run_id": run_id,
            "run_type": "walkforward",
            "created_at": datetime.now(UTC).isoformat(),
            "completed_at": datetime.now(UTC).isoformat(),
            "status": "completed",
            "strategy_id": plan.strategy_id,
            "asset_type": plan.asset_type,
            "experiment_plan": plan.canonical(),
            "plan_hash": _canonical_hash(plan.canonical()),
            "fingerprints": fingerprints,
            "asset_snapshot": asset_snapshot,
            "standard": standard,
            "personal": personal,
            "warnings": warnings,
            "validation": validation,
            "promoted_at": None,
        }
        self.store.save(record)
        return record

    def _run_fibonacci_research(self, plan, strategy, resolved: ResolvedUniverse) -> dict[str, Any]:
        try:
            panel = self.engine.load_panel(
                resolved.symbols,
                plan.period.start,
                plan.period.end,
                columns=[
                    "symbol", "date", "open", "high", "low", "close", "volume", "atr_14",
                    "signal_limit_up", "signal_limit_down",
                ],
                asset_type=plan.asset_type,
            )
            profile = plan.profiles.standard
            config = MatcherConfig(
                matching=plan.execution.entry_fill,
                commission_pct=plan.execution.commission_pct,
                minimum_commission_amount=profile.minimum_commission_amount,
                stamp_tax_pct=plan.execution.stamp_tax_pct,
                slippage_bps=plan.execution.slippage_bps,
                initial_capital=profile.initial_capital,
                max_positions=profile.max_positions,
                lot_size=profile.lot_size,
            )
            matrix = run_fibonacci_walkforward(plan, panel, resolved.snapshot, config)
        except FibonacciDataError as exc:
            raise ResearchError("INSUFFICIENT_DATA", str(exc)) from exc
        validation = evaluate_fibonacci_research(matrix)
        run_id = uuid.uuid4().hex[:12]
        now = datetime.now(UTC).isoformat()
        record = {
            "schema_version": RESEARCH_RECORD_VERSION,
            "run_id": run_id,
            "run_type": "walkforward",
            "created_at": now,
            "completed_at": now,
            "status": "completed",
            "strategy_id": plan.strategy_id,
            "asset_type": plan.asset_type,
            "experiment_plan": plan.canonical(),
            "plan_hash": _canonical_hash(plan.canonical()),
            "fingerprints": self.fingerprints(plan, strategy, resolved),
            "asset_snapshot": self._asset_snapshot(plan, resolved),
            "matrix": matrix,
            "validation": validation,
            "warnings": [],
            "promoted_at": None,
        }
        self.store.save(record)
        return record

    def record_optimization(
        self,
        raw_plan: dict[str, Any],
        optimization: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            plan = ExperimentPlan.model_validate(raw_plan)
        except Exception as exc:
            raise ResearchError("EXPERIMENT_INVALID", str(exc)) from exc
        if optimization.get("best_params") is None:
            errors = list(
                dict.fromkeys(
                    str(row["error"])
                    for row in optimization.get("results", [])
                    if row.get("error")
                )
            )
            summary = f": {'; '.join(errors[:3])}" if errors else ""
            raise ResearchError(
                "INSUFFICIENT_DATA",
                f"所有参数组合均缺少可比较的有效结果{summary}",
            )
        strategy = self._strategy(plan.strategy_id)
        self._ensure_asset_support(plan, strategy)
        run_id = uuid.uuid4().hex[:12]
        now = datetime.now(UTC).isoformat()
        record = {
            "schema_version": RESEARCH_RECORD_VERSION,
            "run_id": run_id,
            "run_type": "optimize",
            "created_at": now,
            "completed_at": now,
            "status": "completed",
            "strategy_id": plan.strategy_id,
            "asset_type": plan.asset_type,
            "experiment_plan": plan.canonical(),
            "plan_hash": _canonical_hash(plan.canonical()),
            "fingerprints": self.fingerprints(plan, strategy),
            "asset_snapshot": self._asset_snapshot(plan),
            "standard": {"optimization": optimization},
            "personal": {
                "status": "not_evaluated",
                "reason": "个人可执行性只在 walk-forward 样本外结果上判定",
            },
            "warnings": [],
            "validation": None,
            "promoted_at": None,
        }
        self.store.save(record)
        return record

    def promote(self, strategy_id: str, asset_type: str, run_id: str) -> dict[str, Any]:
        if hasattr(self.strategy_engine, "get"):
            strategy = self._strategy(strategy_id)
            if strategy.meta.get("promotion_allowed") is False:
                raise ResearchError("PROMOTION_NOT_ALLOWED", "该策略仅用于模拟研究, 禁止升级")
        record = self.store.get(run_id)
        if record is None:
            raise ResearchError("RESEARCH_RUN_NOT_FOUND", f"研究运行不存在: {run_id}")
        if record.get("strategy_id") != strategy_id or record.get("asset_type") != asset_type:
            raise ResearchError("PROMOTION_NOT_ALLOWED", "研究记录与策略或资产类型不一致")
        if record.get("status") != "completed":
            raise ResearchError("PROMOTION_NOT_ALLOWED", "研究记录尚未完整完成")
        if record.get("run_type") != "walkforward":
            raise ResearchError("PROMOTION_NOT_ALLOWED", "只有 walk-forward 研究记录可以升级")
        validation = record.get("validation") or {}
        if (validation.get("strategy") or {}).get("result") != "pass":
            raise ResearchError("VALIDATION_FAILED", "策略有效性判定未通过")
        if (validation.get("personal") or {}).get("result") != "feasible":
            raise ResearchError("PROMOTION_NOT_ALLOWED", "当前个人资金口径不可执行")
        stale = self.stale_reasons(record)
        if stale:
            raise ResearchError("VALIDATION_STALE", "; ".join(stale))
        record["promoted_at"] = datetime.now(UTC).isoformat()
        self.store.save(record)
        return self.validation_summary(record)

    def latest_validation(self, strategy_id: str, asset_type: str) -> dict[str, Any]:
        record = self.store.latest(strategy_id, asset_type, run_type="walkforward")
        if record is None:
            return {
                "strategy_id": strategy_id,
                "asset_type": asset_type,
                "validation_status": "experimental",
                "latest_run": None,
                "stale": False,
                "reasons": ["尚无研究记录"],
            }
        return self.validation_summary(record)

    def validation_summary(self, record: dict[str, Any]) -> dict[str, Any]:
        stale = self.stale_reasons(record)
        promoted = bool(record.get("promoted_at"))
        validated = promoted and not stale
        validation = record.get("validation") or {}
        return {
            "strategy_id": record.get("strategy_id"),
            "asset_type": record.get("asset_type"),
            "validation_status": "validated" if validated else "experimental",
            "latest_run": {
                "run_id": record.get("run_id"),
                "created_at": record.get("created_at"),
                "status": record.get("status"),
                "plan_hash": record.get("plan_hash"),
            },
            "strategy_fingerprint": (record.get("fingerprints") or {}).get("strategy"),
            "parameter_space_fingerprint": (record.get("fingerprints") or {}).get("parameter_space"),
            "validation": validation.get("strategy"),
            "personal_feasibility": validation.get("personal"),
            "folds": (record.get("standard") or {}).get("folds", []),
            "final_holdout": (record.get("standard") or {}).get("final_holdout"),
            "warnings": record.get("warnings", []),
            "stale": bool(stale),
            "reasons": stale or ([] if promoted else ["尚未显式升级"]),
            "promoted_at": record.get("promoted_at"),
        }

    def stale_reasons(self, record: dict[str, Any]) -> list[str]:
        try:
            plan = ExperimentPlan.model_validate(record.get("experiment_plan"))
            strategy = self._strategy(plan.strategy_id)
            current = self.fingerprints(plan, strategy)
        except Exception as exc:
            return [f"无法重建当前指纹: {exc}"]
        stored = record.get("fingerprints") or {}
        labels = {
            "strategy": "策略代码或信号语义已变化",
            "parameter_space": "参数空间已变化",
            "data": "验证区间数据或复权结果已变化",
            "universe": "资产池快照已变化",
            "cost_model": "成本或执行模型已变化",
        }
        return [message for key, message in labels.items() if stored.get(key) != current.get(key)]

    def assert_monitor_allowed(self, rule: dict[str, Any]) -> None:
        if rule.get("type") != "strategy":
            return
        strategy_id = str(rule.get("strategy_id") or "")
        asset_type = str(rule.get("asset_type") or "stock")
        summary = self.latest_validation(strategy_id, asset_type)
        if summary["validation_status"] != "validated":
            code = "VALIDATION_STALE" if summary.get("stale") else "PROMOTION_NOT_ALLOWED"
            raise ResearchError(code, "; ".join(summary.get("reasons") or ["策略尚未验证"]))
        if rule.get("strategy_fingerprint") != summary.get("strategy_fingerprint"):
            raise ResearchError("VALIDATION_STALE", "监控规则策略指纹与当前验证不一致")
        if (summary.get("personal_feasibility") or {}).get("result") != "feasible":
            raise ResearchError("PROMOTION_NOT_ALLOWED", "当前个人资金口径不可执行")

    def fingerprints(
        self,
        plan: ExperimentPlan,
        strategy=None,
        resolved: ResolvedUniverse | None = None,
    ) -> dict[str, str]:
        strategy = strategy or self._strategy(plan.strategy_id)
        resolved = resolved or self._resolve_universe(plan)
        identity = strategy_identity(strategy)
        data_fingerprint = self._data_fingerprint(plan, resolved.symbols)
        snapshot = self._asset_snapshot(plan, resolved)
        return {
            **identity,
            "data": data_fingerprint,
            "universe": _canonical_hash(snapshot),
            "cost_model": _canonical_hash(
                {
                    "version": COST_MODEL_VERSION,
                    "profiles": plan.profiles.model_dump(mode="json"),
                    "execution": plan.execution.model_dump(mode="json"),
                }
            ),
        }

    def _resolve_universe(self, plan: ExperimentPlan) -> ResolvedUniverse:
        if plan.universe.type == "symbols":
            return ResolvedUniverse(symbols=plan.universe.symbols, snapshot=None)
        try:
            store = HistoricalUniverseStore(self.data_dir)
            if plan.universe.type == "historical_all_a":
                snapshot = store.load_all_a(
                    plan.universe.dataset_id,
                    plan.period.start,
                    plan.period.end,
                )
            else:
                snapshot = store.load(
                    plan.universe.dataset_id,
                    plan.universe.index_code,
                    plan.period.start,
                    plan.period.end,
                )
        except HistoricalUniverseError as exc:
            raise ResearchError("INSUFFICIENT_DATA", str(exc)) from exc
        return ResolvedUniverse(symbols=snapshot.symbols(), snapshot=snapshot)

    def _strategy(self, strategy_id: str):
        try:
            return self.strategy_engine.get(strategy_id)
        except ValueError as exc:
            raise ResearchError("STRATEGY_NOT_FOUND", f"策略不存在: {strategy_id}") from exc

    @staticmethod
    def _ensure_asset_support(plan: ExperimentPlan, strategy) -> None:
        preset = PRESET_STRATEGIES.get(plan.strategy_id)
        supported = strategy.meta.get("asset_types")
        if supported is None and preset is not None:
            supported = preset.get("asset_types")
        if supported is None:
            supported = ["stock"]
        if plan.asset_type not in supported:
            raise ResearchError("EXPERIMENT_INVALID", f"策略 {plan.strategy_id} 不支持 {plan.asset_type}")
        if preset is not None and not strategy_supports_asset(preset, plan.asset_type):
            raise ResearchError("EXPERIMENT_INVALID", f"策略 {plan.strategy_id} 不支持 {plan.asset_type}")

    @staticmethod
    def _backtest_kwargs(plan: ExperimentPlan, profile_name: str) -> dict[str, Any]:
        profile = getattr(plan.profiles, profile_name)
        execution = plan.execution
        return {
            "matching": execution.entry_fill,
            "entry_fill": execution.entry_fill,
            "exit_fill": execution.exit_fill,
            "commission_pct": execution.commission_pct,
            "minimum_commission_amount": profile.minimum_commission_amount,
            "stamp_tax_pct": execution.stamp_tax_pct,
            "slippage_bps": execution.slippage_bps,
            "max_positions": profile.max_positions,
            "max_exposure_pct": profile.max_exposure_pct,
            "initial_capital": profile.initial_capital,
            "position_sizing": profile.position_sizing,
            "lot_size": profile.lot_size,
            "mode": execution.mode,
            "holding_days": execution.holding_days,
            "asset_type": plan.asset_type,
            "minute_fill": execution.minute_fill,
            "signal_cutoff_time": execution.signal_cutoff_time,
            "entry_cutoff_time": execution.entry_cutoff_time,
            "exit_cutoff_time": execution.exit_cutoff_time,
        }

    def _run_holdout(self, plan, params, service, kwargs, cancel_event) -> dict[str, Any]:
        config = StrategyBacktestConfig(
            strategy_id=plan.strategy_id,
            symbols=plan.universe.symbols,
            start=plan.period.final_holdout_start,
            end=plan.period.end,
            params=params,
            overrides=plan.overrides,
            **kwargs,
        )
        return asdict(service.run(config, cancel_event=cancel_event))

    def _evaluate_personal(self, plan, standard_folds, selected_params, service, kwargs, cancel_event):
        folds: list[dict[str, Any]] = []
        execution: Counter[str] = Counter()
        costs: Counter[str] = Counter()
        for source in standard_folds:
            config = StrategyBacktestConfig(
                strategy_id=plan.strategy_id,
                symbols=plan.universe.symbols,
                start=date.fromisoformat(source["test_start"]),
                end=date.fromisoformat(source["test_end"]),
                params={**plan.params, **source["best_params"]},
                overrides=plan.overrides,
                **kwargs,
            )
            result = service.run(config, cancel_event=cancel_event)
            stats = result.stats or {}
            execution.update(stats.get("execution") or {})
            costs.update(stats.get("costs") or {})
            folds.append(
                {
                    "index": source["index"],
                    "test_start": source["test_start"],
                    "test_end": source["test_end"],
                    "best_params": source["best_params"],
                    "oos_objective": stats.get(plan.objective.primary),
                    "oos_stats": stats,
                    "oos_trades": result.trades,
                    "oos_per_symbol_stats": result.per_symbol_stats,
                    "error": result.error,
                }
            )
        minimum_increment = float(costs.get("minimum_commission_increment", 0.0))
        costs["total_return_impact"] = minimum_increment / plan.profiles.personal.initial_capital
        return {
            "profile": plan.profiles.personal.model_dump(mode="json"),
            "folds": folds,
            "execution": dict(execution),
            "costs": dict(costs),
            "final_holdout": self._run_holdout(plan, selected_params, service, kwargs, cancel_event),
        }

    def _add_neighbor_results(self, plan, standard, service, kwargs, cancel_event) -> None:
        candidates = self._parameter_candidates(plan.parameter_grid)
        for fold in standard.get("folds", []):
            neighbors = self._neighbors(fold.get("best_params") or {}, candidates)
            results: list[dict[str, Any]] = []
            for params in neighbors:
                config = StrategyBacktestConfig(
                    strategy_id=plan.strategy_id,
                    symbols=plan.universe.symbols,
                    start=date.fromisoformat(fold["test_start"]),
                    end=date.fromisoformat(fold["test_end"]),
                    params={**plan.params, **params},
                    overrides=plan.overrides,
                    **kwargs,
                )
                result = service.run(config, cancel_event=cancel_event)
                results.append(
                    {
                        "params": params,
                        "objective": result.stats.get(plan.objective.primary) if not result.error else None,
                        "error": result.error,
                    }
                )
            fold["neighbor_results"] = results

    @staticmethod
    def _parameter_candidates(grid: dict[str, Any]) -> dict[str, list[Any]]:
        candidates: dict[str, list[Any]] = {}
        for key, spec in grid.items():
            if isinstance(spec, list):
                candidates[key] = list(spec)
            elif isinstance(spec, dict) and isinstance(spec.get("values"), list):
                candidates[key] = list(spec["values"])
            else:
                candidates[key] = []
        return candidates

    @staticmethod
    def _neighbors(best: dict[str, Any], candidates: dict[str, list[Any]]) -> list[dict[str, Any]]:
        neighbors: list[dict[str, Any]] = []
        for key, values in candidates.items():
            if key not in best or best[key] not in values:
                continue
            index = values.index(best[key])
            for adjacent in (index - 1, index + 1):
                if 0 <= adjacent < len(values):
                    neighbors.append({**best, key: values[adjacent]})
        unique = {json.dumps(value, sort_keys=True, default=str): value for value in neighbors}
        return [unique[key] for key in sorted(unique)]

    @staticmethod
    def _select_params(folds: list[dict[str, Any]], base: dict[str, Any]) -> dict[str, Any]:
        encoded = [json.dumps(fold.get("best_params") or {}, sort_keys=True) for fold in folds]
        if not encoded:
            return dict(base)
        counts = Counter(encoded)
        selected = min(counts, key=lambda value: (-counts[value], value))
        return {**base, **json.loads(selected)}

    def _asset_snapshot(
        self,
        plan: ExperimentPlan,
        resolved: ResolvedUniverse | None = None,
    ) -> dict[str, Any]:
        if resolved is not None and resolved.snapshot is not None:
            snapshot = resolved.snapshot
            return {
                "dataset_id": snapshot.dataset_id,
                "index_code": snapshot.index_code,
                "membership_fingerprint": snapshot.fingerprint(),
                "effective_start": str(plan.period.start),
                "effective_end": str(plan.period.end),
            }
        instruments = self.engine.repo.get_instruments_asset(plan.asset_type)
        rows: list[dict[str, Any]] = []
        if not instruments.is_empty() and "symbol" in instruments.columns:
            available = set(instruments.columns)
            columns = [name for name in ("symbol", "name", "list_date", "market", "type") if name in available]
            selected = instruments.filter(pl.col("symbol").is_in(plan.universe.symbols)).select(columns)
            rows = [dict(row) for row in selected.sort("symbol").iter_rows(named=True)]
        found = {str(row.get("symbol")) for row in rows}
        for symbol in plan.universe.symbols:
            if symbol not in found:
                rows.append({"symbol": symbol, "name": None, "list_date": None, "missing": True})
        return {
            "snapshot_date": str(plan.period.end),
            "asset_type": plan.asset_type,
            "symbols": sorted(rows, key=lambda row: str(row.get("symbol"))),
        }

    def _data_fingerprint(self, plan: ExperimentPlan, symbols: list[str] | None = None) -> str:
        symbols = symbols or plan.universe.symbols
        panel = self.engine.load_panel(
            symbols,
            plan.period.start,
            plan.period.end,
            columns=["symbol", "date", "open", "high", "low", "close", "volume", "amount"],
            asset_type=plan.asset_type,
        )
        digest = hashlib.sha256()
        digest.update(plan.execution.adjust.encode("ascii"))
        for row in panel.sort(["symbol", "date"]).iter_rows():
            digest.update(json.dumps(row, default=str, separators=(",", ":")).encode("utf-8"))
            digest.update(b"\n")
        return digest.hexdigest()

    @staticmethod
    def _warnings(personal: dict[str, Any]) -> list[dict[str, Any]]:
        warnings: list[dict[str, Any]] = []
        execution = personal.get("execution") or {}
        blocked = int(execution.get("buy_lot_size", 0) or 0) + int(execution.get("buy_cash", 0) or 0)
        if blocked:
            warnings.append(
                {
                    "code": "PERSONAL_EXECUTION_BLOCKED",
                    "message": f"个人口径有 {blocked} 个信号因整数手或资金不足无法成交",
                    "scope": "personal",
                    "blocking": False,
                }
            )
        costs = personal.get("costs") or {}
        total = float(costs.get("total", 0.0) or 0.0)
        minimum = float(costs.get("minimum_commission_increment", 0.0) or 0.0)
        if total > 0 and minimum / total >= 0.5:
            warnings.append(
                {
                    "code": "MINIMUM_COMMISSION_HIGH",
                    "message": "最低佣金增量占个人口径总成本至少 50%",
                    "scope": "personal",
                    "blocking": False,
                }
            )
        return warnings
