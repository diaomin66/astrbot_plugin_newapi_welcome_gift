from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from newapi_gift.database import GiftDatabase
from newapi_gift.errors import ClaimConflictError
from newapi_gift.onebot import group_baseline_fingerprint
from tests.conftest import activate_group_security


async def prepare_reservation(
    database: GiftDatabase,
    *,
    site_key: str = "site-a",
    base_url: str = "https://a.example.com",
    qq_id: str = "20001",
    newapi_user_id: int = 10,
    group_id: str = "10001",
    platform_id: str = "adapter",
    initialize_site: bool = True,
    initialize_groups: bool = True,
) -> str:
    if initialize_site:
        await database.initialize_site(
            site_key=site_key,
            base_url=base_url,
            user_ids=[],
            captured_at=100,
        )
    if initialize_groups:
        fingerprint = await activate_group_security(
            database,
            groups=frozenset({group_id}),
            platform_id=platform_id,
            captured_at=200,
        )
    else:
        fingerprint = group_baseline_fingerprint(
            platform_id,
            "90001",
            {group_id},
        )
    await database.record_join(
        platform_id=platform_id,
        group_id=group_id,
        qq_id=qq_id,
        joined_at=300,
        eligible_until=1_000,
    )
    await database.get_or_create_challenge(
        site_key=site_key,
        newapi_user_id=newapi_user_id,
        platform_id=platform_id,
        group_id=group_id,
        qq_id=qq_id,
        code="NAG-ABC234",
        created_at=350,
        expires_at=900,
    )
    return fingerprint


@pytest.mark.asyncio
async def test_initial_member_is_globally_blocked_after_rejoin(
    database: GiftDatabase,
) -> None:
    await database.initialize_group_baseline_configuration(
        fingerprint=group_baseline_fingerprint(
            "adapter",
            "90001",
            {"10001", "10002"},
        ),
        platform_id="adapter",
        bot_self_id="90001",
        enabled_group_ids={"10001", "10002"},
        snapshots={
            "10001": ["90001", "20001"],
            "10002": ["90001", "20002"],
        },
        captured_at=100,
    )

    assert await database.is_group_baseline_member("20001")
    assert not await database.record_join(
        platform_id="adapter",
        group_id="10002",
        qq_id="20001",
        joined_at=200,
        eligible_until=800,
    )
    assert (
        await database.get_valid_join(
            platform_id="adapter",
            group_id="10002",
            qq_id="20001",
            now=300,
        )
        is None
    )


@pytest.mark.asyncio
async def test_cross_group_rejoin_never_renews_deadline(
    database: GiftDatabase,
) -> None:
    await activate_group_security(
        database,
        groups=frozenset({"10001", "10002"}),
        captured_at=100,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=200,
        eligible_until=500,
    )
    assert not await database.record_join(
        platform_id="adapter",
        group_id="10002",
        qq_id="20001",
        joined_at=400,
        eligible_until=1_000,
    )
    assert (
        await database.get_valid_join(
            platform_id="adapter",
            group_id="10002",
            qq_id="20001",
            now=450,
        )
        is None
    )
    assert (
        await database.get_valid_join(
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            now=501,
        )
        is None
    )


@pytest.mark.asyncio
async def test_qq_normalization_blocks_leading_zero_bypass(
    database: GiftDatabase,
) -> None:
    await activate_group_security(
        database,
        groups=frozenset({"10001"}),
        captured_at=100,
    )
    assert await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="0020001",
        joined_at=200,
        eligible_until=500,
    )
    assert not await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=300,
        eligible_until=800,
    )


@pytest.mark.asyncio
async def test_group_configuration_change_invalidates_old_reservation_context(
    database: GiftDatabase,
) -> None:
    old_fingerprint = await prepare_reservation(database)
    await database.initialize_group_baseline_configuration(
        fingerprint=group_baseline_fingerprint(
            "adapter",
            "90001",
            {"10001", "10002"},
        ),
        platform_id="adapter",
        bot_self_id="90001",
        enabled_group_ids={"10001", "10002"},
        snapshots={
            "10002": ["90001"],
        },
        captured_at=400,
    )

    with pytest.raises(ClaimConflictError, match="群成员基线"):
        await database.reserve_redemption(
            site_key="site-a",
            newapi_user_id=10,
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            amount_display="5",
            amount_quota=2_500_000,
            submitted_at=450,
            group_baseline_fingerprint=old_fingerprint,
        )


