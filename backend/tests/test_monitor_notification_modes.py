from __future__ import annotations

from types import SimpleNamespace

import polars as pl
import pytest

from app.api import monitor_rules as monitor_rules_api
from app.market_time import cn_today
from app.services import alert_store
from app.services.quote_service import QuoteService
from app.strategy import monitor_rules
from app.strategy.monitor import MonitorRuleEngine


def _price_rule(
    rule_id: str,
    *,
    evaluation_mode: str = "intraday",
    trigger_policy: str = "edge",
    op: str = ">=",
    value: float = 10.0,
) -> dict:
    return {
        "id": rule_id,
        "name": rule_id,
        "enabled": True,
        "type": "price",
        "asset_type": "stock",
        "scope": "symbols",
        "symbols": ["600105.SH"],
        "conditions": [{"field": "close", "op": op, "value": value}],
        "logic": "and",
        "cooldown_seconds": 0,
        "severity": "info",
        "evaluation_mode": evaluation_mode,
        "trigger_policy": trigger_policy,
    }


def _df(price: float) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["600105.SH"],
            "name": ["永鼎股份"],
            "close": [price],
            "change_pct": [0.0],
        }
    )


def test_monitor_rule_defaults_notification_modes() -> None:
    rule = monitor_rules.normalize({"id": "r", "type": "price"})
    assert rule["evaluation_mode"] == "intraday"
    assert rule["trigger_policy"] == "edge"


@pytest.mark.parametrize(
    ("field", "value"),
    [("evaluation_mode", "hourly"), ("trigger_policy", "always")],
)
def test_monitor_rule_rejects_invalid_notification_modes(field: str, value: str) -> None:
    rule = _price_rule("r")
    rule[field] = value
    with pytest.raises(ValueError):
        monitor_rules.validate(rule)


def test_intraday_edge_rule_fires_only_on_false_to_true(tmp_path) -> None:
    engine = MonitorRuleEngine()
    engine.set_data_dir(tmp_path)
    engine.set_rules([_price_rule("edge")])

    assert engine.evaluate(_df(9.0)) == []
    events = engine.evaluate(_df(10.0))
    assert [event["rule_id"] for event in events] == ["edge"]
    assert engine.evaluate(_df(11.0)) == []
    assert engine.evaluate(_df(9.0)) == []
    assert len(engine.evaluate(_df(10.0))) == 1


def test_edge_state_survives_engine_restart(tmp_path) -> None:
    rule = _price_rule("persisted")
    first = MonitorRuleEngine()
    first.set_data_dir(tmp_path)
    first.set_rules([rule])
    assert first.evaluate(_df(9.0)) == []
    assert len(first.evaluate(_df(10.0))) == 1

    restarted = MonitorRuleEngine()
    restarted.set_data_dir(tmp_path)
    restarted.set_rules([rule])
    assert restarted.evaluate(_df(10.5)) == []


def test_close_daily_rule_isolated_from_intraday_and_deduped_by_trade_date(tmp_path) -> None:
    engine = MonitorRuleEngine()
    engine.set_data_dir(tmp_path)
    engine.set_rules(
        [
            _price_rule(
                "close_daily",
                evaluation_mode="close",
                trigger_policy="daily",
                op="<",
                value=45.27,
            )
        ]
    )

    assert engine.evaluate(_df(44.0), evaluation_mode="intraday") == []
    first = engine.evaluate(
        _df(44.0), evaluation_mode="close", trade_date="2026-07-15"
    )
    assert len(first) == 1
    assert first[0]["evaluation_mode"] == "close"
    assert (
        engine.evaluate(_df(43.0), evaluation_mode="close", trade_date="2026-07-15")
        == []
    )
    assert len(
        engine.evaluate(_df(43.0), evaluation_mode="close", trade_date="2026-07-16")
    ) == 1


class _EngineStub:
    rule_count = 0

    def __init__(self) -> None:
        self.reset_ids: list[str] = []
        self.synced_rules: list[dict] = []

    def reset_rule_state(self, rule_id: str) -> None:
        self.reset_ids.append(rule_id)

    def set_rules(self, rules: list[dict]) -> None:
        self.synced_rules = rules


