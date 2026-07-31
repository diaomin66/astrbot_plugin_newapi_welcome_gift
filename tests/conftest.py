from __future__ import annotations

from pathlib import Path

import pytest

from newapi_gift.config import GiftConfig
from newapi_gift.database import GiftDatabase
from newapi_gift.onebot import group_baseline_fingerprint


@pytest.fixture
def config(tmp_path: Path) -> GiftConfig:
    return GiftConfig.from_mapping(
        {
            "newapi_base_url": "https://newapi.example.com",
            "newapi_admin_pat": "admin-pat",
            "gift_amount": "5",
            "enabled_group_ids": ["10001", "10002"],
            "claim_keyword": "新人礼",
            "claim_window_days": 7,
            "verification_ttl_minutes": 10,
            "external_backup_dir": str(tmp_path / "external"),
            "backup_time": "03:00",
            "tls_verify": True,
        }
    )


@pytest.fixture
async def database(tmp_path: Path):
    db = GiftDatabase(tmp_path / "plugin.db")
    await db.open()
    try:
        yield db
    finally:
        await db.close()


async def activate_group_security(
    database: GiftDatabase,
    *,
    groups: set[str] | frozenset[str],
    platform_id: str = "adapter",
    bot_self_id: str = "90001",
    captured_at: int = 900,
    snapshots: dict[str, list[str]] | None = None,
) -> str:
    group_snapshots = snapshots or {
        group_id: ["999999"]
        for group_id in groups
    }
    fingerprint = group_baseline_fingerprint(platform_id, bot_self_id, groups)
    await database.initialize_group_baseline_configuration(
        fingerprint=fingerprint,
        platform_id=platform_id,
        bot_self_id=bot_self_id,
        enabled_group_ids=groups,
        snapshots=group_snapshots,
        captured_at=captured_at,
    )
    return fingerprint
