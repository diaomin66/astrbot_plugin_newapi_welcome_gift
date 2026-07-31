from __future__ import annotations

import asyncio
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from newapi_gift.config import normalize_base_url
from newapi_gift.database import GiftDatabase, Redemption
from newapi_gift.errors import ClaimConflictError, NewApiError
from newapi_gift.messages import SQLITE_INT64_MAX, parse_claim_message
from newapi_gift.onebot import group_baseline_fingerprint
from newapi_gift.security import (
    is_dashboard_session,
    validate_notice_timestamp,
)
from newapi_gift.service import GiftService, _quota_text_matches
from tests.conftest import activate_group_security
from tests.test_service import FakeClient, user


class At:
    def __init__(self, qq: str) -> None:
        self.qq = qq


class Plain:
    def __init__(self, text: str) -> None:
        self.text = text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://Example.COM:443/", "https://example.com"),
        ("https://example.com./", "https://example.com"),
        ("http://127.0.0.1:80", "http://127.0.0.1"),
    ],
)
def test_site_url_aliases_are_canonicalized(value: str, expected: str) -> None:
    assert normalize_base_url(value) == expected


def test_claim_parser_rejects_values_outside_sqlite_int64() -> None:
    valid = parse_claim_message(
        [At("90001"), Plain(f"新人礼 {SQLITE_INT64_MAX}")],
        self_id="90001",
        keyword="新人礼",
    )
    too_large = parse_claim_message(
        [At("90001"), Plain(f"新人礼 {SQLITE_INT64_MAX + 1}")],
        self_id="90001",
        keyword="新人礼",
    )
    huge = parse_claim_message(
        [At("90001"), Plain("新人礼 " + "9" * 10_000)],
        self_id="90001",
        keyword="新人礼",
    )

    assert valid.user_id == SQLITE_INT64_MAX
    assert too_large.user_id is None and too_large.error
    assert huge.user_id is None and huge.error


@pytest.mark.asyncio
async def test_group_configuration_reuses_only_still_enabled_groups(
    database: GiftDatabase,
) -> None:
    first = group_baseline_fingerprint(
        "adapter",
        "90001",
        {"10001"},
    )
    await database.initialize_group_baseline_configuration(
        fingerprint=first,
        platform_id="adapter",
        bot_self_id="90001",
        enabled_group_ids={"10001"},
        snapshots={"10001": ["90001", "20001"]},
        captured_at=100,
    )

    second = group_baseline_fingerprint(
        "adapter",
        "90001",
        {"10001", "10002"},
    )
    await database.initialize_group_baseline_configuration(
        fingerprint=second,
        platform_id="adapter",
        bot_self_id="90001",
        enabled_group_ids={"10001", "10002"},
        snapshots={"10002": ["90001", "20002"]},
        captured_at=200,
    )

    old_group = await database.get_group_baseline(
        platform_id="adapter",
        group_id="10001",
    )
    new_group = await database.get_group_baseline(
        platform_id="adapter",
        group_id="10002",
    )
    assert old_group is not None and old_group.initialized_at == 100
    assert new_group is not None and new_group.initialized_at == 200
    assert await database.is_group_baseline_member("20001")
    assert await database.is_group_baseline_member("20002")


@pytest.mark.asyncio
async def test_changing_bot_qq_requires_fresh_snapshot_for_every_group(
    database: GiftDatabase,
) -> None:
    await activate_group_security(
        database,
        groups=frozenset({"10001", "10002"}),
        bot_self_id="90001",
        captured_at=100,
    )
    fingerprint = group_baseline_fingerprint(
        "adapter",
        "90002",
        {"10001", "10002"},
    )

    with pytest.raises(ValueError, match="身份变化"):
        await database.initialize_group_baseline_configuration(
            fingerprint=fingerprint,
            platform_id="adapter",
            bot_self_id="90002",
            enabled_group_ids={"10001", "10002"},
            snapshots={"10002": ["90002"]},
            captured_at=200,
        )

    await database.initialize_group_baseline_configuration(
        fingerprint=fingerprint,
        platform_id="adapter",
        bot_self_id="90002",
        enabled_group_ids={"10001", "10002"},
        snapshots={
            "10001": ["90002", "30001"],
            "10002": ["90002", "30002"],
        },
        captured_at=200,
    )
    metadata = await database.get_active_group_baseline_metadata()
    assert metadata["bot_self_id"] == "90002"
    assert await database.is_group_baseline_member("30001")