@pytest.mark.asyncio
async def test_reservation_requires_matching_unexpired_challenge(
    database: GiftDatabase,
) -> None:
    fingerprint = await prepare_reservation(database)
    await database.connection.execute("DELETE FROM challenges")

    with pytest.raises(ClaimConflictError, match="验证任务"):
        await database.reserve_redemption(
            site_key="site-a",
            newapi_user_id=10,
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            amount_display="5",
            amount_quota=2_500_000,
            submitted_at=400,
            group_baseline_fingerprint=fingerprint,
        )


@pytest.mark.asyncio
async def test_challenge_qq_lock_is_global_across_sites(
    database: GiftDatabase,
) -> None:
    await database.initialize_site(
        site_key="site-a",
        base_url="https://a.example.com",
        user_ids=[],
        captured_at=100,
    )
    await database.get_or_create_challenge(
        site_key="site-a",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-ABC234",
        created_at=200,
        expires_at=800,
    )
    await database.initialize_site(
        site_key="site-b",
        base_url="https://b.example.com",
        user_ids=[],
        captured_at=300,
    )

    with pytest.raises(ClaimConflictError):
        await database.get_or_create_challenge(
            site_key="site-b",
            newapi_user_id=20,
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            code="NAG-DEF567",
            created_at=400,
            expires_at=900,
        )


