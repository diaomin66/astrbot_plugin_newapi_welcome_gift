from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from .errors import GroupBaselineError
from .onebot import GroupMemberSnapshot

GROUP_SNAPSHOT_TIMEOUT_SECONDS = 20
GROUP_PAGE_SIZE = 500
GROUP_MEMBER_EVENT_INTENT = 1 << 24
INTERACTION_EVENT_INTENT = 1 << 26


@dataclass(frozen=True, slots=True)
class QQOfficialGroupEvent:
    """兼容当前 botpy 尚未建模的官方群成员事件。"""

    event_id: str
    timestamp: Any
    group_openid: str
    member_openid: str
    user_openid: str = ""
    join_request_id: str = ""
    username: str = ""


@dataclass(frozen=True, slots=True)
class QQOfficialGroupInfo:
    """官方 QQ 群基本信息；群 OpenID 是官方 API 的唯一稳定标识。"""

    group_openid: str
    group_name: str
    qq_group_number: str
    member_count: int | None
    raw: dict[str, Any]


def install_qqofficial_event_parsers() -> None:
    """为旧版 botpy 注册官方文档已公开但 SDK 尚未建模的群事件。"""
    try:
        from botpy.connection import ConnectionState
    except ImportError:
        return

    def build_parser(event_name: str):
        def parser(state: Any, payload: dict[str, Any]) -> None:
            data = payload.get("d") or {}
            if not isinstance(data, dict):
                data = {}
            event = QQOfficialGroupEvent(
                event_id=str(payload.get("id") or ""),
                timestamp=data.get("timestamp"),
                group_openid=str(data.get("group_openid") or ""),
                member_openid=str(data.get("member_openid") or ""),
                user_openid=str(data.get("user_openid") or ""),
                join_request_id=str(data.get("join_request_id") or ""),
                username=str(data.get("username") or ""),
            )
            state._dispatch(event_name, event)

        return parser

    for name in ("group_member_add", "group_member_remove", "group_join_request"):
        method_name = f"parse_{name}"
        if not hasattr(ConnectionState, method_name):
            setattr(ConnectionState, method_name, build_parser(name))


def enable_qqofficial_group_member_intent(bot: Any) -> None:
    """打开群成员事件和按钮交互事件，不覆盖已有 intent。"""
    if bot is None:
        return
    current = getattr(bot, "intents", None)
    if isinstance(current, int):
        bot.intents = current | GROUP_MEMBER_EVENT_INTENT | INTERACTION_EVENT_INTENT


def is_qqofficial_platform(name: str) -> bool:
    return str(name or "") in {"qq_official", "qq_official_webhook"}


async def fetch_qqofficial_group_info(
    bot: Any,
    *,
    group_openid: str,
    timeout_seconds: float = 10,
) -> QQOfficialGroupInfo:
    """通过官方 GET /v2/groups/{group_openid}/info 校验并读取群信息。"""
    normalized = str(group_openid or "").strip()
    if not normalized:
        raise GroupBaselineError("QQ 官方机器人群 OpenID 为空。")
    if normalized.isdigit():
        raise GroupBaselineError(
            "配置填入了传统数字 QQ 群号；QQ 官方机器人 API 必须使用 group_openid。"
        )

    async def request() -> Any:
        api = getattr(bot, "api", None)
        direct = getattr(api, "get_group_info", None)
        if callable(direct):
            return await direct(group_openid=normalized)
        try:
            from botpy.http import Route
        except ImportError as exc:
            raise GroupBaselineError(
                "当前 AstrBot 未提供 QQ 官方机器人 botpy，无法读取群信息。"
            ) from exc
        http = getattr(api, "_http", None)
        request_method = getattr(http, "request", None)
        if not callable(request_method):
            raise GroupBaselineError("QQ 官方机器人客户端不支持群信息 API。")
        route = Route(
            "GET",
            "/v2/groups/{group_openid}/info",
            group_openid=normalized,
        )
        return await request_method(route)

    try:
        value = await asyncio.wait_for(
            request(), timeout=max(float(timeout_seconds), 0.1)
        )
    except TimeoutError as exc:
        raise GroupBaselineError("QQ 官方机器人群信息 API 调用超时。") from exc
    except GroupBaselineError:
        raise
    except Exception as exc:
        raise GroupBaselineError(f"QQ 官方机器人群信息 API 调用失败：{exc}") from exc

    payload = value if isinstance(value, dict) else {}
    data = payload.get("data")
    if isinstance(data, dict):
        payload = data
    if not payload:
        raise GroupBaselineError("QQ 官方机器人群信息 API 返回空数据。")
    returned_openid = str(
        payload.get("group_openid")
        or payload.get("openid")
        or normalized
    ).strip()
    if returned_openid != normalized:
        raise GroupBaselineError("QQ 官方机器人群信息与配置的群 OpenID 不一致。")
    name = str(
        payload.get("group_name")
        or payload.get("name")
        or payload.get("groupName")
        or ""
    ).strip()
    number = _first_numeric_group_number(payload)
    member_count = _optional_int(
        payload.get("member_count")
        or payload.get("memberCount")
        or payload.get("group_member_num")
        or payload.get("member_num")
    )
    return QQOfficialGroupInfo(
        group_openid=normalized,
        group_name=name,
        qq_group_number=number,
        member_count=member_count,
        raw=dict(payload),
    )


