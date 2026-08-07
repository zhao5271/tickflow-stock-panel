from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any


def _objective(record: dict[str, Any], key: str) -> float | None:
    value = record.get("oos_objective")
    if value is None:
        value = (record.get("oos_stats") or {}).get(key)
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _positive_share(values: list[float]) -> float:
    positives = [value for value in values if value > 0]
    if not positives:
        return 1.0
    return max(positives) / sum(positives)


def _symbol_contribution_share(folds: list[dict[str, Any]]) -> float:
    contributions: dict[str, float] = defaultdict(float)
    for fold in folds:
        for row in fold.get("oos_per_symbol_stats", []):
            value = float(row.get("total_return", 0.0) or 0.0)
            if value > 0:
                contributions[str(row.get("symbol", "unknown"))] += value
    return _positive_share(list(contributions.values()))


def _neighbor_stability(folds: list[dict[str, Any]]) -> tuple[float, float | None]:
    directions: list[bool] = []
    best_values: list[float] = []
    neighbor_values: list[float] = []
    for fold in folds:
        best = _objective(fold, "excess_return_after_cost")
        if best is not None:
            best_values.append(best)
        for row in fold.get("neighbor_results", []):
            value = row.get("objective")
            if value is None:
                continue
            numeric = float(value)
            neighbor_values.append(numeric)
            directions.append(numeric > 0)
    same_direction_ratio = sum(directions) / len(directions) if directions else 0.0
    ratio = None
    if best_values and neighbor_values:
        neighbor_median = median(neighbor_values)
        if neighbor_median > 0:
            ratio = max(best_values) / neighbor_median
    return same_direction_ratio, ratio


def _strategy_validation(plan: dict[str, Any], standard: dict[str, Any]) -> dict[str, Any]:
    folds = list(standard.get("folds") or [])
    wf = plan["walkforward"]
    minimum_folds = int(wf.get("minimum_valid_folds", 3))
    minimum_trades = int(wf.get("minimum_oos_trades", 30))
    trade_count = sum(int((fold.get("oos_stats") or {}).get("n_trades", 0) or 0) for fold in folds)
    holdout = standard.get("final_holdout") or {}
    holdout_stats = holdout.get("stats") or {}

    insufficiencies: list[str] = []
    if len(folds) < minimum_folds:
        insufficiencies.append(f"有效样本外折次 {len(folds)} < {minimum_folds}")
    if trade_count < minimum_trades:
        insufficiencies.append(f"样本外已完成交易 {trade_count} < {minimum_trades}")
    if holdout.get("error") or holdout_stats.get("n_trades", 0) <= 0:
        insufficiencies.append("最终保留区间没有可用已完成交易")
    if insufficiencies:
        return {"result": "insufficient_data", "reasons": insufficiencies, "metrics": {"valid_folds": len(folds), "oos_trades": trade_count}}

    objective_key = plan["objective"]["primary"]
    values = [_objective(fold, objective_key) for fold in folds]
    values = [value for value in values if value is not None]
    aggregate = sum(values)
    fold_median = median(values) if values else 0.0
    positive_ratio = sum(value > 0 for value in values) / len(values) if values else 0.0
    fold_contribution = _positive_share(values)
    symbol_contribution = _symbol_contribution_share(folds)
    neighbor_ratio, neighbor_peak_ratio = _neighbor_stability(folds)
    holdout_objective = float(holdout_stats.get(objective_key, 0.0) or 0.0)

    checks = {
        "positive_fold_ratio": positive_ratio >= 2 / 3,
        "aggregate_positive": aggregate > 0,
        "median_positive": fold_median > 0,
        "fold_contribution": fold_contribution <= 0.60,
        "symbol_contribution": symbol_contribution <= 0.60,
        "neighbor_direction": neighbor_ratio >= 0.60,
        "neighbor_peak": neighbor_peak_ratio is not None and neighbor_peak_ratio <= 3.0,
        "final_holdout_positive": holdout_objective > 0,
        "traceable": not bool(standard.get("blocking_warnings")),
    }
    failed = [name for name, passed in checks.items() if not passed]
    return {
        "result": "pass" if not failed else "fail",
        "reasons": failed,
        "metrics": {
            "valid_folds": len(folds),
            "oos_trades": trade_count,
            "positive_fold_ratio": round(positive_ratio, 4),
            "aggregate_objective": round(aggregate, 6),
            "median_objective": round(fold_median, 6),
            "max_fold_positive_contribution": round(fold_contribution, 4),
            "max_symbol_positive_contribution": round(symbol_contribution, 4),
            "neighbor_positive_ratio": round(neighbor_ratio, 4),
            "best_to_neighbor_median_ratio": round(neighbor_peak_ratio, 4) if neighbor_peak_ratio is not None else None,
            "final_holdout_objective": round(holdout_objective, 6),
        },
        "checks": checks,
    }