@pytest.mark.asyncio
async def test_granted_qq_lock_is_global_across_sites(
    database: GiftDatabase,
) -> None:
    fingerprint = await prepare_reservation(database)
    first = await database.reserve_redemption(
        site_key="site-a",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    await database.mark_granted(first.redemption_id, resolved_at=410)
    await database.initialize_site(
        site_key="site-b",
        base_url="https://b.example.com",
        user_ids=[],
        captured_at=500,
    )
    await database.get_or_create_challenge(
        site_key="site-b",
        newapi_user_id=20,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-DEF567",
        created_at=520,
        expires_at=800,
    )

    with pytest.raises(ClaimConflictError):
        await database.reserve_redemption(
            site_key="site-b",
            newapi_user_id=20,
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            amount_display="5",
            amount_quota=2_500_000,
            submitted_at=550,
            group_baseline_fingerprint=fingerprint,
        )


@pytest.mark.asyncio
async def test_two_database_connections_allow_only_one_reservation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "shared.db"
    first_db = GiftDatabase(path)
    second_db = GiftDatabase(path)
    await first_db.open()
    try:
        fingerprint = await prepare_reservation(first_db)
        await second_db.open()
        try:
            async def reserve(database: GiftDatabase):
                return await database.reserve_redemption(
                    site_key="site-a",
                    newapi_user_id=10,
                    platform_id="adapter",
                    group_id="10001",
                    qq_id="20001",
                    amount_display="5",
                    amount_quota=2_500_000,
                    submitted_at=400,
                    group_baseline_fingerprint=fingerprint,
                )

            results = await asyncio.gather(
                *(
                    reserve(first_db if index % 2 == 0 else second_db)
                    for index in range(40)
                ),
                return_exceptions=True,
            )
        finally:
            await second_db.close()
    finally:
        await first_db.close()

    assert sum(not isinstance(item, Exception) for item in results) == 1
    assert all(
        not isinstance(item, Exception) or isinstance(item, ClaimConflictError)
        for item in results
    )


@pytest.mark.asyncio
async def test_reserved_attempt_lock_is_never_released(
    database: GiftDatabase,
) -> None:
    fingerprint = await prepare_reservation(database)
    redemption = await database.reserve_redemption(
        site_key="site-a",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    with pytest.raises(ValueError, match="禁止释放"):
        await database.release_rejected(
            redemption.redemption_id,
            message="explicit rejection",
            updated_at=410,
        )

    assert await database.get_redemption(redemption.redemption_id) is not None
    row = await (
        await database.connection.execute(
            "SELECT status, last_error FROM redemption_attempts WHERE id = ?",
            (redemption.redemption_id,),
        )
    ).fetchone()
    assert row is not None
    assert row["status"] == "submitting"
    assert row["last_error"] == ""


@pytest.mark.asyncio
async def test_restart_recovers_submitting_without_unlocking(
    tmp_path: Path,
) -> None:
    path = tmp_path / "restart.db"
    first_db = GiftDatabase(path)
    await first_db.open()
    fingerprint = await prepare_reservation(first_db)
    redemption = await first_db.reserve_redemption(
        site_key="site-a",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    await first_db.close()

    second_db = GiftDatabase(path)
    await second_db.open()
    try:
        assert await second_db.recover_submitting_as_uncertain(
            recovered_at=500,
            minimum_age_seconds=0,
        ) == [redemption.redemption_id]
        record = await second_db.get_redemption(redemption.redemption_id)
        assert record is not None
        assert record.status == "uncertain"
        attempt = await (
            await second_db.connection.execute(
                "SELECT status FROM redemption_attempts WHERE id = ?",
                (redemption.redemption_id,),
            )
        ).fetchone()
        assert attempt is not None
        assert attempt["status"] == "uncertain"
    finally:
        await second_db.close()


@pytest.mark.asyncio
async def test_unknown_newer_schema_version_fails_closed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "future.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', '999')"
    )
    connection.commit()
    connection.close()

    database = GiftDatabase(path)
    with pytest.raises(RuntimeError, match="高于"):
        await database.open()


def create_legacy_database(path: Path, *, duplicate_qq: bool = False) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE sites (
            site_key TEXT PRIMARY KEY,
            base_url TEXT NOT NULL UNIQUE,
            initialized_at INTEGER NOT NULL,
            baseline_count INTEGER NOT NULL
        );
        CREATE TABLE redemptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_key TEXT NOT NULL,
            newapi_user_id INTEGER NOT NULL,
            platform_id TEXT NOT NULL,
            group_id TEXT NOT NULL,
            qq_id TEXT NOT NULL,
            amount_display TEXT NOT NULL,
            amount_quota INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('submitting', 'uncertain', 'granted')
            ),
            submitted_at INTEGER NOT NULL,
            resolved_at INTEGER,
            last_error TEXT NOT NULL DEFAULT '',
            audit_match_id INTEGER,
            UNIQUE (site_key, newapi_user_id),
            UNIQUE (site_key, qq_id)
        );
        """
    )
    connection.execute(
        """
        INSERT INTO sites(site_key, base_url, initialized_at, baseline_count)
        VALUES('site-a', 'https://a.example.com', 100, 0)
        """
    )
    connection.execute(
        """
        INSERT INTO redemptions(
            site_key, newapi_user_id, platform_id, group_id, qq_id,
            amount_display, amount_quota, status, submitted_at
        ) VALUES('site-a', 10, 'adapter', '10001', '20001',
                 '5', 2500000, 'granted', 200)
        """
    )
    if duplicate_qq:
        connection.execute(
            """
            INSERT INTO sites(site_key, base_url, initialized_at, baseline_count)
            VALUES('site-b', 'https://b.example.com', 100, 0)
            """
        )
        connection.execute(
            """
            INSERT INTO redemptions(
                site_key, newapi_user_id, platform_id, group_id, qq_id,
                amount_display, amount_quota, status, submitted_at
            ) VALUES('site-b', 20, 'adapter', '10001', '20001',
                     '5', 2500000, 'granted', 300)
            """
        )
    connection.commit()
    connection.close()


@pytest.mark.asyncio
async def test_legacy_database_migrates_attempt_history_and_global_lock(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy.db"
    create_legacy_database(path)

    database = GiftDatabase(path)
    await database.open()
    try:
        version = await (
            await database.connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            )
        ).fetchone()
        attempt = await (
            await database.connection.execute(
                "SELECT * FROM redemption_attempts WHERE id = 1"
            )
        ).fetchone()
        indexes = {
            row["name"]
            async for row in await database.connection.execute(
                "PRAGMA index_list(redemptions)"
            )
        }
        assert version is not None
        assert version["value"] == "4"
        assert attempt is not None
        assert attempt["status"] == "granted"
        assert "uq_redemptions_qq_global" in indexes
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_failed_legacy_migration_rolls_back_new_schema(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy-conflict.db"
    create_legacy_database(path, duplicate_qq=True)

    database = GiftDatabase(path)
    with pytest.raises(RuntimeError, match="重复 QQ"):
        await database.open()

    connection = sqlite3.connect(path)
    try:
        attempt_table = connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'redemption_attempts'
            """
        ).fetchone()
        version = connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        assert attempt_table is None
        assert version is None
        assert connection.execute(
            "SELECT COUNT(*) FROM redemptions"
        ).fetchone()[0] == 2
    finally:
        connection.close()