async def fetch_qqofficial_group_member_snapshot(
    bot: Any,
    *,
    group_openid: str,
    bot_identity: str,
    timeout_seconds: float = GROUP_SNAPSHOT_TIMEOUT_SECONDS,
) -> GroupMemberSnapshot:
    group_openid = str(group_openid or "").strip()
    bot_identity = str(bot_identity or "").strip()
    if not group_openid:
        raise GroupBaselineError("QQ 官方机器人群 OpenID 为空，无法建立成员基线。")
    if not bot_identity:
        raise GroupBaselineError("QQ 官方机器人身份为空，无法建立成员基线。")

    first = await _fetch_members(
        bot,
        group_openid=group_openid,
        timeout_seconds=timeout_seconds,
    )
    await asyncio.sleep(0)
    second = await _fetch_members(
        bot,
        group_openid=group_openid,
        timeout_seconds=timeout_seconds,
    )
    if first != second:
        raise GroupBaselineError("QQ 官方机器人连续两次群成员快照不一致，已拒绝基线。")
    if not first:
        raise GroupBaselineError("QQ 官方机器人未返回完整的非空群成员列表。")
    return GroupMemberSnapshot(
        group_id=group_openid,
        member_qq_ids=first,
        reported_member_count=len(first),
    )


async def _fetch_members(
    bot: Any,
    *,
    group_openid: str,
    timeout_seconds: float,
) -> tuple[str, ...]:
    after = "0"
    all_ids: list[str] = []
    seen_after: set[str] = set()
    while True:
        response = await _request_member_page(
            bot,
            group_openid=group_openid,
            after=after,
            timeout_seconds=timeout_seconds,
        )
        items, next_after = _parse_member_page(response)
        if not items:
            break
        for item in items:
            member_id = _member_openid(item)
            if not member_id:
                raise GroupBaselineError("QQ 官方机器人群成员列表包含无效 member_openid。")
            all_ids.append(member_id)
        if not next_after or next_after in seen_after:
            break
        seen_after.add(next_after)
        after = next_after
        if len(all_ids) > 100_000:
            raise GroupBaselineError("QQ 官方机器人群成员列表超过安全上限。")
    unique_ids = tuple(sorted(set(all_ids)))
    if len(unique_ids) != len(all_ids):
        raise GroupBaselineError("QQ 官方机器人群成员列表包含重复 member_openid。")
    return unique_ids


