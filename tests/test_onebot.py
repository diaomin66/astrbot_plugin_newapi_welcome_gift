from __future__ import annotations

import asyncio
from typing import Any

import pytest

from newapi_gift.errors import GroupBaselineError
from newapi_gift.onebot import fetch_group_member_snapshot


class FakeBot:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_action(self, action: str, **params: Any) -> Any:
        self.calls.append((action, params))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if callable(response):
            return await response()
        return response


def group_info(group_id: int = 10001, member_count: int = 2) -> dict[str, Any]:
    return {"group_id": group_id, "member_count": member_count}


def members(*user_ids: int, group_id: int = 10001) -> list[dict[str, int]]:
    return [
        {"group_id": group_id, "user_id": user_id}
        for user_id in user_ids
    ]


@pytest.mark.asyncio
async def test_group_snapshot_requires_two_identical_fresh_reads() -> None:
    bot = FakeBot(
        [
            group_info(),
            members(90001, 20001),
            members(20001, 90001),
            group_info(),
        ]
    )

    snapshot = await fetch_group_member_snapshot(
        bot,
        group_id="10001",
        self_id="90001",
    )

    assert snapshot.member_qq_ids == ("20001", "90001")
    assert [action for action, _ in bot.calls] == [
        "get_group_info",
        "get_group_member_list",
        "get_group_member_list",
        "get_group_info",
    ]
    assert all(call[1]["self_id"] == 90001 for call in bot.calls)
    assert all(call[1]["no_cache"] is True for call in bot.calls)


@pytest.mark.asyncio
async def test_group_snapshot_fetches_login_id_when_missing() -> None:
    bot = FakeBot(
        [
            {"user_id": 90001},
            group_info(),
            members(90001, 20001),
            members(90001, 20001),
            group_info(),
        ]
    )

    snapshot = await fetch_group_member_snapshot(bot, group_id="10001")

    assert snapshot.reported_member_count == 2
    assert bot.calls[0][0] == "get_login_info"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("responses", "message"),
    [
        (
            [
                group_info(),
                members(90001, 20001),
                members(90001, 20002),
                group_info(),
            ],
            "两次",
        ),
        (
            [
                group_info(member_count=3),
                members(90001, 20001),
                members(90001, 20001),
                group_info(member_count=3),
            ],
            "member_count",
        ),
        (
            [
                group_info(member_count=1),
                members(20001),
                members(20001),
                group_info(member_count=1),
            ],
            "机器人自身",
        ),
        (
            [
                group_info(),
                members(90001, 20001),
                members(90001, 20001, group_id=10002),
                group_info(),
            ],
            "其他群",
        ),
        (
            [
                group_info(),
                [
                    {"group_id": 10001, "user_id": 90001},
                    {"group_id": 10001, "user_id": 90001},
                ],
                [
                    {"group_id": 10001, "user_id": 90001},
                    {"group_id": 10001, "user_id": 90001},
                ],
                group_info(),
            ],
            "重复",
        ),
    ],
)
async def test_group_snapshot_rejects_unprovable_responses(
    responses: list[Any],
    message: str,
) -> None:
    bot = FakeBot(responses)
    with pytest.raises(GroupBaselineError, match=message):
        await fetch_group_member_snapshot(
            bot,
            group_id="10001",
            self_id="90001",
        )


@pytest.mark.asyncio
async def test_group_snapshot_timeout_fails_closed() -> None:
    async def slow() -> dict[str, int]:
        await asyncio.sleep(0.1)
        return group_info()

    bot = FakeBot([slow])
    with pytest.raises(GroupBaselineError, match="超时"):
        await fetch_group_member_snapshot(
            bot,
            group_id="10001",
            self_id="90001",
            timeout_seconds=0.01,
        )
