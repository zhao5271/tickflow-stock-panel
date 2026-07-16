from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api import backtest as backtest_api


class _Request:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


@pytest.mark.parametrize(
    ("wrapper_name", "target_name"),
    [
        ("optimize_stream_post", "optimize_stream"),
        ("walkforward_stream_post", "walkforward_stream"),
    ],
)
def test_research_post_stream_forwards_large_json_body(monkeypatch, wrapper_name, target_name):
    captured = {}

    async def target(**kwargs):
        captured.update(kwargs)
        return {"stream": True}

    monkeypatch.setattr(backtest_api, target_name, target)
    body = {"strategy_id": "quality", "symbols": ",".join(f"S{i}" for i in range(6000))}
    request = _Request(body)

    result = asyncio.run(getattr(backtest_api, wrapper_name)(request))

    assert result == {"stream": True}
    assert captured["request"] is request
    assert captured["symbols"] == body["symbols"]


def test_research_post_stream_rejects_non_object_body():
    with pytest.raises(HTTPException) as caught:
        asyncio.run(backtest_api.optimize_stream_post(_Request([])))
    assert caught.value.status_code == 422
