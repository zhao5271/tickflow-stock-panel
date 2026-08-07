from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SymbolsUniversePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["symbols"] = "symbols"
    symbols: list[str] = Field(min_length=1)

    @field_validator("symbols")
    @classmethod
    def normalize_symbols(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for raw in values:
            symbol = str(raw).strip().upper()
            if not symbol:
                raise ValueError("universe.symbols 不能包含空代码")
            if "." not in symbol and symbol.isdigit() and len(symbol) == 6:
                suffix = "SH" if symbol.startswith(("5", "6", "9")) else "SZ"
                symbol = f"{symbol}.{suffix}"
            if not (len(symbol) == 9 and symbol[:6].isdigit() and symbol[6:] in {".SH", ".SZ", ".BJ"}):
                raise ValueError(f"无效证券代码: {raw}")
            if symbol not in normalized:
                normalized.append(symbol)
        return normalized


class HistoricalIndexUniversePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["historical_index"]
    index_code: Literal["000300.SH"]
    dataset_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


UniversePlan = Annotated[
    SymbolsUniversePlan | HistoricalIndexUniversePlan,
    Field(discriminator="type"),
]


class PeriodPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date
    end: date
    final_holdout_start: date

    @model_validator(mode="after")
    def validate_order(self) -> PeriodPlan:
        if self.start >= self.final_holdout_start:
            raise ValueError("period.final_holdout_start 必须晚于 period.start")
        if self.final_holdout_start > self.end:
            raise ValueError("period.final_holdout_start 不能晚于 period.end")
        return self


class WalkForwardPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    train_days: int = Field(gt=0)
    test_days: int = Field(gt=0)
    step_days: int = Field(gt=0)
    minimum_valid_folds: int = Field(default=3, ge=3)
    minimum_oos_trades: int = Field(default=30, gt=0)


class ObjectivePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: str = Field(min_length=1)
    benchmark: Literal[
        "same_asset_buy_and_hold",
        "frozen_universe_equal_weight",
        "structure_pullback_same_exit",
    ]
    defensive_drawdown_objective: bool = False


class CapitalProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_capital: float = Field(gt=0)
    max_positions: int = Field(gt=0)
    max_exposure_pct: float = Field(default=1.0, gt=0, le=1)
    position_sizing: Literal["equal", "score_weight"] = "equal"
    minimum_commission_amount: float = Field(default=0.0, ge=0)
    lot_size: int = Field(default=100, gt=0)


class ProfilesPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standard: CapitalProfile
    personal: CapitalProfile

    @model_validator(mode="after")
    def validate_personal_profile(self) -> ProfilesPlan:
        personal = self.personal
        if personal.minimum_commission_amount != 5:
            raise ValueError("profiles.personal.minimum_commission_amount 必须为 5")
        if personal.lot_size != 100:
            raise ValueError("profiles.personal.lot_size 必须为 100")
        return self


class ExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_fill: Literal["close_t", "open_t+1"] = "open_t+1"
    exit_fill: Literal["close_t", "open_t+1"] = "open_t+1"
    commission_pct: float = Field(ge=0)
    stamp_tax_pct: float = Field(ge=0)
    slippage_bps: float = Field(ge=0)
    adjust: Literal["forward"] = "forward"
    mode: Literal["position"] = "position"
    holding_days: int = Field(default=5, gt=0)
    minute_fill: bool = False
    signal_cutoff_time: str | None = None
    entry_cutoff_time: str | None = None
    exit_cutoff_time: str | None = None


class ExperimentPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1)
    asset_type: Literal["stock", "etf"]
    universe: UniversePlan
    period: PeriodPlan
    walkforward: WalkForwardPlan
    objective: ObjectivePlan
    parameter_grid: dict[str, Any] = Field(min_length=1)
    profiles: ProfilesPlan
    execution: ExecutionPlan
    params: dict[str, Any] = Field(default_factory=dict)
    overrides: dict[str, Any] | None = None
    direction: Literal["max", "min"] | None = None
    max_workers: int = Field(default=4, ge=1, le=32)

    @model_validator(mode="after")
    def validate_asset_costs(self) -> ExperimentPlan:
        if self.execution.entry_fill != self.execution.exit_fill:
            raise ValueError("entry_fill 与 exit_fill 必须使用相同撮合口径")
        if self.asset_type == "etf" and self.execution.stamp_tax_pct != 0:
            raise ValueError("境内股票 ETF 的 stamp_tax_pct 必须为 0")
        if self.universe.type == "historical_index" and self.asset_type != "stock":
            raise ValueError("historical_index 资产池要求 asset_type=stock")
        if (
            self.objective.benchmark == "structure_pullback_same_exit"
            and self.strategy_id != "fibonacci_structure_pullback"
        ):
            raise ValueError(
                "structure_pullback_same_exit 仅支持 fibonacci_structure_pullback"
            )
        cutoffs = (
            self.execution.signal_cutoff_time,
            self.execution.entry_cutoff_time,
            self.execution.exit_cutoff_time,
        )
        if any(cutoffs) and not self.execution.minute_fill:
            raise ValueError("固定截点研究必须启用 minute_fill")
        from app.backtest.cutoff import cutoff_minute
        for value in cutoffs:
            if value:
                cutoff_minute(value)
        return self

    def canonical(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=False)