@pytest.mark.asyncio
async def test_old_business_snapshot_cannot_erase_permanent_lock(
    tmp_path: Path,
) -> None:
    path = tmp_path / "business.db"
    old_snapshot = tmp_path / "old.db"
    first = GiftDatabase(path)
    await first.open()
    fingerprint = await activate_group_security(
        first,
        groups=frozenset({"10001"}),
        captured_at=100,
    )
    await first.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
        captured_at=100,
    )
    await first.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=200,
        eligible_until=2_000,
    )
    await first.get_or_create_challenge(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-ABC234",
        created_at=300,
        expires_at=1_000,
    )
    await first.close()
    shutil.copy2(path, old_snapshot)

    second = GiftDatabase(path)
    await second.open()
    redemption = await second.reserve_redemption(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    await second.mark_granted(redemption.redemption_id, resolved_at=410)
    await second.close()

    shutil.copy2(old_snapshot, path)
    restored = GiftDatabase(path)
    await restored.open()
    try:
        lock = await restored.get_redemption(1)
        assert lock is not None
        assert lock.status == "uncertain"
        with pytest.raises(ClaimConflictError):
            await restored.reserve_redemption(
                site_key="site",
                newapi_user_id=10,
                platform_id="adapter",
                group_id="10001",
                qq_id="20001",
                amount_display="5",
                amount_quota=2_500_000,
                submitted_at=500,
                group_baseline_fingerprint=fingerprint,
            )
    finally:
        await restored.close()


@pytest.mark.asyncio
async def test_external_permanent_ledger_failure_blocks_quota_stage(
    tmp_path: Path,
) -> None:
    external_file = tmp_path / "not-a-directory"
    external_file.write_text("blocked", encoding="utf-8")
    database = GiftDatabase(
        tmp_path / "business.db",
        external_ledger_dir=external_file,
    )
    await database.open()
    try:
        fingerprint = await activate_group_security(
            database,
            groups=frozenset({"10001"}),
            captured_at=100,
        )
        await database.initialize_site(
            site_key="site",
            base_url="https://example.com",
            user_ids=[],
            captured_at=100,
        )
        await database.record_join(
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            joined_at=200,
            eligible_until=2_000,
        )
        await database.get_or_create_challenge(
            site_key="site",
            newapi_user_id=10,
            platform_id="adapter",
            group_id="10001",
            qq_id="20001",
            code="NAG-ABC234",
            created_at=300,
            expires_at=1_000,
        )

        with pytest.raises(ClaimConflictError, match="安全账本"):
            await database.reserve_redemption(
                site_key="site",
                newapi_user_id=10,
                platform_id="adapter",
                group_id="10001",
                qq_id="20001",
                amount_display="5",
                amount_quota=2_500_000,
                submitted_at=400,
                group_baseline_fingerprint=fingerprint,
            )
        record = await database.get_redemption(1)
        assert record is not None and record.status == "uncertain"
    finally:
        await database.close()


class BlockingClient(FakeClient):
    def __init__(self) -> None:
        super().__init__({})
        self.lookup_started = asyncio.Event()
        self.lookup_release = asyncio.Event()

    async def get_user(self, user_id: int):
        self.lookup_started.set()
        await self.lookup_release.wait()
        return await super().get_user(user_id)


@pytest.mark.asyncio
async def test_site_rebuild_waits_for_in_flight_claim(
    database: GiftDatabase,
    config,
) -> None:
    client = BlockingClient()
    service = GiftService(
        config=config,
        database=database,
        client=client,  # type: ignore[arg-type]
    )
    await service.initialize()
    await activate_group_security(
        database,
        groups=config.enabled_group_ids,
        captured_at=100,
    )
    assert service.active_site is not None
    client.users[2] = replace(
        user(2, display_name="NAG-ABC234"),
        created_at=service.active_site.initialized_at + 1,
    )
    await service.record_join(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        joined_at=200,
    )
    await database.get_or_create_challenge(
        site_key=config.site_key,
        newapi_user_id=2,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-ABC234",
        created_at=300,
        expires_at=1_000,
    )

    claim = asyncio.create_task(
        service.handle_claim(
            platform_id="adapter",
            bot_self_id="90001",
            group_id="10001",
            qq_id="20001",
            newapi_user_id=2,
            now=400,
        )
    )
    await client.lookup_started.wait()
    rebuild = asyncio.create_task(service.rebuild_and_activate_site())
    await asyncio.sleep(0)
    assert not rebuild.done()

    client.lookup_release.set()
    outcome = await claim
    await rebuild
    assert outcome.code == "granted"
    assert client.add_calls == [(2, config.gift_quota)]


def test_notice_timestamp_rejects_stale_future_and_invalid_replays() -> None:
    assert validate_notice_timestamp(
        999,
        received_at=1_000,
        max_skew_seconds=300,
    ) == (999, "")
    assert validate_notice_timestamp(
        500,
        received_at=1_000,
        max_skew_seconds=300,
    ) == (500, "stale_or_future_event")
    assert validate_notice_timestamp(
        1_500,
        received_at=1_000,
        max_skew_seconds=300,
    ) == (1_500, "stale_or_future_event")
    assert validate_notice_timestamp(
        "bad",
        received_at=1_000,
        max_skew_seconds=300,
    ) == (None, "invalid_event_time")


def test_page_access_rejects_open_api_keys() -> None:
    assert is_dashboard_session("admin")
    assert not is_dashboard_session("")
    assert not is_dashboard_session("api_key:123")


@pytest.mark.asyncio
async def test_future_schema_rejection_does_not_change_journal_mode(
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
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    connection.close()

    database = GiftDatabase(path)
    with pytest.raises(RuntimeError, match="高于"):
        await database.open()

    check = sqlite3.connect(path)
    try:
        assert check.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    finally:
        check.close()


@pytest.mark.asyncio
async def test_missing_business_lock_is_rebuilt_from_attempt_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "rebuild.db"
    database = GiftDatabase(path)
    await database.open()
    fingerprint = await activate_group_security(
        database,
        groups=frozenset({"10001"}),
        captured_at=100,
    )
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
        captured_at=100,
    )
    await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=200,
        eligible_until=2_000,
    )
    await database.get_or_create_challenge(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-ABC234",
        created_at=300,
        expires_at=1_000,
    )
    redemption = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    await database.mark_granted(redemption.redemption_id, resolved_at=410)
    await database.close()

    raw = sqlite3.connect(path)
    raw.execute("PRAGMA foreign_keys=OFF")
    raw.execute("DELETE FROM redemptions")
    raw.commit()
    raw.close()
    for suffix in ("", "-wal", "-shm"):
        Path(str(path.with_name("newapi_gift_permanent_locks.db")) + suffix).unlink(
            missing_ok=True
        )

    restored = GiftDatabase(path)
    await restored.open()
    try:
        lock = await restored.get_redemption(redemption.redemption_id)
        assert lock is not None and lock.status == "granted"
    finally:
        await restored.close()