def _personal_feasibility(plan: dict[str, Any], standard: dict[str, Any], personal: dict[str, Any]) -> dict[str, Any]:
    folds = list(personal.get("folds") or [])
    completed = sum(int((fold.get("oos_stats") or {}).get("n_trades", 0) or 0) for fold in folds)
    standard_values = [_objective(fold, plan["objective"]["primary"]) for fold in standard.get("folds", [])]
    personal_values = [_objective(fold, plan["objective"]["primary"]) for fold in folds]
    standard_total = sum(value for value in standard_values if value is not None)
    personal_total = sum(value for value in personal_values if value is not None)
    execution = personal.get("execution") or {}
    attempted = completed + int(execution.get("buy_lot_size", 0) or 0) + int(execution.get("buy_cash", 0) or 0)
    execution_ratio = completed / attempted if attempted else 0.0
    costs = personal.get("costs") or {}
    gross_result = personal_total + float(costs.get("total_return_impact", 0.0) or 0.0)

    if completed < max(5, int(plan["walkforward"].get("minimum_oos_trades", 30)) // 3):
        return {"result": "insufficient_data", "reasons": ["个人口径已完成交易不足"], "metrics": {"trades": completed, "execution_ratio": round(execution_ratio, 4)}}

    reasons: list[str] = []
    if standard_total > 0 and personal_total <= 0:
        reasons.append("费用后主要目标与标准口径方向相反")
    if gross_result > 0 and personal_total <= 0:
        reasons.append("最低佣金将正向毛结果反转为负")
    if execution_ratio < 0.5:
        reasons.append("大部分信号无法形成整数手仓位")
    return {
        "result": "feasible" if not reasons else "not_feasible",
        "reasons": reasons,
        "metrics": {
            "trades": completed,
            "execution_ratio": round(execution_ratio, 4),
            "standard_objective": round(standard_total, 6),
            "personal_objective": round(personal_total, 6),
        },
    }


def evaluate_research(plan: dict[str, Any], standard: dict[str, Any], personal: dict[str, Any]) -> dict[str, Any]:
    return {
        "strategy": _strategy_validation(plan, standard),
        "personal": _personal_feasibility(plan, standard, personal),
    }


def evaluate_fibonacci_research(matrix: dict[str, Any]) -> dict[str, Any]:
    quality = matrix.get("data_quality") or {}
    quality_complete = all(
        quality.get(key) is True
        for key in (
            "membership_complete",
            "industry_complete",
            "tradability_complete",
            "fingerprints_complete",
        )
    ) and quality.get("stale") is False
    combinations = list(matrix.get("combinations") or [])
    by_key = {
        (row.get("entry_variant"), row.get("exit_rule")): row
        for row in combinations
    }
    results: list[dict[str, Any]] = []
    for entry_variant, exit_rule in [key for key in by_key if key[0] != "structure_baseline"]:
        current = by_key[(entry_variant, exit_rule)]
        baseline = by_key.get(("structure_baseline", exit_rule))
        result = {
            "entry_variant": entry_variant,
            "exit_rule": exit_rule,
            "baseline": f"structure_baseline:{exit_rule}",
        }
        if not quality_complete or baseline is None:
            result.update({"result": "insufficient_data", "reasons": ["数据门禁或结构基准不完整"]})
            results.append(result)
            continue
        folds = list(current.get("folds") or [])
        baseline_folds = list(baseline.get("folds") or [])
        if len(folds) < 3 or len(baseline_folds) < 3:
            result.update({"result": "insufficient_data", "reasons": ["有效样本外折次不足 3"]})
            results.append(result)
            continue
        differences: list[float] = []
        insufficient = False
        for fold, baseline_fold in zip(folds, baseline_folds):
            stats = (fold.get("oos") or {}).get("stats") or {}
            baseline_stats = (baseline_fold.get("oos") or {}).get("stats") or {}
            if int(stats.get("n_trades", 0) or 0) < 30 or int(baseline_stats.get("n_trades", 0) or 0) < 30:
                insufficient = True
                break
            differences.append(float(stats.get("net_expectancy", 0.0)) - float(baseline_stats.get("net_expectancy", 0.0)))
        stats = (current.get("final_holdout") or {}).get("stats") or {}
        baseline_stats = (baseline.get("final_holdout") or {}).get("stats") or {}
        if int(stats.get("n_trades", 0) or 0) < 30 or int(baseline_stats.get("n_trades", 0) or 0) < 30:
            insufficient = True
        if insufficient:
            result.update({"result": "insufficient_data", "reasons": ["每折及最终保留区间均需至少 30 笔交易"]})
            results.append(result)
            continue
        holdout_difference = float(stats.get("net_expectancy", 0.0)) - float(baseline_stats.get("net_expectancy", 0.0))
        checks = {
            "median_excess_expectancy": median(differences) > 0,
            "positive_fold_ratio": sum(value > 0 for value in differences) / len(differences) >= 0.60,
            "holdout_excess_expectancy": holdout_difference > 0,
            "drawdown_not_worse": float(stats.get("max_drawdown", 0.0)) <= float(baseline_stats.get("max_drawdown", 0.0)),
            "industry_concentration": _contribution_share(stats.get("industry_contribution") or []) <= 0.40,
            "year_concentration": _contribution_share(stats.get("year_contribution") or []) <= 0.40,
        }
        result.update(
            {
                "result": "pass" if all(checks.values()) else "fail",
                "reasons": [name for name, passed in checks.items() if not passed],
                "checks": checks,
                "excess_expectancy": differences,
                "holdout_excess_expectancy": holdout_difference,
            }
        )
        results.append(result)
    passed = sum(row["result"] == "pass" for row in results)
    overall = "all_pass" if passed == len(results) else "all_fail" if passed == 0 else "mixed"
    return {"overall_result": overall, "combinations": results}


def _contribution_share(rows: list[dict[str, Any]]) -> float:
    positive = [float(row.get("net_pnl", 0.0) or 0.0) for row in rows if float(row.get("net_pnl", 0.0) or 0.0) > 0]
    return max(positive) / sum(positive) if positive else 0.0