async def _request_member_page(
    bot: Any,
    *,
    group_openid: str,
    after: str,
    timeout_seconds: float,
) -> Any:
    async def request() -> Any:
        api = getattr(bot, "api", None)
        direct = getattr(api, "get_group_members", None)
        if callable(direct):
            try:
                return await direct(
                    group_openid=group_openid,
                    start_index=int(after),
                    limit=GROUP_PAGE_SIZE,
                )
            except TypeError:
                # 兼容少数旧 SDK 使用 after 参数的本地封装。
                try:
                    return await direct(
                        group_openid=group_openid,
                        after=after,
                        limit=GROUP_PAGE_SIZE,
                    )
                except Exception as exc:
                    if not _is_method_error(exc):
                        raise
            except Exception as exc:
                if not _is_method_error(exc):
                    raise
        try:
            from botpy.http import Route
        except ImportError as exc:
            raise GroupBaselineError(
                "当前 AstrBot 未提供 QQ 官方机器人 botpy，无法读取群成员。"
            ) from exc
        http = getattr(api, "_http", None)
        request_method = getattr(http, "request", None)
        if not callable(request_method):
            raise GroupBaselineError("QQ 官方机器人客户端不支持群成员 API。")
        # 当前白名单服务实际接受 GET；旧版内邀接口曾使用 POST。
        get_route = Route(
            "GET",
            "/v2/groups/{group_openid}/members",
            group_openid=group_openid,
        )
        try:
            return await request_method(
                get_route,
                params={"start_index": int(after), "limit": GROUP_PAGE_SIZE},
            )
        except Exception as exc:
            if not _is_method_error(exc):
                raise
        post_route = Route(
            "POST",
            "/v2/groups/{group_openid}/members",
            group_openid=group_openid,
        )
        return await request_method(
            post_route,
            json={"start_index": int(after), "limit": GROUP_PAGE_SIZE},
        )

    try:
        return await asyncio.wait_for(request(), timeout=max(float(timeout_seconds), 0.1))
    except TimeoutError as exc:
        raise GroupBaselineError("QQ 官方机器人群成员 API 调用超时。") from exc
    except GroupBaselineError:
        raise
    except Exception as exc:
        raise GroupBaselineError(f"QQ 官方机器人群成员 API 调用失败：{exc}") from exc


def _parse_member_page(value: Any) -> tuple[list[Any], str]:
    if isinstance(value, list):
        return value, ""
    if not isinstance(value, dict):
        raise GroupBaselineError("QQ 官方机器人群成员 API 返回格式无效。")
    data = value.get("data")
    if isinstance(data, dict):
        items = data.get("members")
        if items is None:
            items = data.get("items")
        if items is None:
            items = data.get("data")
        next_after = _next_page_token(data)
    else:
        items = data
        if items is None:
            items = value.get("members")
        if items is None:
            items = value.get("items")
        next_after = _next_page_token(value)
    if items is None:
        items = value.get("members")
        if items is None:
            items = value.get("items")
    if not isinstance(items, list):
        raise GroupBaselineError("QQ 官方机器人群成员 API 缺少 members 列表。")
    return items, str(next_after if next_after is not None else "").strip()


def _next_page_token(value: dict[str, Any]) -> Any:
    for key in ("next_index", "next", "next_after", "next_token"):
        if key in value and value[key] is not None:
            return value[key]
    return None


def _member_openid(value: Any) -> str:
    if isinstance(value, dict):
        raw = (
            value.get("member_openid")
            or value.get("openid")
            or value.get("user_openid")
            or value.get("id")
        )
    else:
        raw = (
            getattr(value, "member_openid", None)
            or getattr(value, "openid", None)
            or getattr(value, "user_openid", None)
            or getattr(value, "id", None)
        )
    return str(raw or "").strip()


def _first_numeric_group_number(value: dict[str, Any]) -> str:
    for key in (
        "group_number",
        "qq_group_number",
        "qq_group_id",
        "group_code",
        "number",
        "group_id",
    ):
        candidate = str(value.get(key) or "").strip()
        if candidate.isdigit() and int(candidate) > 0:
            return candidate
    return ""


def _optional_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _is_method_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(
        marker in text
        for marker in (
            "请求方法非法",
            "method not allowed",
            "invalid method",
            "http 405",
            "status code: 405",
            "405 method",
            "http 404",
            "status code: 404",
            "404 not found",
            "route not found",
            "接口不存在",
            "资源不存在",
        )
    )