@pytest.mark.asyncio
async def test_lock_attempt_identity_mismatch_fails_closed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mismatch.db"
    database = GiftDatabase(path)
    await database.open()
    fingerprint = await activate_group_security(
        database,
        groups=frozenset({"10001"}),
        captured_at=100,
    )
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[],
        captured_at=100,
    )
    await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=200,
        eligible_until=2_000,
    )
    await database.get_or_create_challenge(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        code="NAG-ABC234",
        created_at=300,
        expires_at=1_000,
    )
    await database.reserve_redemption(
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=400,
        group_baseline_fingerprint=fingerprint,
    )
    await database.close()

    raw = sqlite3.connect(path)
    raw.execute("UPDATE redemption_attempts SET qq_id = '29999' WHERE id = 1")
    raw.commit()
    raw.close()

    broken = GiftDatabase(path)
    with pytest.raises(RuntimeError, match="不一致"):
        await broken.open()


@pytest.mark.asyncio
async def test_spoofed_unique_index_definition_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "index.db"
    database = GiftDatabase(path)
    await database.open()
    await database.close()

    raw = sqlite3.connect(path)
    raw.execute("DROP INDEX uq_redemptions_site_user")
    raw.execute(
        "CREATE INDEX uq_redemptions_site_user ON redemptions(site_key)"
    )
    raw.commit()
    raw.close()

    broken = GiftDatabase(path)
    with pytest.raises(RuntimeError, match="唯一索引"):
        await broken.open()


def test_audit_quota_matching_is_strict_by_display_mode() -> None:
    redemption = Redemption(
        redemption_id=1,
        lock_token="lock",
        site_key="site",
        newapi_user_id=10,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        status="uncertain",
        submitted_at=100,
        resolved_at=None,
        last_error="",
        audit_match_id=None,
        audit_match_request_id=None,
    )
    assert _quota_text_matches("$5", redemption, quota_display_type="USD")
    assert _quota_text_matches(
        "2500000 tokens",
        redemption,
        quota_display_type="TOKENS",
    )
    assert not _quota_text_matches(
        "quota $5 target 10",
        redemption,
        quota_display_type="USD",
    )
    assert not _quota_text_matches(
        "¥36",
        redemption,
        quota_display_type="CNY",
    )
    assert not _quota_text_matches(
        "CUSTOM5",
        redemption,
        quota_display_type="CUSTOM",
    )


@pytest.mark.asyncio
async def test_service_never_persists_or_exposes_pat_from_upstream_errors(
    database: GiftDatabase,
    config,
) -> None:
    class BrokenHealth(FakeClient):
        async def healthcheck(self) -> None:
            raise NewApiError(
                "Authorization: Bearer admin-pat accessToken=AT-SECRET"
            )

    service = GiftService(
        config=config,
        database=database,
        client=BrokenHealth({}),  # type: ignore[arg-type]
    )
    await service.initialize()

    assert "admin-pat" not in service.lock_reason
    assert "AT-SECRET" not in service.lock_reason
