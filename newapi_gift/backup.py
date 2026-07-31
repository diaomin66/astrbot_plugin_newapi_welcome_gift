from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .database import GiftDatabase
from .errors import BackupError


@dataclass(frozen=True, slots=True)
class BackupResult:
    local_path: Path
    external_path: Path | None
    checksum: str
    external_error: str = ""


class BackupManager:
    def __init__(
        self,
        database: GiftDatabase,
        *,
        local_dir: Path,
        external_dir: Path | None,
        backup_hour: int,
        backup_minute: int,
    ) -> None:
        self.database = database
        self.local_dir = local_dir
        self.external_dir = external_dir
        self.backup_hour = backup_hour
        self.backup_minute = backup_minute
        self._lock = asyncio.Lock()

    async def create_backup(self, *, kind: str) -> BackupResult:
        async with self._lock:
            timestamp = datetime.now().astimezone()
            stamp = timestamp.strftime("%Y%m%d-%H%M%S-%f")
            self.local_dir.mkdir(parents=True, exist_ok=True)
            local_path = self.local_dir / f"newapi-gift-{kind}-{stamp}.db"
            try:
                checksum = await asyncio.to_thread(
                    _create_verified_snapshot,
                    self.database.path,
                    local_path,
                )
            except Exception as exc:
                await self.database.record_backup(
                    kind=kind,
                    local_path=None,
                    external_path=None,
                    checksum=None,
                    success=False,
                    message=str(exc),
                )
                if isinstance(exc, BackupError):
                    raise
                raise BackupError(f"本地备份失败：{exc}") from exc

            if kind == "daily":
                await asyncio.to_thread(_prune_daily_backups, self.local_dir, 30)
            external_path: Path | None = None
            external_error = ""
            if self.external_dir is not None:
                try:
                    external_path = await asyncio.to_thread(
                        self._copy_external,
                        local_path,
                        checksum,
                        timestamp,
                        kind,
                    )
                except Exception as exc:
                    external_error = str(exc)

            await self.database.record_backup(
                kind=kind,
                local_path=str(local_path),
                external_path=str(external_path) if external_path else None,
                checksum=checksum,
                success=not external_error,
                message=(
                    f"外部备份失败：{external_error}"
                    if external_error
                    else "备份与校验成功。"
                ),
            )
            return BackupResult(
                local_path=local_path,
                external_path=external_path,
                checksum=checksum,
                external_error=external_error,
            )

    async def run_daily(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            delay = _seconds_until_next(
                hour=self.backup_hour,
                minute=self.backup_minute,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
                return
            except TimeoutError:
                pass
            try:
                await self.create_backup(kind="daily")
            except BackupError:
                # The caller owns logging. The next scheduled run retries.
                continue

    def _copy_external(
        self,
        local_path: Path,
        checksum: str,
        timestamp: datetime,
        kind: str,
    ) -> Path:
        assert self.external_dir is not None
        if self.external_dir.resolve() == self.local_dir.resolve():
            raise BackupError("外部备份目录不能与本地备份目录相同。")

        daily_dir = self.external_dir / "daily"
        monthly_dir = self.external_dir / "monthly"
        if kind == "daily":
            daily_dir.mkdir(parents=True, exist_ok=True)
            monthly_dir.mkdir(parents=True, exist_ok=True)
            for candidate in _valid_daily_backups(self.local_dir):
                candidate_checksum = _read_checksum(candidate)
                if candidate_checksum is None:
                    continue
                target = daily_dir / candidate.name
                if not _backup_pair_valid(target, candidate_checksum):
                    _atomic_copy_with_checksum(
                        candidate,
                        target,
                        candidate_checksum,
                    )
            _prune_daily_backups(daily_dir, 30)
            external_path = daily_dir / local_path.name
            monthly_path = monthly_dir / f"newapi-gift-{timestamp:%Y-%m}.db"
            if not _backup_pair_valid(monthly_path):
                _atomic_copy_with_checksum(local_path, monthly_path, checksum)
            return external_path

        target_dir = self.external_dir / kind
        target_dir.mkdir(parents=True, exist_ok=True)
        external_path = target_dir / local_path.name
        _atomic_copy_with_checksum(local_path, external_path, checksum)
        return external_path


def _create_verified_snapshot(source: Path, target: Path) -> str:
    if not source.exists():
        raise BackupError("业务数据库尚不存在。")
    temp = target.with_suffix(target.suffix + ".tmp")
    temp_checksum = target.with_suffix(target.suffix + ".sha256.tmp")
    final_checksum = target.with_suffix(target.suffix + ".sha256")
    for path in (temp, temp_checksum):
        if path.exists():
            path.unlink()
    try:
        source_connection = sqlite3.connect(
            f"file:{source.resolve().as_posix()}?mode=ro",
            uri=True,
            timeout=10,
        )
        destination_connection = sqlite3.connect(temp, timeout=10)
        try:
            source_connection.backup(destination_connection)
        finally:
            destination_connection.close()
            source_connection.close()

        check_connection = sqlite3.connect(temp, timeout=10)
        try:
            result = check_connection.execute("PRAGMA integrity_check").fetchone()
            foreign_key_violations = check_connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
            safety_error = _snapshot_safety_error(check_connection)
        finally:
            check_connection.close()
        if not result or str(result[0]).lower() != "ok":
            raise BackupError(f"SQLite 完整性检查失败：{result!r}")
        if foreign_key_violations:
            raise BackupError("SQLite 外键检查失败，拒绝生成不可恢复备份。")
        if safety_error:
            raise BackupError(f"SQLite 业务安全不变量检查失败：{safety_error}")

        checksum = _sha256(temp)
        os.replace(temp, target)
        temp_checksum.write_text(
            f"{checksum}  {target.name}\n",
            encoding="ascii",
        )
        os.replace(temp_checksum, final_checksum)
        return checksum
    finally:
        for path in (temp, temp_checksum):
            if path.exists():
                path.unlink()


def _atomic_copy_with_checksum(source: Path, target: Path, checksum: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    checksum_temp = target.with_suffix(target.suffix + ".sha256.tmp")
    checksum_target = target.with_suffix(target.suffix + ".sha256")
    try:
        shutil.copy2(source, temp)
        copied_checksum = _sha256(temp)
        if copied_checksum != checksum:
            raise BackupError("外部备份复制后校验值不一致。")
        os.replace(temp, target)
        checksum_temp.write_text(
            f"{checksum}  {target.name}\n",
            encoding="ascii",
        )
        os.replace(checksum_temp, checksum_target)
    finally:
        for path in (temp, checksum_temp):
            if path.exists():
                path.unlink()


def _prune_daily_backups(directory: Path, keep: int) -> None:
    files = sorted(
        _valid_daily_backups(directory),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )
    for path in files[keep:]:
        checksum = path.with_suffix(path.suffix + ".sha256")
        path.unlink(missing_ok=True)
        checksum.unlink(missing_ok=True)


def _valid_daily_backups(directory: Path) -> list[Path]:
    return [
        path
        for path in directory.glob("newapi-gift-daily-*.db")
        if _backup_pair_valid(path)
    ]


def _backup_pair_valid(
    path: Path,
    expected_checksum: str | None = None,
) -> bool:
    if not path.is_file():
        return False
    recorded = _read_checksum(path)
    if recorded is None:
        return False
    if expected_checksum is not None and recorded != expected_checksum:
        return False
    try:
        return _sha256(path) == recorded
    except OSError:
        return False


def _read_checksum(path: Path) -> str | None:
    checksum_path = path.with_suffix(path.suffix + ".sha256")
    try:
        raw = checksum_path.read_text(encoding="ascii").strip().split()
    except (OSError, UnicodeError):
        return None
    if not raw or len(raw[0]) != 64:
        return None
    checksum = raw[0].lower()
    return checksum if all(character in "0123456789abcdef" for character in checksum) else None


def _snapshot_safety_error(connection: sqlite3.Connection) -> str:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    required = {"redemptions", "redemption_attempts"}
    if not required.issubset(tables):
        return ""
    checks = (
        (
            "重复 QQ 永久锁",
            """
            SELECT 1 FROM redemptions
            GROUP BY qq_id HAVING COUNT(*) > 1 LIMIT 1
            """,
        ),
        (
            "重复站点 New API ID 永久锁",
            """
            SELECT 1 FROM redemptions
            GROUP BY site_key, newapi_user_id HAVING COUNT(*) > 1 LIMIT 1
            """,
        ),
        (
            "领取锁缺少尝试历史",
            """
            SELECT 1
            FROM redemptions r
            LEFT JOIN redemption_attempts a ON a.id = r.id
            WHERE a.id IS NULL
            LIMIT 1
            """,
        ),
        (
            "有效尝试缺少永久锁",
            """
            SELECT 1
            FROM redemption_attempts a
            LEFT JOIN redemptions r ON r.id = a.id
            WHERE a.status IN (
                'submitting', 'uncertain',
                'manual_not_received_locked', 'granted'
            )
              AND r.id IS NULL
            LIMIT 1
            """,
        ),
    )
    for message, query in checks:
        if connection.execute(query).fetchone() is not None:
            return message
    return ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _seconds_until_next(*, hour: int, minute: int) -> float:
    now = datetime.now().astimezone()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max((target - now).total_seconds(), 1.0)
