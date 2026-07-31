from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from newapi_gift.backup import (
    BackupManager,
    _create_verified_snapshot,
    _prune_daily_backups,
)
from newapi_gift.database import GiftDatabase
from newapi_gift.errors import BackupError


@pytest.mark.asyncio
async def test_verified_backup_can_restore_database(
    database: GiftDatabase,
    tmp_path: Path,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[1, 2, 3],
    )
    local = tmp_path / "local"
    external = tmp_path / "external"
    manager = BackupManager(
        database,
        local_dir=local,
        external_dir=external,
        backup_hour=3,
        backup_minute=0,
    )
    result = await manager.create_backup(kind="daily")

    assert result.local_path.exists()
    assert result.external_path and result.external_path.exists()
    assert (external / "monthly" / f"newapi-gift-{datetime.now():%Y-%m}.db").exists()
    digest = hashlib.sha256(result.local_path.read_bytes()).hexdigest()
    assert digest == result.checksum

    restored = sqlite3.connect(result.local_path)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT baseline_count FROM sites").fetchone()[0] == 3
    finally:
        restored.close()


def test_daily_retention_keeps_latest_30_with_checksums(tmp_path: Path) -> None:
    for index in range(35):
        path = tmp_path / f"newapi-gift-daily-{index:02d}.db"
        path.write_bytes(str(index).encode())
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(".db.sha256").write_text(
            f"{checksum}  {path.name}\n",
            encoding="ascii",
        )
        timestamp = 1_000 + index
        path.touch()
        path.with_suffix(".db.sha256").touch()
        import os

        os.utime(path, (timestamp, timestamp))
        os.utime(path.with_suffix(".db.sha256"), (timestamp, timestamp))

    _prune_daily_backups(tmp_path, 30)
    remaining = sorted(tmp_path.glob("*.db"))
    assert len(remaining) == 30
    assert not (tmp_path / "newapi-gift-daily-00.db").exists()
    assert (tmp_path / "newapi-gift-daily-34.db").exists()


@pytest.mark.asyncio
async def test_corrupt_monthly_backup_is_repaired(
    database: GiftDatabase,
    tmp_path: Path,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[1],
    )
    manager = BackupManager(
        database,
        local_dir=tmp_path / "local",
        external_dir=tmp_path / "external",
        backup_hour=3,
        backup_minute=0,
    )
    await manager.create_backup(kind="daily")
    monthly = (
        tmp_path
        / "external"
        / "monthly"
        / f"newapi-gift-{datetime.now():%Y-%m}.db"
    )
    monthly.write_bytes(b"CORRUPT")
    monthly.with_suffix(".db.sha256").unlink()

    await manager.create_backup(kind="daily")

    connection = sqlite3.connect(monthly)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()
    assert monthly.with_suffix(".db.sha256").is_file()


@pytest.mark.asyncio
async def test_external_recovery_copies_missed_local_daily_backups(
    database: GiftDatabase,
    tmp_path: Path,
) -> None:
    await database.initialize_site(
        site_key="site",
        base_url="https://example.com",
        user_ids=[1],
    )
    local = tmp_path / "local"
    offline = BackupManager(
        database,
        local_dir=local,
        external_dir=None,
        backup_hour=3,
        backup_minute=0,
    )
    missed = await offline.create_backup(kind="daily")
    external = tmp_path / "external"
    recovered = BackupManager(
        database,
        local_dir=local,
        external_dir=external,
        backup_hour=3,
        backup_minute=0,
    )
    await recovered.create_backup(kind="daily")

    assert (external / "daily" / missed.local_path.name).is_file()


def test_invalid_daily_file_does_not_consume_retention_slot(
    tmp_path: Path,
) -> None:
    for index in range(31):
        path = tmp_path / f"newapi-gift-daily-{index:02d}.db"
        path.write_bytes(str(index).encode())
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(".db.sha256").write_text(
            f"{checksum}  {path.name}\n",
            encoding="ascii",
        )
        import os

        os.utime(path, (1_000 + index, 1_000 + index))
    invalid = tmp_path / "newapi-gift-daily-invalid.db"
    invalid.write_bytes(b"bad")
    invalid.with_suffix(".db.sha256").write_text("wrong", encoding="ascii")

    _prune_daily_backups(tmp_path, 30)

    valid_remaining = [
        path
        for path in tmp_path.glob("newapi-gift-daily-[0-9][0-9].db")
    ]
    assert len(valid_remaining) == 30
    assert invalid.is_file()


def test_backup_rejects_business_lock_without_attempt_history(
    tmp_path: Path,
) -> None:
    source = tmp_path / "unsafe.db"
    connection = sqlite3.connect(source)
    connection.executescript(
        """
        CREATE TABLE redemptions(
            id INTEGER PRIMARY KEY,
            qq_id TEXT,
            site_key TEXT,
            newapi_user_id INTEGER
        );
        CREATE TABLE redemption_attempts(
            id INTEGER PRIMARY KEY,
            status TEXT
        );
        INSERT INTO redemptions(id, qq_id, site_key, newapi_user_id)
        VALUES(1, '20001', 'site', 10);
        """
    )
    connection.commit()
    connection.close()

    with pytest.raises(BackupError, match="安全不变量"):
        _create_verified_snapshot(source, tmp_path / "backup.db")