def _request(tmp_path, engine: _EngineStub):
    store = SimpleNamespace(data_dir=tmp_path)
    repo = SimpleNamespace(store=store)
    state = SimpleNamespace(repo=repo, monitor_engine=engine)
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _batch_model() -> monitor_rules_api.BatchRulesModel:
    return monitor_rules_api.BatchRulesModel(
        rules=[
            monitor_rules_api.RuleModel(
                id="adv_600105_below_4527_close",
                name="永鼎股份 · 持有逻辑失效",
                type="price",
                symbols=["600105.SH"],
                conditions=[
                    monitor_rules_api.ConditionModel(field="close", op="<", value=45.27)
                ],
                evaluation_mode="close",
                trigger_policy="daily",
                webhook_channels=["feishu"],
            )
        ]
    )


def test_batch_save_is_idempotent_and_syncs_once(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        monitor_rules_api,
        "_channel_status",
        lambda: {"feishu": {"configured": True}, "wecom": {"configured": False}},
    )
    engine = _EngineStub()
    request = _request(tmp_path, engine)

    first = monitor_rules_api.save_batch(_batch_model(), request)
    assert first["results"] == [
        {"id": "adv_600105_below_4527_close", "status": "created"}
    ]
    assert engine.reset_ids == ["adv_600105_below_4527_close"]
    assert len(engine.synced_rules) == 1

    second = monitor_rules_api.save_batch(_batch_model(), request)
    assert second["results"][0]["status"] == "unchanged"
    assert engine.reset_ids == ["adv_600105_below_4527_close"]


def test_batch_rejects_unconfigured_feishu_without_writing(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        monitor_rules_api,
        "_channel_status",
        lambda: {"feishu": {"configured": False}, "wecom": {"configured": False}},
    )
    engine = _EngineStub()
    with pytest.raises(Exception) as caught:
        monitor_rules_api.save_batch(_batch_model(), _request(tmp_path, engine))
    assert caught.value.detail["code"] == "CHANNEL_NOT_CONFIGURED"
    assert monitor_rules.load_all(tmp_path) == []


def test_quote_service_delivers_close_monitor_events(monkeypatch, tmp_path) -> None:
    event = {
        "ts": 1,
        "rule_id": "close_daily",
        "rule_name": "收盘规则",
        "source": "price",
        "type": "price",
        "symbol": "600105.SH",
        "name": "永鼎股份",
        "message": "收盘跌破 45.27 元",
        "price": 44.0,
        "change_pct": -0.02,
        "signals": [],
        "severity": "critical",
        "conditions": [{"field": "close", "op": "<", "value": 45.27}],
        "logic": "and",
        "evaluation_mode": "close",
    }

    class Engine:
        rule_count = 1
        rules = {"close_daily": {"evaluation_mode": "close"}}

        def set_name_map(self, value):
            self.name_map = value

        def evaluate(self, *args, **kwargs):
            assert kwargs["evaluation_mode"] == "close"
            assert kwargs["trade_date"] == str(cn_today())
            return [event]

        def has_asset_rules(self, asset_type):
            return False

    repo = SimpleNamespace(
        store=SimpleNamespace(data_dir=tmp_path),
        get_instruments=lambda: pl.DataFrame(
            {"symbol": ["600105.SH"], "name": ["永鼎股份"]}
        ),
    )
    service = QuoteService.__new__(QuoteService)
    service._repo = repo
    service._app_state = SimpleNamespace(repo=repo, monitor_engine=Engine())
    service.get_enriched_today = lambda: (_df(44.0), cn_today())
    delivered: dict[str, list] = {}
    service._enrich_alerts_ext = lambda alerts: None
    service._broadcast_alerts = lambda alerts: delivered.setdefault("sse", alerts)
    service._maybe_send_system_notifications = (
        lambda alerts: delivered.setdefault("system", alerts)
    )
    service._maybe_send_webhook = (
        lambda events, engine: delivered.setdefault("webhook", events)
    )
    monkeypatch.setattr(alert_store, "append_many", lambda data_dir, events: None)

    assert service.evaluate_close_monitors() == 1
    assert delivered["sse"][0]["evaluation_mode"] == "close"
    assert delivered["webhook"][0]["rule_id"] == "close_daily"


def test_quote_service_shutdown_preserves_user_realtime_preference() -> None:
    service = QuoteService.__new__(QuoteService)
    service._running = True
    service._enabled = True
    service._thread = None
    saved: list[bool] = []
    service._save_enabled = saved.append

    service.stop()
    assert saved == []

    service._running = True
    service._enabled = True
    service.disable()
    assert saved == [False]
