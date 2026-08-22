from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path

import pytest

from newapi_gift.config import GiftConfig
from newapi_gift.database import GiftDatabase
from newapi_gift.page_api import GiftPageApi, page_error_payload
from tests.conftest import activate_group_security


class FakePageClient:
    async def get_user_total(self) -> int:
        return 8


class CountingPageClient:
    def __init__(self) -> None:
        self.calls = 0

    async def get_user_total(self) -> int:
        self.calls += 1
        await asyncio.sleep(0.02)
        return 8


class FakePageService:
    ready = True
    connection_ok = True
    lock_reason = ""


async def insert_legacy_challenge(
    database: GiftDatabase,
    *,
    site_key: str,
    newapi_user_id: int,
    group_id: str,
    qq_id: str,
    code: str,
    created_at: int,
    expires_at: int,
) -> None:
    await database.connection.execute(
        """
        INSERT INTO challenges(
            site_key, newapi_user_id, platform_id, group_id, qq_id,
            code, created_at, expires_at
        ) VALUES (?, ?, 'adapter', ?, ?, ?, ?, ?)
        """,
        (
            site_key,
            newapi_user_id,
            group_id,
            qq_id,
            code,
            created_at,
            expires_at,
        ),
    )


async def seed_dashboard(database: GiftDatabase, tmp_path: Path) -> None:
    base = int(time.time())
    await database.initialize_site(
        site_key="site",
        base_url="https://newapi.example.com",
        user_ids=[1, 2, 3],
        captured_at=base - 10_000,
    )
    group_fingerprint = await activate_group_security(
        database,
        groups=frozenset({"10001", "10002"}),
        captured_at=base - 30_000,
    )
    await database.record_join(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        joined_at=base - 2_000,
        eligible_until=base + 20_000,
    )
    await database.mark_welcome_sent(
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        sent_at=base - 1_999,
    )
    await database.record_join(
        platform_id="adapter",
        group_id="10002",
        qq_id="20002",
        joined_at=base - 20_000,
        eligible_until=base - 1_500,
    )
    granted = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=4,
        platform_id="adapter",
        group_id="10001",
        qq_id="20001",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=base - 1_800,
        group_baseline_fingerprint=group_fingerprint,
    )
    await database.mark_granted(
        granted.redemption_id,
        resolved_at=base - 1_799,
    )
    uncertain = await database.reserve_redemption(
        site_key="site",
        newapi_user_id=5,
        platform_id="adapter",
        group_id="10002",
        qq_id="20002",
        amount_display="5",
        amount_quota=2_500_000,
        submitted_at=base - 1_700,
        group_baseline_fingerprint=group_fingerprint,
    )
    await database.mark_uncertain(
        uncertain.redemption_id,
        message="Bearer admin-pat NAG-ABC234",
        updated_at=base - 1_699,
    )
    await insert_legacy_challenge(
        database,
        site_key="site",
        newapi_user_id=6,
        group_id="10001",
        qq_id="20003",
        code="NAG-DEF567",
        created_at=base - 1_650,
        expires_at=base + 3_500,
    )
    backup_path = tmp_path / "backup.db"
    backup_path.write_bytes(b"backup")
    backup_path.with_suffix(".db.sha256").write_text("hash", encoding="ascii")
    await database.record_backup(
        kind="manual",
        local_path=str(backup_path),
        external_path=None,
        checksum="abc",
        success=True,
        message="ok",
        created_at=base - 1_600,
    )
    await database.connection.execute(
        """
        INSERT INTO audit_events(
            created_at, kind, site_key, newapi_user_id, qq_id,
            redemption_id, details
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            base - 1_500,
            "security_test",
            "site",
            5,
            "20002",
            uncertain.redemption_id,
            json.dumps(
                {
                    "authorization": "Bearer admin-pat",
                    "message": "验证码 NAG-ABC234",
                },
                ensure_ascii=False,
            ),
        ),
    )


def build_page_api(
    *,
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> GiftPageApi:
    return GiftPageApi(
        database_provider=lambda: database,
        client_provider=lambda: FakePageClient(),  # type: ignore[arg-type]
        service_provider=lambda: FakePageService(),  # type: ignore[arg-type]
        config_provider=lambda: config,
        data_dir_provider=lambda: tmp_path,
        config_error_provider=lambda: "",
        plugin_version="1.0.0",
    )


@pytest.mark.asyncio
async def test_dashboard_overview_contains_complete_operational_totals(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    page_api = build_page_api(database=database, config=config, tmp_path=tmp_path)

    overview = await page_api.overview(refresh_remote=True)

    assert overview["ready"] is True
    assert overview["remote"]["user_total"] == 8
    assert overview["counts"]["baseline"] == 3
    assert overview["counts"]["joins"] == 2
    assert overview["counts"]["granted"] == 1
    assert overview["counts"]["uncertain"] == 1
    assert overview["counts"]["granted_quota"] == 2_500_000
    assert overview["counts"]["granted_amount_display"] == "5"
    assert overview["counts"]["new_users_since_baseline_estimate"] == 5
    assert overview["database"]["quick_check"] == "ok"
    assert overview["database"]["constraints_ok"] is True
    assert overview["group_security"]["ready"] is True
    assert overview["group_security"]["configured_groups"] == 2
    assert overview["group_security"]["initialized_groups"] == 2
    assert overview["group_security"]["member_rows"] == 2
    assert overview["group_security"]["unique_members"] == 1
    assert overview["backups"]["latest"]["local_exists"] is True
    assert overview["configuration"]["gift_quota"] == 2_500_000
    assert "verification_ttl_minutes" not in overview["configuration"]
    assert "admin_pat" not in json.dumps(overview, ensure_ascii=False).lower()
    assert "admin-pat" not in json.dumps(overview, ensure_ascii=False)
    assert "NAG-ABC234" not in json.dumps(overview, ensure_ascii=False)


@pytest.mark.asyncio
async def test_dashboard_tables_filter_paginate_and_hide_challenge_code(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    page_api = build_page_api(database=database, config=config, tmp_path=tmp_path)

    redemptions = await page_api.table(
        {
            "dataset": "redemptions",
            "status": "granted",
            "page": 1,
            "page_size": 10,
        }
    )
    assert redemptions["total"] == 1
    assert redemptions["items"][0]["newapi_user_id"] == 4

    joins = await page_api.table(
        {
            "dataset": "joins",
            "state": "active",
            "page": 1,
            "page_size": 10,
        }
    )
    assert joins["total"] == 1
    assert joins["items"][0]["qq_id"] == "20001"
    assert joins["items"][0]["claim_status"] == "granted"

    challenges = await page_api.table(
        {
            "dataset": "challenges",
            "page": 1,
            "page_size": 10,
        }
    )
    assert challenges["total"] == 1
    assert all("code" not in item for item in challenges["items"])

    group_baselines = await page_api.table(
        {
            "dataset": "group_baselines",
            "page": 1,
            "page_size": 10,
        }
    )
    assert group_baselines["total"] == 2
    assert all(
        item["active_configuration"]
        for item in group_baselines["items"]
    )

    group_members = await page_api.table(
        {
            "dataset": "group_members",
            "page": 1,
            "page_size": 10,
        }
    )
    assert group_members["total"] == 2
    assert {
        item["eligibility_state"]
        for item in group_members["items"]
    } == {"permanent_blocked"}
    assert all(
        item["block_scope"] == "plugin_global"
        for item in group_members["items"]
    )

    permanent_locks = await page_api.table(
        {
            "dataset": "permanent_locks",
            "qq_id": "20001",
            "amount_display": "5",
            "amount_quota": "2500000",
            "page": 1,
            "page_size": 10,
        }
    )
    assert permanent_locks["total"] == 1
    permanent_lock = permanent_locks["items"][0]
    assert permanent_lock["newapi_user_id"] == 4
    assert permanent_lock["base_url"] == "https://newapi.example.com"
    assert permanent_lock["lock_token"]
    assert permanent_lock["first_recorded_at"] > 0

    audit = await page_api.table(
        {
            "dataset": "audit",
            "kind": "security_test",
            "page": 1,
            "page_size": 10,
        }
    )
    payload = json.dumps(audit, ensure_ascii=False)
    assert "admin-pat" not in payload
    assert "NAG-ABC234" not in payload
    assert "[已隐藏]" in payload


@pytest.mark.asyncio
async def test_dashboard_csv_exports_all_filtered_rows(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    page_api = build_page_api(database=database, config=config, tmp_path=tmp_path)

    exported = await page_api.export(
        {
            "dataset": "redemptions",
            "group_id": "10001",
        }
    )

    assert exported["rows"] == 1
    assert exported["content"].startswith("\ufeff记录ID,永久锁标识,站点")
    assert "20001" in exported["content"]
    assert "20002" not in exported["content"]

    locks_export = await page_api.export(
        {
            "dataset": "permanent_locks",
            "newapi_user_id": "4",
        }
    )
    assert locks_export["rows"] == 1
    assert "永久锁标识,站点,站点指纹,New API ID" in locks_export["content"]
    assert "20001" in locks_export["content"]


@pytest.mark.asyncio
async def test_dashboard_admin_unlock_requires_confirmation_and_is_audited(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    page_api = build_page_api(database=database, config=config, tmp_path=tmp_path)

    with pytest.raises(ValueError, match="确认解锁"):
        await page_api.admin_unlock(
            {
                "kind": "newapi_user",
                "platform_id": "adapter",
                "group_id": "10001",
                "qq_id": "20004",
                "newapi_user_id": "1",
                "reason": "人工复核",
            },
            operator="dashboard-admin",
        )

    result = await page_api.admin_unlock(
        {
            "kind": "newapi_user",
            "platform_id": "adapter",
            "group_id": "10001",
            "qq_id": "20004",
            "newapi_user_id": "1",
            "reason": "人工复核确认",
            "confirmation": "确认解锁",
        },
        operator="dashboard-admin",
    )
    assert result["success"] is True
    rows = await page_api.table(
        {"dataset": "baseline_exemptions", "page": 1, "page_size": 10}
    )
    assert rows["total"] == 1
    assert rows["items"][0]["qq_id"] == "20004"
    assert rows["items"][0]["newapi_user_id"] == 1


@pytest.mark.asyncio
async def test_dashboard_final_boundary_redacts_secrets_everywhere(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    secret_config = replace(
        config,
        welcome_template=(
            "admin-pat api_key=another-secret "
            "cookie=session-value Bearer admin-pat "
            "accessToken=AT-SECRET refreshToken=RT-SECRET "
            "clientSecret=CS-SECRET api-key=AK-SECRET "
            "Authorization: Basic ABCDEF"
        ),
    )
    page_api = build_page_api(
        database=database,
        config=secret_config,
        tmp_path=tmp_path,
    )

    overview = await page_api.overview(refresh_remote=True)
    payload = json.dumps(overview, ensure_ascii=False)

    assert "admin-pat" not in payload
    assert "another-secret" not in payload
    assert "session-value" not in payload
    assert "AT-SECRET" not in payload
    assert "RT-SECRET" not in payload
    assert "CS-SECRET" not in payload
    assert "AK-SECRET" not in payload
    assert "ABCDEF" not in payload
    assert "[已隐藏]" in payload or "[敏感凭据已隐藏]" in payload


@pytest.mark.asyncio
async def test_csv_export_neutralizes_spreadsheet_formulas(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    await database.record_backup(
        kind="manual",
        local_path="",
        external_path="",
        checksum="",
        success=False,
        message=" \t=HYPERLINK(\"https://example.com\")",
        created_at=int(time.time()),
    )
    page_api = build_page_api(
        database=database,
        config=config,
        tmp_path=tmp_path,
    )

    exported = await page_api.export({"dataset": "backups"})

    assert "' \t=HYPERLINK" in exported["content"]


@pytest.mark.asyncio
async def test_remote_total_refresh_is_single_flight_and_keeps_checked_time(
    database: GiftDatabase,
    config: GiftConfig,
    tmp_path: Path,
) -> None:
    await seed_dashboard(database, tmp_path)
    client = CountingPageClient()
    page_api = GiftPageApi(
        database_provider=lambda: database,
        client_provider=lambda: client,  # type: ignore[arg-type]
        service_provider=lambda: FakePageService(),  # type: ignore[arg-type]
        config_provider=lambda: config,
        data_dir_provider=lambda: tmp_path,
        config_error_provider=lambda: "",
        plugin_version="1.0.0",
    )

    results = await asyncio.gather(
        *(page_api.overview(refresh_remote=True) for _ in range(8))
    )

    assert client.calls == 1
    checked_at = results[0]["remote"]["checked_at"]
    assert all(item["remote"]["checked_at"] == checked_at for item in results)
    cached = await page_api.overview(refresh_remote=False)
    assert cached["remote"]["checked_at"] == checked_at
    assert cached["remote"]["cached"] is True


def test_unknown_page_error_does_not_echo_internal_exception() -> None:
    payload, status = page_error_payload(
        RuntimeError("Bearer secret-value database C:\\private\\db.sqlite")
    )

    assert status == 503
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "secret-value" not in serialized
    assert "C:\\private" not in serialized
