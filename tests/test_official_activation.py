from __future__ import annotations

import time

import pytest

from newapi_gift.qqofficial import (
    GROUP_AND_C2C_EVENT_INTENT,
    GROUP_MEMBER_EVENT_INTENT,
    INTERACTION_EVENT_INTENT,
    enable_qqofficial_group_member_intent,
)


@pytest.mark.asyncio
async def test_official_group_activation_starts_eligibility_at_selected_time(database):
    await database.sync_group_activations(
        platform_id="qq_official",
        group_ids={"group-openid-1"},
        activated_at=1_000,
    )

    assert not await database.record_join(
        platform_id="qq_official",
        group_id="group-openid-1",
        qq_id="member-openid-before",
        joined_at=999,
        eligible_until=2_000,
    )
    assert await database.record_join(
        platform_id="qq_official",
        group_id="group-openid-1",
        qq_id="member-openid-after",
        joined_at=1_000,
        eligible_until=2_000,
    )
    assert not await database.record_join(
        platform_id="qq_official",
        group_id="group-openid-1",
        qq_id="member-openid-after",
        joined_at=1_100,
        eligible_until=2_100,
    )


def test_official_intents_include_group_messages_members_and_interactions():
    class FakeBot:
        intents = 1 << 8

    bot = FakeBot()
    enable_qqofficial_group_member_intent(bot)
    assert bot.intents & (1 << 8)
    assert bot.intents & GROUP_AND_C2C_EVENT_INTENT
    assert bot.intents & GROUP_MEMBER_EVENT_INTENT
    assert bot.intents & INTERACTION_EVENT_INTENT


@pytest.mark.asyncio
async def test_official_group_observation_is_page_discoverable(database):
    now = int(time.time())
    await database.record_official_group_observation(
        platform_id="qq_official",
        group_id="group-openid-1",
        group_name="新人礼测试群",
        event_kind="qqofficial_group_member_add",
        member_openid="member-openid-1",
        observed_at=now,
    )
    rows = await database.list_official_groups()
    assert rows[0]["group_id"] == "group-openid-1"
    assert rows[0]["group_name"] == "新人礼测试群"
    assert rows[0]["last_member_openid"] == "member-openid-1"
    assert rows[0]["active"] == 0


@pytest.mark.asyncio
async def test_official_openid_is_permanently_unique_after_claim(database):
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
        captured_at=100,
    )
    await database.sync_group_activations(
        platform_id="qq_official",
        group_ids={"group-openid-1"},
        activated_at=100,
    )
    assert await database.record_join(
        platform_id="qq_official",
        group_id="group-openid-1",
        qq_id="member-openid-1",
        joined_at=101,
        eligible_until=10_000,
    )
    redemption = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=2,
        platform_id="qq_official",
        group_id="group-openid-1",
        qq_id="member-openid-1",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=102,
        group_baseline_fingerprint="",
    )
    assert redemption.qq_id == "member-openid-1"
    conflict = await database.get_redemption_conflict(
        site_key="site",
        newapi_user_id=3,
        qq_id="member-openid-1",
    )
    assert conflict is not None
