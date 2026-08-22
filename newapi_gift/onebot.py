from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .errors import GroupBaselineError

GROUP_SNAPSHOT_TIMEOUT_SECONDS = 20


@dataclass(frozen=True, slots=True)
class GroupMemberSnapshot:
    group_id: str
    member_qq_ids: tuple[str, ...]
    reported_member_count: int


def group_baseline_fingerprint(
    platform_id: str,
    self_id: str | int,
    group_ids: list[str] | tuple[str, ...] | set[str] | frozenset[str],
) -> str:
    normalized_platform = str(platform_id).strip()
    normalized_self_id = str(self_id).strip()
    normalized_groups = sorted({str(group_id).strip() for group_id in group_ids})
    if (
        not normalized_platform
        or not normalized_self_id
        or not normalized_groups
        or any(not group_id for group_id in normalized_groups)
    ):
        return ""
    # QQ 官方机器人身份是 AppID/OpenID 字符串；旧 OneBot 身份仍兼容数字规范化。
    try:
        normalized_identity = str(int(normalized_self_id))
    except ValueError:
        normalized_identity = normalized_self_id
    payload = (
        normalized_platform
        + "\n"
        + normalized_identity
        + "\n"
        + "\n".join(normalized_groups)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def resolve_onebot_self_id(
    bot: Any,
    *,
    expected_self_id: str | int | None = None,
    timeout_seconds: float = GROUP_SNAPSHOT_TIMEOUT_SECONDS,
) -> str:
    login_result = await _call_with_timeout(
        bot,
        "get_login_info",
        timeout_seconds=timeout_seconds,
    )
    login_info = _unwrap_action_data(login_result)
    if not isinstance(login_info, dict):
        raise GroupBaselineError("OneBot 未返回可用的机器人登录信息。")
    numeric_self_id = _positive_int(login_info.get("user_id"))
    if numeric_self_id is None:
        raise GroupBaselineError("OneBot 登录信息缺少有效机器人 QQ。")
    if expected_self_id not in (None, ""):
        expected = _positive_int(expected_self_id)
        if expected is None or expected != numeric_self_id:
            raise GroupBaselineError("事件机器人 QQ 与 OneBot 当前登录账号不一致。")
    return str(numeric_self_id)


async def fetch_group_member_snapshot(
    bot: Any,
    *,
    group_id: str,
    self_id: str | int | None = None,
    timeout_seconds: float = GROUP_SNAPSHOT_TIMEOUT_SECONDS,
) -> GroupMemberSnapshot:
    try:
        numeric_group_id = int(group_id)
    except (TypeError, ValueError) as exc:
        raise GroupBaselineError("群号无效，无法建立成员基线。") from exc
    if numeric_group_id <= 0:
        raise GroupBaselineError("群号无效，无法建立成员基线。")

    routing: dict[str, Any] = {}
    try:
        numeric_self_id = int(self_id) if self_id not in (None, "") else 0
    except (TypeError, ValueError):
        numeric_self_id = 0
    if numeric_self_id > 0:
        routing["self_id"] = numeric_self_id
    else:
        numeric_self_id = int(
            await resolve_onebot_self_id(
                bot,
                timeout_seconds=timeout_seconds,
            )
        )
        routing["self_id"] = numeric_self_id

    group_before_result = await _call_with_timeout(
        bot,
        "get_group_info",
        timeout_seconds=timeout_seconds,
        group_id=numeric_group_id,
        no_cache=True,
        **routing,
    )
    first_member_result = await _call_with_timeout(
        bot,
        "get_group_member_list",
        timeout_seconds=timeout_seconds,
        group_id=numeric_group_id,
        no_cache=True,
        **routing,
    )
    await asyncio.sleep(0)
    second_member_result = await _call_with_timeout(
        bot,
        "get_group_member_list",
        timeout_seconds=timeout_seconds,
        group_id=numeric_group_id,
        no_cache=True,
        **routing,
    )
    group_after_result = await _call_with_timeout(
        bot,
        "get_group_info",
        timeout_seconds=timeout_seconds,
        group_id=numeric_group_id,
        no_cache=True,
        **routing,
    )
    first_members = _unwrap_action_data(first_member_result)
    second_members = _unwrap_action_data(second_member_result)
    group_before = _unwrap_action_data(group_before_result)
    group_after = _unwrap_action_data(group_after_result)
    if not isinstance(group_before, dict) or not isinstance(group_after, dict):
        raise GroupBaselineError("OneBot 未返回可校验的群信息。")

    reported_counts: list[int] = []
    for group_info in (group_before, group_after):
        reported_group_id = _positive_int(group_info.get("group_id"))
        if reported_group_id is not None and reported_group_id != numeric_group_id:
            raise GroupBaselineError("OneBot 群信息与请求群号不一致。")
        reported_count = _positive_int(group_info.get("member_count"))
        if reported_count is None:
            raise GroupBaselineError("OneBot 群信息缺少有效 member_count。")
        reported_counts.append(reported_count)
    if reported_counts[0] != reported_counts[1]:
        raise GroupBaselineError("抓取成员期间群人数发生变化，已拒绝不稳定快照。")
    reported_count = reported_counts[0]

    first_ids = _parse_member_ids(first_members, numeric_group_id)
    second_ids = _parse_member_ids(second_members, numeric_group_id)
    if first_ids != second_ids:
        raise GroupBaselineError("连续两次群成员快照不一致，已拒绝不稳定基线。")
    unique_ids = first_ids
    if len(unique_ids) != reported_count:
        raise GroupBaselineError(
            "群成员列表数量与 OneBot member_count 不一致，已拒绝提交不完整基线。"
        )
    if str(numeric_self_id) not in unique_ids:
        raise GroupBaselineError("群成员列表未包含机器人自身，无法证明快照完整。")
    return GroupMemberSnapshot(
        group_id=str(numeric_group_id),
        member_qq_ids=unique_ids,
        reported_member_count=reported_count,
    )


async def _call_with_timeout(
    bot: Any,
    action: str,
    *,
    timeout_seconds: float,
    **params: Any,
) -> Any:
    try:
        return await asyncio.wait_for(
            _call_onebot_action(bot, action, **params),
            timeout=max(float(timeout_seconds), 0.1),
        )
    except TimeoutError as exc:
        raise GroupBaselineError(f"OneBot {action} 调用超时。") from exc
    except GroupBaselineError:
        raise
    except Exception as exc:
        raise GroupBaselineError(f"OneBot {action} 调用失败：{exc}") from exc


async def _call_onebot_action(bot: Any, action: str, **params: Any) -> Any:
    candidates: list[Callable[..., Awaitable[Any]]] = []
    for owner in (bot, getattr(bot, "api", None)):
        call_action = getattr(owner, "call_action", None)
        if callable(call_action) and all(call_action is not item for item in candidates):
            candidates.append(call_action)
    if candidates:
        return await candidates[0](action, **params)

    direct = getattr(bot, action, None)
    if callable(direct):
        return await direct(**params)
    raise GroupBaselineError("当前 OneBot 客户端不支持 call_action。")


def _unwrap_action_data(value: Any) -> Any:
    if (
        isinstance(value, dict)
        and "data" in value
        and any(key in value for key in ("status", "retcode", "message", "wording"))
    ):
        return value.get("data")
    return value


def _parse_member_ids(value: Any, numeric_group_id: int) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise GroupBaselineError("OneBot 未返回完整的非空群成员列表。")
    member_ids: list[str] = []
    for item in value:
        if not isinstance(item, dict):
            raise GroupBaselineError("群成员列表包含无效条目。")
        item_group_id = _positive_int(item.get("group_id"))
        if item_group_id is not None and item_group_id != numeric_group_id:
            raise GroupBaselineError("群成员列表混入了其他群的数据。")
        user_id = _positive_int(item.get("user_id"))
        if user_id is None:
            raise GroupBaselineError("群成员列表包含无效 QQ。")
        member_ids.append(str(user_id))
    unique_ids = tuple(sorted(set(member_ids), key=int))
    if len(unique_ids) != len(member_ids):
        raise GroupBaselineError("群成员列表包含重复 QQ，无法证明快照完整。")
    return unique_ids


def _positive_int(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None
