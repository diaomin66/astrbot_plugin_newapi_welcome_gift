from __future__ import annotations

import asyncio
import hashlib
import os
import sqlite3
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import aiosqlite

from .errors import SafetyLedgerError

LEDGER_SCHEMA_VERSION = 1


class PermanentLockLedger:
    def __init__(
        self,
        path: Path,
        *,
        external_dir: Path | None = None,
    ) -> None:
        self.path = path
        self.external_dir = external_dir
        self._connection: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()
        self.last_external_error = ""

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("permanent lock ledger is not open")
        return self._connection

    @property
    def external_path(self) -> Path | None:
        if self.external_dir is None:
            return None
        return self.external_dir / "safety" / "newapi-gift-permanent-lock-ledger.db"

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(self.path, isolation_level=None)
        connection.row_factory = aiosqlite.Row
        try:
            await connection.execute("PRAGMA busy_timeout=5000")
            await connection.execute("BEGIN IMMEDIATE")
            await connection.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            version_row = await _fetchone(
                connection,
                "SELECT value FROM meta WHERE key = 'schema_version'",
            )
            version = int(version_row["value"]) if version_row else 0
            if version > LEDGER_SCHEMA_VERSION:
                raise SafetyLedgerError(
                    "永久领取锁账本版本高于当前插件支持版本，已拒绝启动。"
                )
            await connection.execute(
                """
                CREATE TABLE IF NOT EXISTS permanent_claim_locks (
                    lock_token TEXT PRIMARY KEY,
                    site_key TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    newapi_user_id INTEGER NOT NULL,
                    platform_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    qq_id TEXT NOT NULL,
                    amount_display TEXT NOT NULL,
                    amount_quota INTEGER NOT NULL,
                    submitted_at INTEGER NOT NULL,
                    first_recorded_at INTEGER NOT NULL,
                    UNIQUE (qq_id),
                    UNIQUE (site_key, newapi_user_id)
                )
                """
            )
            await connection.execute(
                """
                INSERT INTO meta(key, value) VALUES('schema_version', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(LEDGER_SCHEMA_VERSION),),
            )
            await connection.commit()
            await connection.execute("PRAGMA journal_mode=WAL")
            await connection.execute("PRAGMA synchronous=FULL")
        except BaseException:
            try:
                await connection.rollback()
            except Exception:
                pass
            await connection.close()
            raise
        self._connection = connection

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def import_locks(
        self,
        locks: Iterable[Mapping[str, Any]],
        *,
        require_external: bool = False,
    ) -> None:
        async with self._write_lock:
            connection = self.connection
            await connection.execute("BEGIN IMMEDIATE")
            try:
                for item in locks:
                    await self._insert_or_verify(connection, item)
                await connection.commit()
            except BaseException:
                try:
                    await connection.rollback()
                except Exception:
                    pass
                raise
        try:
            await self.sync_external()
            self.last_external_error = ""
        except SafetyLedgerError as exc:
            self.last_external_error = str(exc)
            if require_external:
                raise

    async def persist_lock(self, lock: Mapping[str, Any]) -> None:
        await self.import_locks([lock], require_external=True)

    async def list_locks(self) -> list[dict[str, Any]]:
        cursor = await self.connection.execute(
            """
            SELECT
                lock_token, site_key, base_url, newapi_user_id,
                platform_id, group_id, qq_id, amount_display,
                amount_quota, submitted_at, first_recorded_at
            FROM permanent_claim_locks
            ORDER BY first_recorded_at, lock_token
            """
        )
        return [dict(row) async for row in cursor]

    async def dashboard_locks(
        self,
        *,
        filters: Mapping[str, Any] | None = None,
        page: int = 1,
        page_size: int | None = 25,
    ) -> dict[str, Any]:
        where: list[str] = []
        parameters: list[Any] = []
        normalized_filters = filters or {}
        for key in (
            "lock_token",
            "site_key",
            "base_url",
            "platform_id",
            "group_id",
            "qq_id",
            "amount_display",
        ):
            value = str(normalized_filters.get(key) or "").strip()
            if value:
                where.append(f"{key} = ?")
                parameters.append(value)
        for key in ("newapi_user_id", "amount_quota"):
            value = normalized_filters.get(key)
            if value not in (None, ""):
                try:
                    integer_value = int(value)
                except (TypeError, ValueError, OverflowError):
                    integer_value = None
                if integer_value is not None:
                    where.append(f"{key} = ?")
                    parameters.append(integer_value)
        for filter_key, operator in (("start", ">="), ("end", "<=")):
            value = normalized_filters.get(filter_key)
            if value not in (None, ""):
                try:
                    timestamp = int(value)
                except (TypeError, ValueError, OverflowError):
                    timestamp = None
                if timestamp is not None:
                    where.append(f"submitted_at {operator} ?")
                    parameters.append(timestamp)
        search = str(normalized_filters.get("q") or "").strip()
        if search:
            search_columns = (
                "lock_token",
                "site_key",
                "base_url",
                "CAST(newapi_user_id AS TEXT)",
                "platform_id",
                "group_id",
                "qq_id",
                "amount_display",
                "CAST(amount_quota AS TEXT)",
            )
            where.append(
                "("
                + " OR ".join(
                    f"COALESCE({column}, '') LIKE ?"
                    for column in search_columns
                )
                + ")"
            )
            parameters.extend([f"%{search}%"] * len(search_columns))

        clause = "WHERE " + " AND ".join(where) if where else ""
        count = await _fetchone(
            self.connection,
            f"SELECT COUNT(*) AS count FROM permanent_claim_locks {clause}",
            tuple(parameters),
        )
        total = int(count["count"]) if count else 0
        normalized_page = max(1, int(page))
        query_parameters = list(parameters)
        limit_clause = ""
        if page_size is not None:
            normalized_page_size = max(1, int(page_size))
            query_parameters.extend(
                [
                    normalized_page_size,
                    (normalized_page - 1) * normalized_page_size,
                ]
            )
            limit_clause = " LIMIT ? OFFSET ?"
        cursor = await self.connection.execute(
            f"""
            SELECT
                lock_token, site_key, base_url, newapi_user_id,
                platform_id, group_id, qq_id, amount_display,
                amount_quota, submitted_at, first_recorded_at
            FROM permanent_claim_locks
            {clause}
            ORDER BY submitted_at DESC, first_recorded_at DESC, lock_token
            {limit_clause}
            """,
            tuple(query_parameters),
        )
        items = [dict(row) async for row in cursor]
        return {
            "dataset": "permanent_locks",
            "items": items,
            "page": normalized_page,
            "page_size": page_size if page_size is not None else total,
            "total": total,
            "pages": (
                max(1, (total + page_size - 1) // page_size)
                if page_size is not None
                else 1
            ),
        }

    async def sync_external(self) -> Path | None:
        target = self.external_path
        if target is None:
            return None
        try:
            return await asyncio.to_thread(
                _copy_live_sqlite_database,
                self.path,
                target,
            )
        except Exception as exc:
            if isinstance(exc, SafetyLedgerError):
                raise
            raise SafetyLedgerError("永久领取锁外部副本同步失败。") from exc

    async def health(self) -> dict[str, Any]:
        quick_check = await _fetchone(self.connection, "PRAGMA quick_check")
        count = await _fetchone(
            self.connection,
            "SELECT COUNT(*) AS count FROM permanent_claim_locks",
        )
        target = self.external_path
        external_exists = bool(target and target.is_file())
        external_checksum_exists = bool(
            target and target.with_suffix(target.suffix + ".sha256").is_file()
        )
        return {
            "path": str(self.path),
            "quick_check": str(quick_check[0]) if quick_check else "unknown",
            "locks": int(count["count"]) if count else 0,
            "external_configured": target is not None,
            "external_path": str(target) if target else "",
            "external_exists": external_exists,
            "external_checksum_exists": external_checksum_exists,
            "external_error": self.last_external_error,
        }

    async def _insert_or_verify(
        self,
        connection: aiosqlite.Connection,
        lock: Mapping[str, Any],
    ) -> None:
        normalized = _normalize_lock(lock)
        existing = await _fetchone(
            connection,
            """
            SELECT *
            FROM permanent_claim_locks
            WHERE lock_token = ?
               OR qq_id = ?
               OR (site_key = ? AND newapi_user_id = ?)
            LIMIT 1
            """,
            (
                normalized["lock_token"],
                normalized["qq_id"],
                normalized["site_key"],
                normalized["newapi_user_id"],
            ),
        )
        if existing is not None:
            comparable = {
                key: existing[key]
                for key in normalized
                if key != "first_recorded_at"
            }
            expected = {
                key: value
                for key, value in normalized.items()
                if key != "first_recorded_at"
            }
            if comparable != expected:
                raise SafetyLedgerError(
                    "永久领取锁账本发现 QQ 或 New API ID 冲突，已拒绝发放。"
                )
            return
        await connection.execute(
            """
            INSERT INTO permanent_claim_locks(
                lock_token, site_key, base_url, newapi_user_id,
                platform_id, group_id, qq_id, amount_display,
                amount_quota, submitted_at, first_recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(normalized.values()),
        )


def _normalize_lock(lock: Mapping[str, Any]) -> dict[str, Any]:
    try:
        normalized = {
            "lock_token": str(lock["lock_token"]).strip(),
            "site_key": str(lock["site_key"]).strip(),
            "base_url": str(lock["base_url"]).strip(),
            "newapi_user_id": int(lock["newapi_user_id"]),
            "platform_id": str(lock["platform_id"]).strip(),
            "group_id": _normalize_identity(lock["group_id"], "群 OpenID"),
            "qq_id": _normalize_identity(lock["qq_id"], "QQ/OpenID"),
            "amount_display": str(lock["amount_display"]),
            "amount_quota": int(lock["amount_quota"]),
            "submitted_at": int(lock["submitted_at"]),
            "first_recorded_at": int(
                lock.get("first_recorded_at") or time.time()
            ),
        }
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SafetyLedgerError("永久领取锁账本记录无效。") from exc
    if (
        not normalized["lock_token"]
        or not normalized["site_key"]
        or not normalized["base_url"]
        or normalized["newapi_user_id"] <= 0
        or not normalized["platform_id"]
        or normalized["amount_quota"] <= 0
        or normalized["submitted_at"] <= 0
    ):
        raise SafetyLedgerError("永久领取锁账本记录缺少有效安全字段。")
    return normalized


def _normalize_identity(value: Any, name: str) -> str:
    raw = str(value or "").strip()
    if not raw or len(raw) > 128 or any(ord(char) < 32 for char in raw):
        raise SafetyLedgerError(f"永久领取锁{name}无效。")
    if raw.isdigit():
        normalized = str(int(raw))
        if normalized == "0":
            raise SafetyLedgerError(f"永久领取锁{name}无效。")
        return normalized
    return raw


async def _fetchone(
    connection: aiosqlite.Connection,
    query: str,
    parameters: tuple[Any, ...] = (),
) -> aiosqlite.Row | None:
    cursor = await connection.execute(query, parameters)
    return await cursor.fetchone()


def _copy_live_sqlite_database(source: Path, target: Path) -> Path:
    if not source.is_file():
        raise SafetyLedgerError("永久领取锁本地账本不存在。")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    checksum_temp = target.with_suffix(target.suffix + ".sha256.tmp")
    checksum_target = target.with_suffix(target.suffix + ".sha256")
    for path in (temp, checksum_temp):
        path.unlink(missing_ok=True)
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
        check = sqlite3.connect(temp, timeout=10)
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()
        finally:
            check.close()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise SafetyLedgerError("永久领取锁外部副本完整性检查失败。")
        checksum = _sha256(temp)
        os.replace(temp, target)
        checksum_temp.write_text(
            f"{checksum}  {target.name}\n",
            encoding="ascii",
        )
        os.replace(checksum_temp, checksum_target)
        return target
    finally:
        temp.unlink(missing_ok=True)
        checksum_temp.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
