from __future__ import annotations

import asyncio

import pytest

from newapi_gift.database import GiftDatabase
from newapi_gift.errors import ClaimConflictError
from tests.conftest import activate_group_security


@pytest.mark.asyncio
async def test_baseline_is_atomic_and_not_resynced_without_replace(
    database: GiftDatabase,
) -> None:
    site = await database.initialize_site(
        site_key="site-a",
        base_url="https://a.example.com",
        user_ids=[1, 2, 2, 3],
        captured_at=100,
    )
    assert site.baseline_count == 3
    assert await database.is_baseline_user("site-a", 2)

    same = await database.initialize_site(
        site_key="site-a",
        base_url="https://a.example.com",
        user_ids=[999],
        captured_at=200,
    )
    assert same.baseline_count == 3
    assert not await database.is_baseline_user("site-a", 999)

    replaced = await database.initialize_site(
        site_key="site-a",
        base_url="https://a.example.com",
        user_ids=[999],
        captured_at=300,
        replace=True,
    )
    assert replaced.baseline_count == 4
    assert await database.is_baseline_user("site-a", 999)
    assert await database.is_baseline_user("site-a", 2)


@pytest.mark.asyncio
async def test_join_notice_dedupes_and_tracks_window(database: GiftDatabase) -> None:
    await activate_group_security(
        database,
        groups=frozenset({"100"}),
        captured_at=900,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="200",
        joined_at=1_000,
        eligible_until=2_000,
    )
    assert not await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="200",
        joined_at=1_020,
        eligible_until=2_020,
    )
    assert await database.get_valid_join(
        platform_id="adapter",
        group_id="100",
        qq_id="200",
        now=1_999,
    )
    assert (
        await database.get_valid_join(
            platform_id="adapter",
            group_id="100",
            qq_id="200",
            now=2_001,
        )
        is None
    )
    assert not await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="200",
        joined_at=1_100,
        eligible_until=2_100,
    )


@pytest.mark.asyncio
async def test_concurrent_reservation_allows_only_one(database: GiftDatabase) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
    )
    fingerprint = await activate_group_security(
        database,
        groups=frozenset({"100"}),
        captured_at=900,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        joined_at=1_000,
        eligible_until=2_000,
    )
    async def reserve():
        return await database.reserve_redemption(
            site_key="site",
            newapi_user_id=100,
            platform_id="adapter",
            group_id="100",
            qq_id="20001",
            amount_display="5",
            amount_quota=2_500_000,
            submitted_at=1_100,
            group_baseline_fingerprint=fingerprint,
        )

    results = await asyncio.gather(
        *(reserve() for _ in range(20)),
        return_exceptions=True,
    )
    successes = [result for result in results if not isinstance(result, Exception)]
    conflicts = [result for result in results if isinstance(result, ClaimConflictError)]
    assert len(successes) == 1
    assert len(conflicts) == 19


@pytest.mark.asyncio
async def test_uncertain_record_stays_locked_until_manual_resolution(
    database: GiftDatabase,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
    )
    fingerprint = await activate_group_security(
        database,
        groups=frozenset({"100"}),
        captured_at=900,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        joined_at=1_000,
        eligible_until=2_000,
    )
    redemption = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=100,
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=1_100,
        group_baseline_fingerprint=fingerprint,
    )
    await database.mark_uncertain(redemption.redemption_id, message="timeout")
    conflict = await database.get_redemption_conflict(
        site_key="site",
        newapi_user_id=100,
        qq_id="20001",
    )
    assert conflict is not None
    assert conflict.status == "uncertain"

    await database.release_not_received(redemption.redemption_id)
    locked = await database.get_redemption_conflict(
        site_key="site",
        newapi_user_id=100,
        qq_id="20001",
    )
    assert locked is not None
    assert locked.status == "uncertain"


@pytest.mark.asyncio
async def test_reserved_submission_cannot_release_permanent_lock(
    database: GiftDatabase,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
    )
    fingerprint = await activate_group_security(
        database,
        groups=frozenset({"100"}),
        captured_at=900,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        joined_at=1_000,
        eligible_until=2_000,
    )
    redemption = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=100,
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=1_100,
        group_baseline_fingerprint=fingerprint,
    )
    with pytest.raises(ValueError, match="禁止释放"):
        await database.release_rejected(
            redemption.redemption_id,
            message="denied",
        )
    assert await database.get_redemption(redemption.redemption_id) is not None


@pytest.mark.asyncio
async def test_admin_unlock_removes_baselines_persists_exemptions_and_grants_qq(
    database: GiftDatabase,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[10, 11],
        captured_at=100,
    )
    first_fingerprint = await activate_group_security(
        database,
        groups=frozenset({"100"}),
        bot_self_id="90001",
        captured_at=100,
        snapshots={"100": ["20001", "99999"]},
    )

    result = await database.admin_unlock_baseline(
        kind="both",
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        newapi_user_id=10,
        operator="dashboard-admin",
        reason="人工复核确认是新注册账号",
        claim_window_days=7,
        unlocked_at=200,
    )
    assert result["group_removed"] == 1
    assert result["newapi_removed"] == 1
    assert not await database.is_group_baseline_member("20001")
    assert not await database.is_baseline_user("site", 10)
    join = await database.get_valid_join(
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        now=300,
    )
    assert join is not None

    replaced = await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[10, 11],
        captured_at=400,
        replace=True,
    )
    assert replaced.baseline_count == 1
    assert not await database.is_baseline_user("site", 10)
    assert await database.is_baseline_user("site", 11)

    refreshed_fingerprint = await activate_group_security(
        database,
        groups=frozenset({"100"}),
        bot_self_id="90002",
        captured_at=500,
        snapshots={"100": ["20001", "99999"]},
    )
    assert refreshed_fingerprint != first_fingerprint
    assert not await database.is_group_baseline_member("20001")

    redemption = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="100",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=600,
        group_baseline_fingerprint=refreshed_fingerprint,
    )
    assert redemption.newapi_user_id == 10
    with pytest.raises(ClaimConflictError):
        await database.reserve_redemption(
            site_key="site",
            newapi_user_id=11,
            platform_id="adapter",
            group_id="100",
            qq_id="20001",
            amount_display="5",
            amount_quota=2_500_000,
            submitted_at=601,
            group_baseline_fingerprint=refreshed_fingerprint,
        )
