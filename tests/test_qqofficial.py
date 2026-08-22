from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from newapi_gift.errors import GroupBaselineError
from newapi_gift.onebot import group_baseline_fingerprint
from newapi_gift.qqofficial import (
    GROUP_MEMBER_EVENT_INTENT,
    INTERACTION_EVENT_INTENT,
    _request_member_page,
    enable_qqofficial_group_member_intent,
    fetch_qqofficial_group_info,
    fetch_qqofficial_group_member_snapshot,
    install_qqofficial_event_parsers,
    is_qqofficial_platform,
)


class FakeHttp:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[Any, dict[str, Any]]] = []

    async def request(self, route: Any, **kwargs: Any) -> Any:
        self.calls.append((route, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeBot:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)

        async def get_group_members(
            *, group_openid: str, start_index: int, limit: int
        ) -> Any:
            del group_openid, start_index, limit
            response = self.responses.pop(0)
            if isinstance(response, BaseException):
                raise response
            return response

        self.api = types.SimpleNamespace(get_group_members=get_group_members)
        self.intents = 1 << 25


def page(*member_ids: str, next_index: int | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {
        "members": [{"member_openid": member_id} for member_id in member_ids]
    }
    if next_index is not None:
        value["next_index"] = next_index
    return value


def test_official_platform_names_and_identity_fingerprint() -> None:
    assert is_qqofficial_platform("qq_official")
    assert is_qqofficial_platform("qq_official_webhook")
    assert not is_qqofficial_platform("aiocqhttp")
    first = group_baseline_fingerprint(
        "qq_official",
        "app-id-with-letters",
        {"C-GROUP-2", "C-GROUP-1"},
    )
    second = group_baseline_fingerprint(
        "qq_official",
        "app-id-with-letters",
        {"C-GROUP-1", "C-GROUP-2"},
    )
    assert first and first == second


@pytest.mark.asyncio
async def test_official_member_snapshot_pages_and_stability() -> None:
    bot = FakeBot(
        [
            page("member-a", next_index=1),
            page("member-b"),
            page("member-a", next_index=1),
            page("member-b"),
        ]
    )
    snapshot = await fetch_qqofficial_group_member_snapshot(
        bot,
        group_openid="group-openid",
        bot_identity="app-id",
    )
    assert snapshot.member_qq_ids == ("member-a", "member-b")
    assert len(bot.responses) == 0


@pytest.mark.asyncio
async def test_official_member_snapshot_rejects_duplicate_or_unstable_data() -> None:
    duplicate = FakeBot([page("member-a", "member-a")])
    with pytest.raises(GroupBaselineError, match="重复"):
        await fetch_qqofficial_group_member_snapshot(
            duplicate,
            group_openid="group-openid",
            bot_identity="app-id",
        )

    unstable = FakeBot([page("member-a"), page("member-b")])
    with pytest.raises(GroupBaselineError, match="不一致"):
        await fetch_qqofficial_group_member_snapshot(
            unstable,
            group_openid="group-openid",
            bot_identity="app-id",
        )


@pytest.mark.asyncio
async def test_member_api_prefers_get_and_falls_back_to_legacy_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Route:
        def __init__(self, method: str, path: str, **params: Any) -> None:
            self.method = method
            self.path = path
            self.params = params

    class Http:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def request(self, route: Route, **kwargs: Any) -> Any:
            self.calls.append((route.method, kwargs))
            if route.method == "GET":
                raise RuntimeError("请求方法非法")
            return page("member-a")

    botpy = types.ModuleType("botpy")
    http_module = types.ModuleType("botpy.http")
    http_module.Route = Route
    botpy.http = http_module
    monkeypatch.setitem(sys.modules, "botpy", botpy)
    monkeypatch.setitem(sys.modules, "botpy.http", http_module)

    http = Http()
    bot = types.SimpleNamespace(api=types.SimpleNamespace(_http=http))
    result = await _request_member_page(
        bot,
        group_openid="group-openid",
        after="0",
        timeout_seconds=1,
    )
    assert result["members"][0]["member_openid"] == "member-a"
    assert [method for method, _ in http.calls] == ["GET", "POST"]
    assert http.calls[0][1]["params"] == {"start_index": 0, "limit": 500}
    assert http.calls[1][1]["json"] == {"start_index": 0, "limit": 500}


@pytest.mark.asyncio
async def test_group_info_uses_official_get_endpoint_and_parses_catalog_fields() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class Route:
        def __init__(self, method: str, path: str, **params: Any) -> None:
            self.method = method
            self.path = path
            self.params = params

    class Http:
        async def request(self, route: Route, **kwargs: Any) -> Any:
            calls.append((route.method, kwargs))
            return {
                "group_openid": "group-openid",
                "group_name": "新人礼测试群",
                "group_number": "123456789",
                "member_count": 42,
            }

    class Api:
        _http = Http()

    botpy = types.ModuleType("botpy")
    http_module = types.ModuleType("botpy.http")
    http_module.Route = Route
    botpy.http = http_module
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setitem(sys.modules, "botpy", botpy)
        monkeypatch.setitem(sys.modules, "botpy.http", http_module)
        info = await fetch_qqofficial_group_info(
            types.SimpleNamespace(api=Api()),
            group_openid="group-openid",
        )
    finally:
        monkeypatch.undo()
    assert info.group_name == "新人礼测试群"
    assert info.qq_group_number == "123456789"
    assert info.member_count == 42
    assert calls == [("GET", {})]


@pytest.mark.asyncio
async def test_group_info_rejects_traditional_numeric_qq_group_number() -> None:
    with pytest.raises(GroupBaselineError, match="传统数字 QQ 群号"):
        await fetch_qqofficial_group_info(
            types.SimpleNamespace(),
            group_openid="123456789",
        )


def test_official_intents_preserve_existing_bits() -> None:
    bot = types.SimpleNamespace(intents=1 << 25)
    enable_qqofficial_group_member_intent(bot)
    assert bot.intents & (1 << 25)
    assert bot.intents & GROUP_MEMBER_EVENT_INTENT
    assert bot.intents & INTERACTION_EVENT_INTENT


def test_official_event_parser_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    class ConnectionState:
        pass

    botpy = types.ModuleType("botpy")
    connection = types.ModuleType("botpy.connection")
    connection.ConnectionState = ConnectionState
    botpy.connection = connection
    monkeypatch.setitem(sys.modules, "botpy", botpy)
    monkeypatch.setitem(sys.modules, "botpy.connection", connection)

    install_qqofficial_event_parsers()
    assert hasattr(ConnectionState, "parse_group_member_add")
    assert hasattr(ConnectionState, "parse_group_member_remove")

    dispatched: list[tuple[str, Any]] = []
    state = types.SimpleNamespace(
        _dispatch=lambda name, event: dispatched.append((name, event))
    )
    ConnectionState.parse_group_member_add(
        state,
        {
            "id": "event-1",
            "d": {
                "timestamp": 1784276757,
                "group_openid": "group-openid",
                "member_openid": "member-openid",
            },
        },
    )
    assert dispatched[0][0] == "group_member_add"
    assert dispatched[0][1].member_openid == "member-openid"
