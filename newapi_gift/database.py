from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from .errors import ClaimConflictError, SafetyLedgerError
from .safety_ledger import PermanentLockLedger

SCHEMA_VERSION = 6


@dataclass(frozen=True, slots=True)
class SiteState:
    site_key: str
    base_url: str
    initialized_at: int
    baseline_count: int


@dataclass(frozen=True, slots=True)
class JoinRecord:
    platform_id: str
    group_id: str
    qq_id: str
    joined_at: int
    eligible_until: int


@dataclass(frozen=True, slots=True)
class GroupBaselineState:
    platform_id: str
    group_id: str
    initialized_at: int
    member_count: int


@dataclass(frozen=True, slots=True)
class Redemption:
    redemption_id: int
    lock_token: str
    site_key: str
    newapi_user_id: int
    platform_id: str
    group_id: str
    qq_id: str
    amount_display: str
    amount_quota: int
    status: str
    submitted_at: int
    resolved_at: int | None
    last_error: str
    audit_match_id: int | None
    audit_match_request_id: str | None


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sites (
    site_key TEXT PRIMARY KEY,
    base_url TEXT NOT NULL UNIQUE,
    initialized_at INTEGER NOT NULL,
    baseline_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS baseline_user_ids (
    site_key TEXT NOT NULL,
    newapi_user_id INTEGER NOT NULL,
    captured_at INTEGER NOT NULL,
    PRIMARY KEY (site_key, newapi_user_id),
    FOREIGN KEY (site_key) REFERENCES sites(site_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS baseline_exemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('group_member', 'newapi_user')),
    site_key TEXT,
    platform_id TEXT,
    group_id TEXT,
    qq_id TEXT,
    newapi_user_id INTEGER,
    created_at INTEGER NOT NULL,
    operator TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_baseline_exemptions_qq
    ON baseline_exemptions(kind, qq_id);
CREATE INDEX IF NOT EXISTS idx_baseline_exemptions_newapi
    ON baseline_exemptions(kind, site_key, newapi_user_id);

CREATE TABLE IF NOT EXISTS group_baselines (
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    initialized_at INTEGER NOT NULL,
    member_count INTEGER NOT NULL,
    PRIMARY KEY (platform_id, group_id)
);

CREATE TABLE IF NOT EXISTS group_baseline_members (
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    qq_id TEXT NOT NULL,
    captured_at INTEGER NOT NULL,
    PRIMARY KEY (platform_id, group_id, qq_id),
    FOREIGN KEY (platform_id, group_id)
        REFERENCES group_baselines(platform_id, group_id)
        ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS group_activations (
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    activated_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    discovered_at INTEGER NOT NULL,
    last_event_at INTEGER,
    group_name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (platform_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_group_activations_active
    ON group_activations(platform_id, active, activated_at);

CREATE TABLE IF NOT EXISTS official_groups (
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    group_name TEXT NOT NULL DEFAULT '',
    first_seen_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    last_event_kind TEXT NOT NULL DEFAULT '',
    last_member_openid TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (platform_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_official_groups_last_seen
    ON official_groups(last_seen_at DESC);

CREATE TABLE IF NOT EXISTS join_events (
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    qq_id TEXT NOT NULL,
    joined_at INTEGER NOT NULL,
    eligible_until INTEGER NOT NULL,
    welcome_sent_at INTEGER,
    PRIMARY KEY (platform_id, group_id, qq_id)
);

CREATE TABLE IF NOT EXISTS challenges (
    site_key TEXT NOT NULL,
    newapi_user_id INTEGER NOT NULL,
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    qq_id TEXT NOT NULL,
    code TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (site_key, newapi_user_id),
    UNIQUE (site_key, qq_id),
    FOREIGN KEY (site_key) REFERENCES sites(site_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lock_token TEXT NOT NULL UNIQUE,
    site_key TEXT NOT NULL,
    newapi_user_id INTEGER NOT NULL,
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    qq_id TEXT NOT NULL,
    amount_display TEXT NOT NULL,
    amount_quota INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('submitting', 'uncertain', 'granted')),
    submitted_at INTEGER NOT NULL,
    resolved_at INTEGER,
    last_error TEXT NOT NULL DEFAULT '',
    audit_match_id INTEGER,
    audit_match_request_id TEXT,
    UNIQUE (site_key, newapi_user_id),
    UNIQUE (site_key, qq_id),
    FOREIGN KEY (site_key) REFERENCES sites(site_key) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS redemption_attempts (
    id INTEGER PRIMARY KEY,
    lock_token TEXT NOT NULL UNIQUE,
    site_key TEXT NOT NULL,
    newapi_user_id INTEGER NOT NULL,
    platform_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    qq_id TEXT NOT NULL,
    amount_display TEXT NOT NULL,
    amount_quota INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'submitting',
            'uncertain',
            'manual_not_received_locked',
            'granted',
            'rejected'
        )
    ),
    submitted_at INTEGER NOT NULL,
    resolved_at INTEGER,
    last_error TEXT NOT NULL DEFAULT '',
    audit_match_id INTEGER,
    audit_match_request_id TEXT,
    FOREIGN KEY (site_key) REFERENCES sites(site_key) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    kind TEXT NOT NULL,
    site_key TEXT,
    newapi_user_id INTEGER,
    qq_id TEXT,
    redemption_id INTEGER,
    details TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS backup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    kind TEXT NOT NULL,
    local_path TEXT,
    external_path TEXT,
    checksum TEXT,
    success INTEGER NOT NULL,
    message TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_join_eligibility
    ON join_events(platform_id, group_id, qq_id, eligible_until);
CREATE INDEX IF NOT EXISTS idx_group_baseline_member_qq
    ON group_baseline_members(qq_id);
CREATE INDEX IF NOT EXISTS idx_redemptions_status
    ON redemptions(site_key, status, submitted_at);
CREATE INDEX IF NOT EXISTS idx_redemption_attempts_status
    ON redemption_attempts(site_key, status, submitted_at);
CREATE INDEX IF NOT EXISTS idx_redemption_attempts_qq
    ON redemption_attempts(qq_id, submitted_at);
CREATE INDEX IF NOT EXISTS idx_redemption_attempts_user
    ON redemption_attempts(site_key, newapi_user_id, submitted_at);
CREATE INDEX IF NOT EXISTS idx_audit_created
    ON audit_events(created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_redemptions_site_user
    ON redemptions(site_key, newapi_user_id);
"""


class GiftDatabase:
    def __init__(
        self,
        path: Path,
        *,
        external_ledger_dir: Path | None = None,
    ) -> None:
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()
        self.safety_ledger = PermanentLockLedger(
            path.with_name("newapi_gift_permanent_locks.db"),
            external_dir=external_ledger_dir,
        )

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("database is not open")
        return self._connection

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(self.path, isolation_level=None)
        connection.row_factory = aiosqlite.Row
        try:
            await connection.execute("PRAGMA foreign_keys=ON")
            await connection.execute("PRAGMA busy_timeout=5000")
            await connection.execute("BEGIN IMMEDIATE")
            meta_exists = await _fetchone(
                connection,
                """
                SELECT 1
                FROM sqlite_master
                WHERE type = 'table' AND name = 'meta'
                """,
            )
            current_version = 0
            if meta_exists is not None:
                version_row = await _fetchone(
                    connection,
                    "SELECT value FROM meta WHERE key = 'schema_version'",
                )
                if version_row is not None:
                    try:
                        current_version = int(version_row["value"])
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError("数据库 schema_version 无效。") from exc
            if current_version > SCHEMA_VERSION:
                raise RuntimeError(
                    "数据库版本高于当前插件支持版本，已拒绝启动以避免破坏数据。"
                )

            await _execute_schema(connection, SCHEMA)
            await _apply_column_migrations(connection)
            await _apply_security_migrations(connection)
            await connection.execute(
                """
                INSERT INTO meta(key, value) VALUES('schema_version', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(SCHEMA_VERSION),),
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
        try:
            await self.safety_ledger.open()
            await self._reconcile_permanent_lock_ledger()
        except BaseException:
            self._connection = None
            await connection.close()
            await self.safety_ledger.close()
            raise

    async def close(self) -> None:
        await self.safety_ledger.close()
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    @asynccontextmanager
    async def _write_transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        async with self._write_lock:
            connection = self.connection
            await connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                await connection.commit()
            except BaseException:
                try:
                    await connection.rollback()
                except Exception:
                    pass
                raise

    async def _reconcile_permanent_lock_ledger(self) -> None:
        cursor = await self.connection.execute(
            """
            SELECT
                r.lock_token,
                r.site_key,
                s.base_url,
                r.newapi_user_id,
                r.platform_id,
                r.group_id,
                r.qq_id,
                r.amount_display,
                r.amount_quota,
                r.submitted_at,
                r.submitted_at AS first_recorded_at
            FROM redemptions r
            JOIN sites s ON s.site_key = r.site_key
            ORDER BY r.id
            """
        )
        await self.safety_ledger.import_locks(
            [dict(row) async for row in cursor],
            require_external=False,
        )
        ledger_locks = await self.safety_ledger.list_locks()
        async with self._write_transaction() as connection:
            for lock in ledger_locks:
                existing = await _fetchone(
                    connection,
                    """
                    SELECT *
                    FROM redemptions
                    WHERE lock_token = ?
                       OR qq_id = ?
                       OR (site_key = ? AND newapi_user_id = ?)
                    LIMIT 1
                    """,
                    (
                        lock["lock_token"],
                        lock["qq_id"],
                        lock["site_key"],
                        lock["newapi_user_id"],
                    ),
                )
                if existing is not None:
                    if not _lock_matches_row(lock, existing):
                        raise RuntimeError(
                            "业务数据库与永久领取锁账本存在冲突，已拒绝启动。"
                        )
                    continue
                site = await _fetchone(
                    connection,
                    """
                    SELECT site_key, base_url
                    FROM sites
                    WHERE site_key = ? OR base_url = ?
                    LIMIT 1
                    """,
                    (lock["site_key"], lock["base_url"]),
                )
                if site is not None and (
                    str(site["site_key"]) != str(lock["site_key"])
                    or str(site["base_url"]) != str(lock["base_url"])
                ):
                    raise RuntimeError(
                        "永久领取锁账本站点身份与业务数据库冲突，已拒绝启动。"
                    )
                if site is None:
                    await connection.execute(
                        """
                        INSERT INTO sites(
                            site_key, base_url, initialized_at, baseline_count
                        ) VALUES (?, ?, ?, 0)
                        """,
                        (
                            lock["site_key"],
                            lock["base_url"],
                            int(lock["submitted_at"]),
                        ),
                    )
                cursor = await connection.execute(
                    """
                    INSERT INTO redemptions(
                        lock_token, site_key, newapi_user_id,
                        platform_id, group_id, qq_id,
                        amount_display, amount_quota, status,
                        submitted_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'uncertain', ?, ?)
                    """,
                    (
                        lock["lock_token"],
                        lock["site_key"],
                        int(lock["newapi_user_id"]),
                        lock["platform_id"],
                        lock["group_id"],
                        lock["qq_id"],
                        lock["amount_display"],
                        int(lock["amount_quota"]),
                        int(lock["submitted_at"]),
                        "从独立永久领取锁账本恢复；远端结果未知，禁止自动重试。",
                    ),
                )
                redemption_id = int(cursor.lastrowid)
                await connection.execute(
                    """
                    INSERT INTO redemption_attempts(
                        id, lock_token, site_key, newapi_user_id,
                        platform_id, group_id, qq_id,
                        amount_display, amount_quota, status,
                        submitted_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'uncertain', ?, ?)
                    """,
                    (
                        redemption_id,
                        lock["lock_token"],
                        lock["site_key"],
                        int(lock["newapi_user_id"]),
                        lock["platform_id"],
                        lock["group_id"],
                        lock["qq_id"],
                        lock["amount_display"],
                        int(lock["amount_quota"]),
                        int(lock["submitted_at"]),
                        "从独立永久领取锁账本恢复；远端结果未知，禁止自动重试。",
                    ),
                )
                await _insert_audit(
                    connection,
                    kind="permanent_lock_restored",
                    site_key=str(lock["site_key"]),
                    newapi_user_id=int(lock["newapi_user_id"]),
                    qq_id=str(lock["qq_id"]),
                    redemption_id=redemption_id,
                    details={
                        "lock_token": str(lock["lock_token"]),
                        "policy": "restored_snapshot_never_reopens_claim",
                    },
                    created_at=int(time.time()),
                )

    async def safety_ledger_health(self) -> dict[str, Any]:
        return await self.safety_ledger.health()

    async def get_active_site(self) -> SiteState | None:
        cursor = await self.connection.execute(
            """
            SELECT s.site_key, s.base_url, s.initialized_at, s.baseline_count
            FROM sites s
            JOIN meta m ON m.key = 'active_site_key' AND m.value = s.site_key
            """
        )
        row = await cursor.fetchone()
        return _site_from_row(row) if row else None

    async def initialize_site(
        self,
        *,
        site_key: str,
        base_url: str,
        user_ids: Iterable[int],
        captured_at: int | None = None,
        replace: bool = False,
    ) -> SiteState:
        now = int(captured_at or time.time())
        normalized_ids = sorted(
            {_normalize_newapi_user_id(user_id) for user_id in user_ids}
        )
        async with self._write_transaction() as connection:
            exempt_ids: set[int] = set()
            if normalized_ids:
                placeholders = ",".join("?" for _ in normalized_ids)
                exempt_cursor = await connection.execute(
                    f"""
                    SELECT newapi_user_id
                    FROM baseline_exemptions
                    WHERE kind = 'newapi_user'
                      AND site_key = ?
                      AND newapi_user_id IN ({placeholders})
                    """,
                    (site_key, *normalized_ids),
                )
                exempt_ids = {
                    int(row["newapi_user_id"])
                    async for row in exempt_cursor
                }
            effective_ids = [
                user_id for user_id in normalized_ids if user_id not in exempt_ids
            ]
            existing = await _fetchone(
                connection,
                "SELECT site_key FROM sites WHERE site_key = ?",
                (site_key,),
            )
            if replace:
                in_flight = await _fetchone(
                    connection,
                    """
                    SELECT COUNT(*) AS count
                    FROM redemptions
                    WHERE status = 'submitting'
                    """,
                )
                if in_flight is not None and int(in_flight["count"]) > 0:
                    raise RuntimeError(
                        "仍有额度请求处于发放中，站点基线不得切换或重建。"
                    )
            if existing and not replace:
                await connection.execute(
                    """
                    INSERT INTO meta(key, value) VALUES('active_site_key', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (site_key,),
                )
                row = await _fetchone(
                    connection,
                    "SELECT * FROM sites WHERE site_key = ?",
                    (site_key,),
                )
                assert row is not None
                return _site_from_row(row)

            if not existing:
                await connection.execute(
                    """
                    INSERT INTO sites(site_key, base_url, initialized_at, baseline_count)
                    VALUES (?, ?, ?, ?)
                    """,
                    (site_key, base_url, now, len(effective_ids)),
                )

            await connection.executemany(
                """
                INSERT OR IGNORE INTO baseline_user_ids(
                    site_key, newapi_user_id, captured_at
                )
                VALUES (?, ?, ?)
                """,
                [(site_key, user_id, now) for user_id in effective_ids],
            )
            baseline_count_row = await _fetchone(
                connection,
                """
                SELECT COUNT(*) AS count
                FROM baseline_user_ids
                WHERE site_key = ?
                """,
                (site_key,),
            )
            baseline_count = (
                int(baseline_count_row["count"])
                if baseline_count_row is not None
                else 0
            )
            if existing:
                await connection.execute(
                    """
                    UPDATE sites
                    SET base_url = ?, initialized_at = ?, baseline_count = ?
                    WHERE site_key = ?
                    """,
                    (base_url, now, baseline_count, site_key),
                )
            await connection.execute(
                """
                INSERT INTO meta(key, value) VALUES('active_site_key', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (site_key,),
            )
            await _insert_audit(
                connection,
                kind="baseline_initialized" if not existing else "baseline_rebuilt",
                site_key=site_key,
                details={"base_url": base_url, "count": baseline_count},
                created_at=now,
            )
        return SiteState(site_key, base_url, now, baseline_count)

    async def is_baseline_user(self, site_key: str, user_id: int) -> bool:
        row = await _fetchone(
            self.connection,
            """
            SELECT 1 FROM baseline_user_ids
            WHERE site_key = ? AND newapi_user_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM baseline_exemptions e
                  WHERE e.kind = 'newapi_user'
                    AND e.site_key = baseline_user_ids.site_key
                    AND e.newapi_user_id = baseline_user_ids.newapi_user_id
              )
            """,
            (site_key, int(user_id)),
        )
        return row is not None

    async def initialize_group_baseline(
        self,
        *,
        platform_id: str,
        group_id: str,
        member_qq_ids: Iterable[str | int],
        captured_at: int | None = None,
    ) -> GroupBaselineState:
        now = int(captured_at or time.time())
        normalized_ids = sorted(
            {
                _normalize_qq_id(member_id)
                for member_id in member_qq_ids
                if str(member_id).strip()
            },
            key=int,
        )
        if not normalized_ids:
            raise ValueError("群成员基线不能为空。")

        async with self._write_transaction() as connection:
            existing = await _fetchone(
                connection,
                """
                SELECT platform_id, group_id, initialized_at, member_count
                FROM group_baselines
                WHERE platform_id = ? AND group_id = ?
                """,
                (platform_id, group_id),
            )
            if existing is not None:
                return _group_baseline_from_row(existing)

            await connection.execute(
                """
                INSERT INTO group_baselines(
                    platform_id, group_id, initialized_at, member_count
                ) VALUES (?, ?, ?, ?)
                """,
                (platform_id, group_id, now, len(normalized_ids)),
            )
            await connection.executemany(
                """
                INSERT INTO group_baseline_members(
                    platform_id, group_id, qq_id, captured_at
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (platform_id, group_id, qq_id, now)
                    for qq_id in normalized_ids
                ],
            )
            await _insert_audit(
                connection,
                kind="group_member_baseline_initialized",
                details={
                    "platform_id": platform_id,
                    "group_id": group_id,
                    "member_count": len(normalized_ids),
                },
                created_at=now,
            )
        return GroupBaselineState(
            platform_id=platform_id,
            group_id=group_id,
            initialized_at=now,
            member_count=len(normalized_ids),
        )

    async def initialize_group_baseline_configuration(
        self,
        *,
        fingerprint: str,
        platform_id: str,
        bot_self_id: str,
        enabled_group_ids: Iterable[str],
        snapshots: Mapping[str, Iterable[str | int]],
        captured_at: int | None = None,
    ) -> list[GroupBaselineState]:
        normalized_groups = sorted(
            {str(group_id).strip() for group_id in enabled_group_ids}
        )
        if (
            not fingerprint.strip()
            or not platform_id.strip()
            or not str(bot_self_id).strip().isdigit()
            or int(str(bot_self_id).strip()) <= 0
            or not normalized_groups
            or any(not group_id.isdigit() for group_id in normalized_groups)
        ):
            raise ValueError("群成员基线配置参数无效。")
        normalized_bot_self_id = str(int(str(bot_self_id).strip()))
        if not set(snapshots).issubset(set(normalized_groups)):
            raise ValueError("群成员快照包含未启用群。")

        normalized_snapshots: dict[str, list[str]] = {}
        for group_id in sorted(snapshots, key=int):
            members = sorted(
                {
                    _normalize_qq_id(member_id)
                    for member_id in snapshots[group_id]
                },
                key=int,
            )
            if not members:
                raise ValueError(f"群 {group_id} 的成员快照为空。")
            normalized_snapshots[group_id] = members

        now = int(captured_at or time.time())
        states: list[GroupBaselineState] = []
        async with self._write_transaction() as connection:
            active = await _fetchone(
                connection,
                "SELECT value FROM meta WHERE key = 'active_group_baseline_fingerprint'",
            )
            if active and str(active["value"]) == fingerprint:
                await connection.execute(
                    """
                    INSERT INTO meta(key, value)
                    VALUES('active_group_baseline_platform_id', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (platform_id,),
                )
                await connection.execute(
                    """
                    INSERT INTO meta(key, value)
                    VALUES('active_group_baseline_self_id', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (normalized_bot_self_id,),
                )
                await connection.execute(
                    """
                    INSERT INTO meta(key, value)
                    VALUES('active_group_baseline_group_ids', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (json.dumps(normalized_groups, ensure_ascii=False),),
                )
                placeholders = ",".join("?" for _ in normalized_groups)
                cursor = await connection.execute(
                    f"""
                    SELECT platform_id, group_id, initialized_at, member_count
                    FROM group_baselines
                    WHERE platform_id = ?
                      AND group_id IN ({placeholders})
                    ORDER BY group_id
                    """,
                    (platform_id, *normalized_groups),
                )
                return [_group_baseline_from_row(row) async for row in cursor]

            in_flight = await _fetchone(
                connection,
                """
                SELECT COUNT(*) AS count
                FROM redemptions
                WHERE status = 'submitting'
                """,
            )
            if in_flight is not None and int(in_flight["count"]) > 0:
                raise ValueError(
                    "仍有额度请求处于发放中，群成员基线不得切换。"
                )

            metadata_cursor = await connection.execute(
                """
                SELECT key, value
                FROM meta
                WHERE key IN (
                    'active_group_baseline_platform_id',
                    'active_group_baseline_self_id',
                    'active_group_baseline_group_ids'
                )
                """
            )
            metadata = {
                str(row["key"]): str(row["value"])
                async for row in metadata_cursor
            }
            try:
                previous_groups_raw = json.loads(
                    metadata.get("active_group_baseline_group_ids", "[]")
                )
            except json.JSONDecodeError:
                previous_groups_raw = []
            previous_groups = {
                str(group_id)
                for group_id in previous_groups_raw
                if str(group_id).isdigit()
            } if isinstance(previous_groups_raw, list) else set()
            same_identity = (
                metadata.get("active_group_baseline_platform_id") == platform_id
                and metadata.get("active_group_baseline_self_id")
                == normalized_bot_self_id
            )
            reusable_groups = (
                set(normalized_groups) & previous_groups
                if same_identity
                else set()
            )
            if reusable_groups:
                placeholders = ",".join("?" for _ in reusable_groups)
                existing_cursor = await connection.execute(
                    f"""
                    SELECT group_id
                    FROM group_baselines
                    WHERE platform_id = ?
                      AND group_id IN ({placeholders})
                    """,
                    (platform_id, *sorted(reusable_groups, key=int)),
                )
                existing_groups = {
                    str(row["group_id"])
                    async for row in existing_cursor
                }
                reusable_groups &= existing_groups
            refresh_groups = set(normalized_groups) - reusable_groups
            if set(normalized_snapshots) != refresh_groups:
                raise ValueError(
                    "群成员快照未完整覆盖新增、重新启用或机器人身份变化的群。"
                )

            exemption_cursor = await connection.execute(
                """
                SELECT qq_id
                FROM baseline_exemptions
                WHERE kind = 'group_member' AND qq_id IS NOT NULL
                """
            )
            exempt_qq_ids = {
                str(row["qq_id"])
                async for row in exemption_cursor
            }
            normalized_snapshots = {
                group_id: [
                    qq_id
                    for qq_id in members
                    if qq_id not in exempt_qq_ids
                ]
                for group_id, members in normalized_snapshots.items()
            }

            for group_id in sorted(refresh_groups, key=int):
                members = normalized_snapshots[group_id]
                await connection.execute(
                    """
                    INSERT INTO group_baselines(
                        platform_id, group_id, initialized_at, member_count
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(platform_id, group_id) DO UPDATE SET
                        initialized_at = excluded.initialized_at,
                        member_count = excluded.member_count
                    """,
                    (platform_id, group_id, now, len(members)),
                )
                await connection.executemany(
                    """
                    INSERT OR IGNORE INTO group_baseline_members(
                        platform_id, group_id, qq_id, captured_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    [
                        (platform_id, group_id, qq_id, now)
                        for qq_id in members
                    ],
                )
                states.append(
                    GroupBaselineState(
                        platform_id=platform_id,
                        group_id=group_id,
                        initialized_at=now,
                        member_count=len(members),
                    )
                )
            if reusable_groups:
                placeholders = ",".join("?" for _ in reusable_groups)
                reusable_cursor = await connection.execute(
                    f"""
                    SELECT platform_id, group_id, initialized_at, member_count
                    FROM group_baselines
                    WHERE platform_id = ?
                      AND group_id IN ({placeholders})
                    ORDER BY group_id
                    """,
                    (platform_id, *sorted(reusable_groups, key=int)),
                )
                states.extend(
                    [_group_baseline_from_row(row) async for row in reusable_cursor]
                )

            await connection.executemany(
                """
                INSERT INTO group_activations(
                    platform_id, group_id, activated_at, active, discovered_at
                ) VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(platform_id, group_id) DO UPDATE SET
                    active = 1
                """,
                [
                    (platform_id, group_id, now, now)
                    for group_id in normalized_groups
                ],
            )

            await connection.execute(
                """
                INSERT INTO meta(key, value)
                VALUES('active_group_baseline_fingerprint', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (fingerprint,),
            )
            await connection.execute(
                """
                INSERT INTO meta(key, value)
                VALUES('active_group_baseline_platform_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (platform_id,),
            )
            await connection.execute(
                """
                INSERT INTO meta(key, value)
                VALUES('active_group_baseline_self_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (normalized_bot_self_id,),
            )
            await connection.execute(
                """
                INSERT INTO meta(key, value)
                VALUES('active_group_baseline_group_ids', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (json.dumps(normalized_groups, ensure_ascii=False),),
            )
            await _insert_audit(
                connection,
                kind="group_member_baseline_configuration_activated",
                details={
                    "fingerprint": fingerprint,
                    "platform_id": platform_id,
                    "bot_self_id": normalized_bot_self_id,
                    "group_ids": normalized_groups,
                    "group_count": len(normalized_groups),
                    "refreshed_group_ids": sorted(refresh_groups, key=int),
                    "reused_group_ids": sorted(reusable_groups, key=int),
                    "member_rows": sum(
                        len(members)
                        for members in normalized_snapshots.values()
                    ),
                    "unique_members": len(
                        {
                            member
                            for members in normalized_snapshots.values()
                            for member in members
                        }
                    ),
                },
                created_at=now,
            )
        return states

    async def get_active_group_baseline_fingerprint(self) -> str:
        row = await _fetchone(
            self.connection,
            "SELECT value FROM meta WHERE key = 'active_group_baseline_fingerprint'",
        )
        return str(row["value"]) if row else ""

    async def get_active_group_baseline_metadata(self) -> dict[str, Any]:
        cursor = await self.connection.execute(
            """
            SELECT key, value
            FROM meta
            WHERE key IN (
                'active_group_baseline_fingerprint',
                'active_group_baseline_platform_id',
                'active_group_baseline_self_id',
                'active_group_baseline_group_ids'
            )
            """
        )
        values = {str(row["key"]): str(row["value"]) async for row in cursor}
        try:
            group_ids = json.loads(
                values.get("active_group_baseline_group_ids", "[]")
            )
        except json.JSONDecodeError:
            group_ids = []
        if not isinstance(group_ids, list):
            group_ids = []
        return {
            "fingerprint": values.get(
                "active_group_baseline_fingerprint",
                "",
            ),
            "platform_id": values.get(
                "active_group_baseline_platform_id",
                "",
            ),
            "bot_self_id": values.get(
                "active_group_baseline_self_id",
                "",
            ),
            "group_ids": [
                str(group_id)
                for group_id in group_ids
                if str(group_id).isdigit()
            ],
        }

    async def is_group_baseline_configuration_active(
        self,
        fingerprint: str,
    ) -> bool:
        return (
            bool(fingerprint)
            and await self.get_active_group_baseline_fingerprint() == fingerprint
        )

    async def get_group_baseline(
        self,
        *,
        platform_id: str,
        group_id: str,
    ) -> GroupBaselineState | None:
        row = await _fetchone(
            self.connection,
            """
            SELECT platform_id, group_id, initialized_at, member_count
            FROM group_baselines
            WHERE platform_id = ? AND group_id = ?
            """,
            (platform_id, group_id),
        )
        return _group_baseline_from_row(row) if row else None

    async def list_group_baselines(self) -> list[GroupBaselineState]:
        cursor = await self.connection.execute(
            """
            SELECT platform_id, group_id, initialized_at, member_count
            FROM group_baselines
            ORDER BY initialized_at, platform_id, group_id
            """
        )
        return [_group_baseline_from_row(row) async for row in cursor]

    async def group_baseline_stats(self) -> dict[str, int]:
        row = await _fetchone(
            self.connection,
            """
            SELECT
                (SELECT COUNT(*) FROM group_baselines) AS groups,
                (SELECT COUNT(*) FROM group_baseline_members) AS member_rows,
                (
                    SELECT COUNT(DISTINCT qq_id)
                    FROM group_baseline_members
                ) AS unique_members
            """,
        )
        if row is None:
            return {"groups": 0, "member_rows": 0, "unique_members": 0}
        return {
            "groups": int(row["groups"] or 0),
            "member_rows": int(row["member_rows"] or 0),
            "unique_members": int(row["unique_members"] or 0),
        }

    async def is_group_baseline_member(self, qq_id: str) -> bool:
        qq_id = _normalize_qq_id(qq_id)
        row = await _fetchone(
            self.connection,
            """
            SELECT 1
            FROM group_baseline_members
            WHERE qq_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM baseline_exemptions e
                  WHERE e.kind = 'group_member' AND e.qq_id = group_baseline_members.qq_id
              )
            LIMIT 1
            """,
            (qq_id,),
        )
        return row is not None

    async def admin_unlock_baseline(
        self,
        *,
        kind: str,
        platform_id: str,
        group_id: str,
        qq_id: str,
        newapi_user_id: int | None = None,
        operator: str,
        reason: str,
        claim_window_days: int,
        unlocked_at: int | None = None,
    ) -> dict[str, Any]:
        """Atomically remove a baseline lock and create a short-lived QQ grant.

        The exemption tombstone prevents a future baseline refresh from adding the
        same identity back. Existing redemption locks are never removed.
        """
        normalized_kind = str(kind or "").strip().lower()
        if normalized_kind not in {"group_member", "newapi_user", "both"}:
            raise ValueError("解锁类型无效。")
        remove_group = normalized_kind in {"group_member", "both"}
        require_group_lock = normalized_kind in {"group_member", "both"}
        remove_user = normalized_kind in {"newapi_user", "both"}
        platform_id = str(platform_id or "").strip()
        group_id = str(group_id or "").strip()
        if not platform_id or not group_id or len(group_id) > 128:
            raise ValueError("平台实例或群 OpenID 无效。")
        qq_id = _normalize_qq_id(qq_id)
        normalized_operator = str(operator or "").strip()[:120]
        normalized_reason = str(reason or "").strip()[:500]
        if not normalized_operator:
            raise ValueError("缺少管理员身份。")
        if len(normalized_reason) < 2:
            raise ValueError("必须填写至少 2 个字符的解锁原因。")
        days = int(claim_window_days)
        if days <= 0 or days > 30:
            raise ValueError("领取有效期必须在 1 到 30 天之间。")
        normalized_user_id = (
            _normalize_newapi_user_id(newapi_user_id)
            if remove_user
            else None
        )
        now = int(unlocked_at or time.time())
        eligible_until = now + days * 86_400

        async with self._write_transaction() as connection:
            active_site = await _fetchone(
                connection,
                """
                SELECT m.value AS site_key
                FROM meta m
                WHERE m.key = 'active_site_key'
                """,
            )
            site_key = str(active_site["site_key"]) if active_site else ""
            if not site_key:
                raise ValueError("当前站点尚未初始化。")

            group = await _fetchone(
                connection,
                """
                SELECT initialized_at
                FROM group_baselines
                WHERE platform_id = ? AND group_id = ?
                """,
                (platform_id, group_id),
            )
            if group is None:
                raise ValueError("目标群尚未完成成员基线。")

            conflict = await _fetchone(
                connection,
                """
                SELECT id FROM redemptions
                WHERE qq_id = ?
                   OR (site_key = ? AND newapi_user_id = ?)
                LIMIT 1
                """,
                (qq_id, site_key, int(normalized_user_id or -1)),
            )
            if conflict is not None:
                raise ValueError("该 QQ 或 New API ID 已存在领取锁，不能解锁历史记录。")

            existing_join = await _fetchone(
                connection,
                """
                SELECT platform_id, group_id, joined_at, eligible_until
                FROM join_events
                WHERE qq_id = ?
                """,
                (qq_id,),
            )
            if existing_join is not None and str(existing_join["group_id"]) != group_id:
                raise ValueError("该 QQ 已绑定其他群的新人资格，拒绝跨群覆盖。")

            if normalized_kind == "newapi_user":
                blocked_member = await _fetchone(
                    connection,
                    """
                    SELECT 1
                    FROM group_baseline_members
                    WHERE qq_id = ?
                      AND NOT EXISTS (
                          SELECT 1 FROM baseline_exemptions e
                          WHERE e.kind = 'group_member' AND e.qq_id = group_baseline_members.qq_id
                      )
                    LIMIT 1
                    """,
                    (qq_id,),
                )
                if blocked_member is not None:
                    raise ValueError(
                        "指定 QQ 仍在群基线中，请选择“群基线成员 + New API 历史 ID”同时解除。"
                    )

            group_removed = 0
            user_removed = 0
            group_removals: list[tuple[str, str, int]] = []
            if remove_group:
                member_cursor = await connection.execute(
                    """
                    SELECT platform_id, group_id, COUNT(*) AS count
                    FROM group_baseline_members
                    WHERE qq_id = ?
                    GROUP BY platform_id, group_id
                    """,
                    (qq_id,),
                )
                group_removals = [
                    (str(row["platform_id"]), str(row["group_id"]), int(row["count"] or 0))
                    async for row in member_cursor
                ]
                group_removed = sum(item[2] for item in group_removals)
                if require_group_lock and group_removed == 0:
                    raise ValueError("目标 QQ 不在当前群成员基线中，未执行删除。")
            if remove_user:
                user_count = await _fetchone(
                    connection,
                    """
                    SELECT COUNT(*) AS count
                    FROM baseline_user_ids
                    WHERE site_key = ? AND newapi_user_id = ?
                    """,
                    (site_key, int(normalized_user_id)),
                )
                user_removed = int(user_count["count"] or 0) if user_count else 0
                if user_removed == 0:
                    raise ValueError("目标 New API ID 不在当前站点历史基线中，未执行删除。")

            if group_removed:
                await connection.execute(
                    "DELETE FROM group_baseline_members WHERE qq_id = ?",
                    (qq_id,),
                )
                for removed_platform, removed_group, removed_count in group_removals:
                    await connection.execute(
                        """
                        UPDATE group_baselines
                        SET member_count = CASE
                            WHEN member_count > ? THEN member_count - ?
                            ELSE 0
                        END
                        WHERE platform_id = ? AND group_id = ?
                        """,
                        (
                            removed_count,
                            removed_count,
                            removed_platform,
                            removed_group,
                        ),
                    )

            if user_removed:
                await connection.execute(
                    """
                    DELETE FROM baseline_user_ids
                    WHERE site_key = ? AND newapi_user_id = ?
                    """,
                    (site_key, int(normalized_user_id)),
                )
                await connection.execute(
                    """
                    UPDATE sites
                    SET baseline_count = CASE
                        WHEN baseline_count > ? THEN baseline_count - ?
                        ELSE 0
                    END
                    WHERE site_key = ?
                    """,
                    (user_removed, user_removed, site_key),
                )

            if group_removed:
                await connection.execute(
                    """
                    INSERT OR IGNORE INTO baseline_exemptions(
                        scope_key, kind, platform_id, group_id, qq_id,
                        created_at, operator, reason
                    ) VALUES (?, 'group_member', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"group_member:{qq_id}",
                        platform_id,
                        group_id,
                        qq_id,
                        now,
                        normalized_operator,
                        normalized_reason,
                    ),
                )

            if user_removed:
                await connection.execute(
                    """
                    INSERT INTO baseline_exemptions(
                        scope_key, kind, site_key, qq_id, newapi_user_id,
                        created_at, operator, reason
                    ) VALUES (?, 'newapi_user', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"newapi_user:{site_key}:{int(normalized_user_id)}",
                        site_key,
                        qq_id,
                        int(normalized_user_id),
                        now,
                        normalized_operator,
                        normalized_reason,
                    ),
                )

            if existing_join is None:
                await connection.execute(
                    """
                    INSERT INTO join_events(
                        platform_id, group_id, qq_id, joined_at, eligible_until,
                        welcome_sent_at
                    ) VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    (platform_id, group_id, qq_id, now, eligible_until),
                )
            else:
                await connection.execute(
                    """
                    UPDATE join_events
                    SET eligible_until = CASE
                        WHEN eligible_until < ? THEN ?
                        ELSE eligible_until
                    END
                    WHERE qq_id = ?
                    """,
                    (eligible_until, eligible_until, qq_id),
                )

            details = {
                "kind": normalized_kind,
                "operator": normalized_operator,
                "reason": normalized_reason,
                "group_removed": group_removed,
                "newapi_removed": user_removed,
                "eligible_until": eligible_until,
                "policy": "admin_unlock_creates_temporary_claim_window",
            }
            await _insert_audit(
                connection,
                kind="admin_baseline_unlock",
                site_key=site_key,
                newapi_user_id=normalized_user_id,
                qq_id=qq_id,
                details=details,
                created_at=now,
            )

        return {
            "kind": normalized_kind,
            "site_key": site_key,
            "platform_id": platform_id,
            "group_id": group_id,
            "qq_id": qq_id,
            "newapi_user_id": normalized_user_id,
            "group_removed": group_removed,
            "newapi_removed": user_removed,
            "eligible_until": eligible_until,
        }

    async def sync_group_activations(
        self,
        *,
        platform_id: str,
        group_ids: Iterable[str],
        activated_at: int | None = None,
    ) -> dict[str, int]:
        """同步配置群的激活状态；不读取群成员列表，激活时间决定资格起点。"""
        normalized_platform = str(platform_id or "").strip()
        normalized_groups = {
            str(group_id or "").strip()
            for group_id in group_ids
            if str(group_id or "").strip()
        }
        if not normalized_platform or not normalized_groups:
            return {"activated": 0, "deactivated": 0}
        now = int(activated_at or time.time())
        activated = 0
        deactivated = 0
        async with self._write_transaction() as connection:
            for group_id in sorted(normalized_groups):
                row = await _fetchone(
                    connection,
                    """
                    SELECT active FROM group_activations
                    WHERE platform_id = ? AND group_id = ?
                    """,
                    (normalized_platform, group_id),
                )
                if row is None:
                    await connection.execute(
                        """
                        INSERT INTO group_activations(
                            platform_id, group_id, activated_at, active, discovered_at
                        ) VALUES (?, ?, ?, 1, ?)
                        """,
                        (normalized_platform, group_id, now, now),
                    )
                    activated += 1
                elif not bool(row["active"]):
                    await connection.execute(
                        """
                        UPDATE group_activations
                        SET activated_at = ?, active = 1, discovered_at = ?
                        WHERE platform_id = ? AND group_id = ?
                        """,
                        (now, now, normalized_platform, group_id),
                    )
                    activated += 1
            placeholders = ",".join("?" for _ in normalized_groups)
            cursor = await connection.execute(
                f"""
                UPDATE group_activations
                SET active = 0
                WHERE platform_id = ?
                  AND group_id NOT IN ({placeholders})
                  AND active = 1
                """,
                (normalized_platform, *sorted(normalized_groups)),
            )
            deactivated = int(cursor.rowcount or 0)
            await _insert_audit(
                connection,
                kind="group_activation_sync",
                details={
                    "platform_id": normalized_platform,
                    "groups": sorted(normalized_groups),
                    "activated": activated,
                    "deactivated": deactivated,
                },
                created_at=now,
            )
        return {"activated": activated, "deactivated": deactivated}

    async def ensure_group_activation(
        self,
        *,
        platform_id: str,
        group_id: str,
        activated_at: int | None = None,
    ) -> None:
        platform_id = str(platform_id or "").strip()
        group_id = str(group_id or "").strip()
        if not platform_id or not group_id:
            return
        now = int(activated_at or time.time())
        async with self._write_transaction() as connection:
            await connection.execute(
                """
                INSERT INTO group_activations(
                    platform_id, group_id, activated_at, active, discovered_at
                ) VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(platform_id, group_id) DO UPDATE SET
                    active = 1
                """,
                (platform_id, group_id, now, now),
            )

    async def record_official_group_observation(
        self,
        *,
        platform_id: str,
        group_id: str,
        event_kind: str,
        group_name: str = "",
        member_openid: str = "",
        observed_at: int | None = None,
    ) -> None:
        platform_id = str(platform_id or "").strip()
        group_id = str(group_id or "").strip()
        if not platform_id or not group_id:
            return
        now = int(observed_at or time.time())
        async with self._write_transaction() as connection:
            await connection.execute(
                """
                INSERT INTO official_groups(
                    platform_id, group_id, group_name, first_seen_at,
                    last_seen_at, last_event_kind, last_member_openid
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform_id, group_id) DO UPDATE SET
                    group_name = CASE
                        WHEN excluded.group_name <> '' THEN excluded.group_name
                        ELSE official_groups.group_name
                    END,
                    last_seen_at = excluded.last_seen_at,
                    last_event_kind = excluded.last_event_kind,
                    last_member_openid = excluded.last_member_openid
                """,
                (
                    platform_id,
                    group_id,
                    str(group_name or "")[:200],
                    now,
                    now,
                    str(event_kind or "")[:80],
                    str(member_openid or "")[:128],
                ),
            )

    async def list_official_groups(self) -> list[dict[str, Any]]:
        cursor = await self.connection.execute(
            """
            SELECT g.*, COALESCE(a.active, 0) AS active,
                   a.activated_at
            FROM official_groups g
            LEFT JOIN group_activations a
              ON a.platform_id = g.platform_id AND a.group_id = g.group_id
            ORDER BY g.last_seen_at DESC, g.group_id
            """
        )
        return [dict(row) async for row in cursor]

    async def group_activation_stats(
        self,
        *,
        platform_id: str | None = None,
    ) -> dict[str, int]:
        where = "WHERE platform_id = ?" if platform_id else ""
        parameters = (str(platform_id),) if platform_id else ()
        row = await _fetchone(
            self.connection,
            f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN active = 1 THEN 1 ELSE 0 END) AS active,
                   SUM(CASE WHEN active = 0 THEN 1 ELSE 0 END) AS inactive
            FROM group_activations
            {where}
            """,
            parameters,
        )
        return {
            "total": int(row["total"] or 0) if row else 0,
            "active": int(row["active"] or 0) if row else 0,
            "inactive": int(row["inactive"] or 0) if row else 0,
        }

    async def record_join(
        self,
        *,
        platform_id: str,
        group_id: str,
        qq_id: str,
        joined_at: int,
        eligible_until: int,
    ) -> bool:
        qq_id = _normalize_qq_id(qq_id)
        async with self._write_transaction() as connection:
            activation = await _fetchone(
                connection,
                """
                SELECT activated_at, active FROM group_activations
                WHERE platform_id = ? AND group_id = ?
                """,
                (platform_id, group_id),
            )
            if activation is None or not bool(activation["active"]):
                await _insert_audit(
                    connection,
                    kind="group_join_ignored",
                    qq_id=qq_id,
                    details={
                        "platform_id": platform_id,
                        "group_id": group_id,
                        "reason": "group_not_activated",
                    },
                    created_at=int(joined_at),
                )
                return False
            if int(joined_at) < int(activation["activated_at"]):
                await _insert_audit(
                    connection,
                    kind="group_join_ignored",
                    qq_id=qq_id,
                    details={
                        "platform_id": platform_id,
                        "group_id": group_id,
                        "reason": "before_group_activation",
                    },
                    created_at=int(joined_at),
                )
                return False

            legacy_baseline_member = await _fetchone(
                connection,
                """
                SELECT 1 FROM group_baseline_members
                WHERE qq_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM baseline_exemptions e
                      WHERE e.kind = 'group_member' AND e.qq_id = group_baseline_members.qq_id
                  )
                LIMIT 1
                """,
                (qq_id,),
            )
            if legacy_baseline_member is not None:
                await _insert_audit(
                    connection,
                    kind="group_join_ignored",
                    qq_id=qq_id,
                    details={
                        "platform_id": platform_id,
                        "group_id": group_id,
                        "reason": "legacy_baseline_member",
                    },
                    created_at=int(joined_at),
                )
                return False

            existing = await _fetchone(
                connection,
                """
                SELECT 1 FROM join_events
                WHERE qq_id = ?
                """,
                (qq_id,),
            )
            if existing is not None:
                await _insert_audit(
                    connection,
                    kind="group_rejoin_ignored",
                    qq_id=qq_id,
                    details={
                        "platform_id": platform_id,
                        "group_id": group_id,
                        "reason": "global_first_join_already_recorded",
                    },
                    created_at=int(joined_at),
                )
                return False

            await connection.execute(
                """
                INSERT INTO join_events(
                    platform_id, group_id, qq_id, joined_at, eligible_until,
                    welcome_sent_at
                ) VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (
                    platform_id,
                    group_id,
                    qq_id,
                    int(joined_at),
                    int(eligible_until),
                ),
            )
            await _insert_audit(
                connection,
                kind="group_join",
                qq_id=qq_id,
                details={
                    "platform_id": platform_id,
                    "group_id": group_id,
                    "eligible_until": int(eligible_until),
                },
                created_at=int(joined_at),
            )
            return True

    async def mark_welcome_sent(
        self,
        *,
        platform_id: str,
        group_id: str,
        qq_id: str,
        sent_at: int | None = None,
    ) -> None:
        qq_id = _normalize_qq_id(qq_id)
        async with self._write_transaction() as connection:
            await connection.execute(
                """
                UPDATE join_events SET welcome_sent_at = ?
                WHERE platform_id = ? AND group_id = ? AND qq_id = ?
                """,
                (int(sent_at or time.time()), platform_id, group_id, qq_id),
            )

    async def get_valid_join(
        self,
        *,
        platform_id: str,
        group_id: str,
        qq_id: str,
        now: int | None = None,
    ) -> JoinRecord | None:
        qq_id = _normalize_qq_id(qq_id)
        current = int(now or time.time())
        row = await _fetchone(
            self.connection,
            """
            SELECT platform_id, group_id, qq_id, joined_at, eligible_until
            FROM join_events
            WHERE platform_id = ? AND group_id = ? AND qq_id = ?
              AND eligible_until >= ?
              AND EXISTS (
                  SELECT 1 FROM group_activations ga
                  WHERE ga.platform_id = join_events.platform_id
                    AND ga.group_id = join_events.group_id
                    AND ga.active = 1
                    AND join_events.joined_at >= ga.activated_at
              )
            """,
            (platform_id, group_id, qq_id, current),
        )
        if row is None:
            return None
        return JoinRecord(
            platform_id=str(row["platform_id"]),
            group_id=str(row["group_id"]),
            qq_id=str(row["qq_id"]),
            joined_at=int(row["joined_at"]),
            eligible_until=int(row["eligible_until"]),
        )

    async def get_redemption_conflict(
        self,
        *,
        site_key: str,
        newapi_user_id: int,
        qq_id: str,
    ) -> Redemption | None:
        qq_id = _normalize_qq_id(qq_id)
        row = await _fetchone(
            self.connection,
            """
            SELECT * FROM redemptions
            WHERE (site_key = ? AND newapi_user_id = ?)
               OR qq_id = ?
            ORDER BY CASE WHEN newapi_user_id = ? AND qq_id = ? THEN 0 ELSE 1 END
            LIMIT 1
            """,
            (site_key, int(newapi_user_id), qq_id, int(newapi_user_id), qq_id),
        )
        return _redemption_from_row(row) if row else None

    async def reserve_redemption(
        self,
        *,
        site_key: str,
        newapi_user_id: int,
        platform_id: str,
        group_id: str,
        qq_id: str,
        amount_display: str,
        amount_quota: int,
        submitted_at: int,
        group_baseline_fingerprint: str,
    ) -> Redemption:
        qq_id = _normalize_qq_id(qq_id)
        newapi_user_id = _normalize_newapi_user_id(newapi_user_id)
        lock_token = uuid.uuid4().hex
        base_url = ""
        async with self._write_transaction() as connection:
            active_site = await _fetchone(
                connection,
                """
                SELECT m.value AS site_key, s.base_url
                FROM meta m
                JOIN sites s ON s.site_key = m.value
                WHERE m.key = 'active_site_key'
                """,
            )
            if active_site is None or str(active_site["site_key"]) != site_key:
                raise ClaimConflictError("当前站点状态已变化，领取已安全终止。")
            base_url = str(active_site["base_url"])
            if group_baseline_fingerprint:
                active_group_baseline = await _fetchone(
                    connection,
                    """
                    SELECT value FROM meta
                    WHERE key = 'active_group_baseline_fingerprint'
                    """,
                )
                if (
                    active_group_baseline is None
                    or str(active_group_baseline["value"])
                    != group_baseline_fingerprint
                ):
                    raise ClaimConflictError("群成员基线状态已变化，领取已安全终止。")
            valid_join = await _fetchone(
                connection,
                """
                SELECT 1
                FROM join_events j
                JOIN group_activations ga
                  ON ga.platform_id = j.platform_id
                 AND ga.group_id = j.group_id
                WHERE j.platform_id = ?
                  AND j.group_id = ?
                  AND j.qq_id = ?
                  AND ga.active = 1
                  AND j.joined_at >= ga.activated_at
                  AND j.eligible_until >= ?
                LIMIT 1
                """,
                (
                    platform_id,
                    group_id,
                    qq_id,
                    int(submitted_at),
                ),
            )
            if valid_join is None:
                raise ClaimConflictError("领取资格已失效，额度请求未发送。")
            historical_user = await _fetchone(
                connection,
                """
                SELECT 1 FROM baseline_user_ids
                WHERE site_key = ? AND newapi_user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM baseline_exemptions e
                      WHERE e.kind = 'newapi_user'
                        AND e.site_key = baseline_user_ids.site_key
                        AND e.newapi_user_id = baseline_user_ids.newapi_user_id
                  )
                """,
                (site_key, int(newapi_user_id)),
            )
            if historical_user is not None:
                raise ClaimConflictError("该 New API ID 属于永久历史基线。")
            conflict = await _fetchone(
                connection,
                """
                SELECT * FROM redemptions
                WHERE (site_key = ? AND newapi_user_id = ?)
                   OR qq_id = ?
                LIMIT 1
                """,
                (site_key, int(newapi_user_id), qq_id),
            )
            if conflict:
                raise ClaimConflictError(_redemption_conflict_message(conflict))
            try:
                cursor = await connection.execute(
                    """
                    INSERT INTO redemptions(
                        lock_token, site_key, newapi_user_id,
                        platform_id, group_id, qq_id,
                        amount_display, amount_quota, status, submitted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'submitting', ?)
                    """,
                    (
                        lock_token,
                        site_key,
                        newapi_user_id,
                        platform_id,
                        group_id,
                        qq_id,
                        amount_display,
                        int(amount_quota),
                        int(submitted_at),
                    ),
                )
            except aiosqlite.IntegrityError as exc:
                raise ClaimConflictError("该 QQ 或 New API ID 已被其他请求占用。") from exc
            redemption_id = int(cursor.lastrowid)
            await connection.execute(
                """
                    INSERT INTO redemption_attempts(
                    id, lock_token, site_key, newapi_user_id,
                    platform_id, group_id, qq_id,
                    amount_display, amount_quota, status, submitted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'submitting', ?)
                """,
                (
                    redemption_id,
                    lock_token,
                    site_key,
                    newapi_user_id,
                    platform_id,
                    group_id,
                    qq_id,
                    amount_display,
                    int(amount_quota),
                    int(submitted_at),
                ),
            )
            await _insert_audit(
                connection,
                kind="quota_submit_started",
                site_key=site_key,
                newapi_user_id=int(newapi_user_id),
                qq_id=qq_id,
                redemption_id=redemption_id,
                details={
                    "group_id": group_id,
                    "amount_display": amount_display,
                    "amount_quota": int(amount_quota),
                },
                created_at=int(submitted_at),
            )
        redemption = await self.get_redemption(redemption_id)
        assert redemption is not None
        try:
            await self.safety_ledger.persist_lock(
                {
                    "lock_token": redemption.lock_token,
                    "site_key": redemption.site_key,
                    "base_url": base_url,
                    "newapi_user_id": redemption.newapi_user_id,
                    "platform_id": redemption.platform_id,
                    "group_id": redemption.group_id,
                    "qq_id": redemption.qq_id,
                    "amount_display": redemption.amount_display,
                    "amount_quota": redemption.amount_quota,
                    "submitted_at": redemption.submitted_at,
                    "first_recorded_at": int(time.time()),
                }
            )
        except SafetyLedgerError as exc:
            try:
                await self.mark_uncertain(
                    redemption.redemption_id,
                    message=(
                        "永久领取锁安全账本同步失败；额度请求未发送，"
                        "QQ 与 New API ID 已保持永久锁定。"
                    ),
                )
            except Exception:
                pass
            raise ClaimConflictError(
                "永久领取锁安全账本不可用，本次未发送额度；"
                "QQ 与 New API ID 已安全锁定，请管理员检查 Page。"
            ) from exc
        return redemption

    async def mark_granted(
        self,
        redemption_id: int,
        *,
        resolved_at: int | None = None,
        audit_match_id: int | None = None,
        audit_match_request_id: str | None = None,
        source: str = "api_response",
    ) -> None:
        now = int(resolved_at or time.time())
        async with self._write_transaction() as connection:
            row = await _fetchone(
                connection,
                "SELECT * FROM redemptions WHERE id = ?",
                (int(redemption_id),),
            )
            if row is None:
                raise ValueError("兑换记录不存在。")
            current_status = str(row["status"])
            if current_status == "granted":
                return
            if current_status not in {"submitting", "uncertain"}:
                raise ValueError("兑换记录状态不允许标记为成功。")
            cursor = await connection.execute(
                """
                UPDATE redemptions
                SET status = 'granted', resolved_at = ?, last_error = '',
                    audit_match_id = ?, audit_match_request_id = ?
                WHERE id = ? AND status IN ('submitting', 'uncertain')
                """,
                (
                    now,
                    audit_match_id,
                    audit_match_request_id,
                    int(redemption_id),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("兑换记录状态已被其他流程修改。")
            attempt_update = await connection.execute(
                """
                UPDATE redemption_attempts
                SET status = 'granted', resolved_at = ?, last_error = '',
                    audit_match_id = ?, audit_match_request_id = ?
                WHERE id = ? AND status IN (
                    'submitting', 'uncertain', 'manual_not_received_locked'
                )
                """,
                (
                    now,
                    audit_match_id,
                    audit_match_request_id,
                    int(redemption_id),
                ),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError("永久发放尝试历史状态不一致。")
            await _insert_audit(
                connection,
                kind="quota_granted",
                site_key=str(row["site_key"]),
                newapi_user_id=int(row["newapi_user_id"]),
                qq_id=str(row["qq_id"]),
                redemption_id=int(redemption_id),
                details={
                    "source": source,
                    "audit_match_id": audit_match_id,
                    "audit_match_request_id": audit_match_request_id,
                },
                created_at=now,
            )

    async def mark_uncertain(
        self,
        redemption_id: int,
        *,
        message: str,
        updated_at: int | None = None,
    ) -> None:
        now = int(updated_at or time.time())
        async with self._write_transaction() as connection:
            row = await _fetchone(
                connection,
                "SELECT * FROM redemptions WHERE id = ?",
                (int(redemption_id),),
            )
            if row is None:
                raise ValueError("兑换记录不存在。")
            current_status = str(row["status"])
            if current_status == "uncertain":
                return
            if current_status != "submitting":
                raise ValueError("只有发放中的记录可以转为待核对。")
            cursor = await connection.execute(
                """
                UPDATE redemptions
                SET status = 'uncertain', last_error = ?
                WHERE id = ? AND status = 'submitting'
                """,
                (message[:500], int(redemption_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError("兑换记录状态已被其他流程修改。")
            attempt_update = await connection.execute(
                """
                UPDATE redemption_attempts
                SET status = 'uncertain', last_error = ?
                WHERE id = ? AND status = 'submitting'
                """,
                (message[:500], int(redemption_id)),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError("永久发放尝试历史状态不一致。")
            await _insert_audit(
                connection,
                kind="quota_result_uncertain",
                site_key=str(row["site_key"]),
                newapi_user_id=int(row["newapi_user_id"]),
                qq_id=str(row["qq_id"]),
                redemption_id=int(redemption_id),
                details={"message": message[:500]},
                created_at=now,
            )

    async def release_rejected(
        self,
        redemption_id: int,
        *,
        message: str,
        updated_at: int | None = None,
    ) -> None:
        del redemption_id, message, updated_at
        raise ValueError(
            "安全策略禁止释放已建立的永久领取锁；"
            "额度提交一旦进入预占阶段，只能保持待核对或确认到账。"
        )

    async def release_not_received(
        self,
        redemption_id: int,
        *,
        updated_at: int | None = None,
    ) -> None:
        now = int(updated_at or time.time())
        async with self._write_transaction() as connection:
            row = await _fetchone(
                connection,
                "SELECT * FROM redemptions WHERE id = ? AND status = 'uncertain'",
                (int(redemption_id),),
            )
            if row is None:
                raise ValueError("只能释放待核对记录。")
            await _insert_audit(
                connection,
                kind="manual_mark_not_received_locked",
                site_key=str(row["site_key"]),
                newapi_user_id=int(row["newapi_user_id"]),
                qq_id=str(row["qq_id"]),
                redemption_id=int(redemption_id),
                details={
                    "policy": "ambiguous_result_never_unlocks",
                },
                created_at=now,
            )
            lock_update = await connection.execute(
                """
                UPDATE redemptions
                SET last_error = ?
                WHERE id = ? AND status = 'uncertain'
                """,
                (
                    "管理员判断未到账；为绝对防止重复发放，记录仍永久锁定。",
                    int(redemption_id),
                ),
            )
            if lock_update.rowcount != 1:
                raise ValueError("待核对领取锁状态已变化。")
            attempt_update = await connection.execute(
                """
                UPDATE redemption_attempts
                SET status = 'manual_not_received_locked',
                    resolved_at = ?, last_error = ?
                WHERE id = ? AND status = 'uncertain'
                """,
                (
                    now,
                    "管理员判断未到账；为防止重复发放，记录仍永久锁定。",
                    int(redemption_id),
                ),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError("永久发放尝试历史状态不一致。")

    async def recover_submitting_as_uncertain(
        self,
        *,
        recovered_at: int | None = None,
        minimum_age_seconds: int = 120,
    ) -> list[int]:
        now = int(recovered_at or time.time())
        cutoff = now - max(int(minimum_age_seconds), 0)
        recovered: list[int] = []
        async with self._write_transaction() as connection:
            cursor = await connection.execute(
                """
                SELECT *
                FROM redemptions
                WHERE status = 'submitting'
                  AND submitted_at <= ?
                ORDER BY id
                """,
                (cutoff,),
            )
            rows = [row async for row in cursor]
            for row in rows:
                redemption_id = int(row["id"])
                update = await connection.execute(
                    """
                    UPDATE redemptions
                    SET status = 'uncertain', last_error = ?
                    WHERE id = ? AND status = 'submitting'
                    """,
                    (
                        "插件重启时发现未完成提交；结果未知，已永久停止自动重试。",
                        redemption_id,
                    ),
                )
                if update.rowcount != 1:
                    continue
                await connection.execute(
                    """
                    UPDATE redemption_attempts
                    SET status = 'uncertain', last_error = ?
                    WHERE id = ? AND status = 'submitting'
                    """,
                    (
                        "插件重启时发现未完成提交；结果未知，已永久停止自动重试。",
                        redemption_id,
                    ),
                )
                await _insert_audit(
                    connection,
                    kind="quota_submitting_recovered_uncertain",
                    site_key=str(row["site_key"]),
                    newapi_user_id=int(row["newapi_user_id"]),
                    qq_id=str(row["qq_id"]),
                    redemption_id=redemption_id,
                    details={"policy": "never_retry_after_restart"},
                    created_at=now,
                )
                recovered.append(redemption_id)
        return recovered

    async def get_redemption(self, redemption_id: int) -> Redemption | None:
        row = await _fetchone(
            self.connection,
            "SELECT * FROM redemptions WHERE id = ?",
            (int(redemption_id),),
        )
        return _redemption_from_row(row) if row else None

    async def list_uncertain(self, *, site_key: str | None = None) -> list[Redemption]:
        if site_key:
            cursor = await self.connection.execute(
                """
                SELECT * FROM redemptions
                WHERE status = 'uncertain' AND site_key = ?
                ORDER BY submitted_at
                """,
                (site_key,),
            )
        else:
            cursor = await self.connection.execute(
                """
                SELECT * FROM redemptions
                WHERE status = 'uncertain'
                ORDER BY submitted_at
                """
            )
        return [_redemption_from_row(row) async for row in cursor]

    async def stats(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for key, query in {
            "sites": "SELECT COUNT(*) FROM sites",
            "baseline": "SELECT COUNT(*) FROM baseline_user_ids",
            "joins": "SELECT COUNT(*) FROM join_events",
            "granted": "SELECT COUNT(*) FROM redemptions WHERE status = 'granted'",
            "submitting": "SELECT COUNT(*) FROM redemptions WHERE status = 'submitting'",
            "uncertain": "SELECT COUNT(*) FROM redemptions WHERE status = 'uncertain'",
        }.items():
            row = await _fetchone(self.connection, query)
            result[key] = int(row[0]) if row else 0
        return result

    async def record_audit_event(
        self,
        *,
        kind: str,
        details: dict[str, Any],
        site_key: str | None = None,
        newapi_user_id: int | None = None,
        qq_id: str | None = None,
        redemption_id: int | None = None,
        created_at: int | None = None,
    ) -> None:
        normalized_qq = _normalize_qq_id(qq_id) if qq_id else None
        async with self._write_transaction() as connection:
            await _insert_audit(
                connection,
                kind=kind,
                site_key=site_key,
                newapi_user_id=newapi_user_id,
                qq_id=normalized_qq,
                redemption_id=redemption_id,
                details=details,
                created_at=created_at,
            )

    async def record_backup(
        self,
        *,
        kind: str,
        local_path: str | None,
        external_path: str | None,
        checksum: str | None,
        success: bool,
        message: str,
        created_at: int | None = None,
    ) -> None:
        async with self._write_transaction() as connection:
            await connection.execute(
                """
                INSERT INTO backup_runs(
                    created_at, kind, local_path, external_path,
                    checksum, success, message
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(created_at or time.time()),
                    kind,
                    local_path,
                    external_path,
                    checksum,
                    int(success),
                    message[:1000],
                ),
            )

    async def latest_backup(self) -> dict[str, Any] | None:
        row = await _fetchone(
            self.connection,
            "SELECT * FROM backup_runs ORDER BY created_at DESC, id DESC LIMIT 1",
        )
        return dict(row) if row else None

    async def dashboard_overview(
        self,
        *,
        now: int | None = None,
        trend_days: int = 30,
    ) -> dict[str, Any]:
        current = int(now or time.time())
        start_timestamp = current - max(1, int(trend_days) - 1) * 86_400
        counts_row = await _fetchone(
            self.connection,
            """
            SELECT
                (SELECT COUNT(*) FROM sites) AS sites,
                (SELECT COUNT(*) FROM baseline_user_ids) AS baseline,
                (SELECT COUNT(*) FROM group_baselines) AS group_baselines,
                (
                    SELECT COUNT(*) FROM group_baseline_members
                ) AS group_baseline_member_rows,
                (
                    SELECT COUNT(DISTINCT qq_id)
                    FROM group_baseline_members
                ) AS group_baseline_members,
                (SELECT COUNT(*) FROM baseline_exemptions) AS baseline_exemptions,
                (
                    SELECT COUNT(*) FROM baseline_exemptions
                    WHERE kind = 'group_member'
                ) AS group_member_exemptions,
                (
                    SELECT COUNT(*) FROM baseline_exemptions
                    WHERE kind = 'newapi_user'
                ) AS newapi_user_exemptions,
                (SELECT COUNT(*) FROM join_events) AS joins,
                (
                    SELECT COUNT(*) FROM join_events
                    WHERE eligible_until >= ?
                ) AS eligible_joins,
                (
                    SELECT COUNT(*) FROM join_events
                    WHERE eligible_until < ?
                ) AS expired_joins,
                (
                    SELECT COUNT(*) FROM join_events
                    WHERE welcome_sent_at IS NOT NULL
                ) AS welcomed,
                (SELECT COUNT(*) FROM challenges) AS challenges,
                (
                    SELECT COUNT(*) FROM challenges
                    WHERE expires_at >= ?
                ) AS active_challenges,
                (
                    SELECT COUNT(*) FROM challenges
                    WHERE expires_at < ?
                ) AS expired_challenges,
                (SELECT COUNT(*) FROM redemption_attempts) AS redemptions,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status = 'granted'
                ) AS granted,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status = 'submitting'
                ) AS submitting,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status = 'uncertain'
                ) AS uncertain,
                (
                    SELECT COUNT(*) FROM redemptions
                ) AS permanent_locks,
                (
                    SELECT COUNT(DISTINCT qq_id) FROM redemption_attempts
                ) AS redemption_qq,
                (
                    SELECT COUNT(DISTINCT qq_id)
                    FROM redemption_attempts
                    WHERE status = 'granted'
                ) AS granted_qq,
                (
                    SELECT COUNT(DISTINCT qq_id)
                    FROM redemptions
                ) AS locked_qq,
                (
                    SELECT COUNT(DISTINCT site_key || ':' || newapi_user_id)
                    FROM redemption_attempts
                ) AS redemption_newapi_ids,
                (SELECT COUNT(*) FROM audit_events) AS audit_events,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status = 'rejected'
                ) AS rejected,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status = 'manual_not_received_locked'
                ) AS manual_not_received,
                (
                    SELECT COUNT(*) FROM redemption_attempts
                    WHERE status IN (
                        'granted', 'rejected', 'manual_not_received_locked'
                    )
                ) AS completed_attempts,
                (SELECT COUNT(*) FROM backup_runs) AS backup_runs,
                (
                    SELECT COUNT(*) FROM backup_runs
                    WHERE success = 1
                ) AS backup_success,
                (
                    SELECT COUNT(*) FROM backup_runs
                    WHERE success = 0
                ) AS backup_failed,
                (
                    SELECT COALESCE(SUM(amount_quota), 0)
                    FROM redemption_attempts
                    WHERE status = 'granted'
                ) AS granted_quota
            """,
            (current, current, current, current),
        )
        counts = {
            key: int(counts_row[key] or 0)
            for key in counts_row.keys()
        } if counts_row else {}

        trend_cursor = await self.connection.execute(
            """
            WITH RECURSIVE days(day, step) AS (
                SELECT date(?, 'unixepoch', 'localtime'), 1
                UNION ALL
                SELECT date(day, '+1 day'), step + 1
                FROM days
                WHERE step < ?
            ),
            join_totals AS (
                SELECT
                    date(joined_at, 'unixepoch', 'localtime') AS day,
                    COUNT(*) AS joins
                FROM join_events
                WHERE joined_at >= ?
                GROUP BY day
            ),
            grant_totals AS (
                SELECT
                    date(COALESCE(resolved_at, submitted_at), 'unixepoch', 'localtime') AS day,
                    COUNT(*) AS granted,
                    COALESCE(SUM(amount_quota), 0) AS amount_quota
                FROM redemption_attempts
                WHERE status = 'granted'
                  AND COALESCE(resolved_at, submitted_at) >= ?
                GROUP BY day
            )
            SELECT
                days.day,
                COALESCE(join_totals.joins, 0) AS joins,
                COALESCE(grant_totals.granted, 0) AS granted,
                COALESCE(grant_totals.amount_quota, 0) AS amount_quota
            FROM days
            LEFT JOIN join_totals ON join_totals.day = days.day
            LEFT JOIN grant_totals ON grant_totals.day = days.day
            ORDER BY days.day
            """,
            (start_timestamp, max(1, int(trend_days)), start_timestamp, start_timestamp),
        )
        trend = [dict(row) async for row in trend_cursor]

        groups_cursor = await self.connection.execute(
            """
            WITH group_ids AS (
                SELECT group_id FROM join_events
                UNION
                SELECT group_id FROM redemption_attempts
                UNION
                SELECT group_id FROM group_baselines
            ),
            join_totals AS (
                SELECT
                    group_id,
                    COUNT(*) AS joins,
                    SUM(CASE WHEN eligible_until >= ? THEN 1 ELSE 0 END) AS eligible,
                    SUM(CASE WHEN welcome_sent_at IS NOT NULL THEN 1 ELSE 0 END) AS welcomed
                FROM join_events
                GROUP BY group_id
            ),
            redemption_totals AS (
                SELECT
                    group_id,
                    COUNT(*) AS redemptions,
                    SUM(CASE WHEN status = 'granted' THEN 1 ELSE 0 END) AS granted,
                    SUM(CASE WHEN status = 'submitting' THEN 1 ELSE 0 END) AS submitting,
                    SUM(CASE WHEN status = 'uncertain' THEN 1 ELSE 0 END) AS uncertain,
                    SUM(
                        CASE WHEN status = 'granted' THEN amount_quota ELSE 0 END
                    ) AS amount_quota
                FROM redemption_attempts
                GROUP BY group_id
            ),
            baseline_totals AS (
                SELECT
                    group_id,
                    COUNT(*) AS baseline_member_rows,
                    COUNT(DISTINCT qq_id) AS baseline_members
                FROM group_baseline_members
                GROUP BY group_id
            )
            SELECT
                group_ids.group_id,
                COALESCE(join_totals.joins, 0) AS joins,
                COALESCE(join_totals.eligible, 0) AS eligible,
                COALESCE(join_totals.welcomed, 0) AS welcomed,
                COALESCE(redemption_totals.redemptions, 0) AS redemptions,
                COALESCE(redemption_totals.granted, 0) AS granted,
                COALESCE(redemption_totals.submitting, 0) AS submitting,
                COALESCE(redemption_totals.uncertain, 0) AS uncertain,
                COALESCE(redemption_totals.amount_quota, 0) AS amount_quota,
                COALESCE(baseline_totals.baseline_member_rows, 0)
                    AS baseline_member_rows,
                COALESCE(baseline_totals.baseline_members, 0)
                    AS baseline_members
            FROM group_ids
            LEFT JOIN join_totals ON join_totals.group_id = group_ids.group_id
            LEFT JOIN redemption_totals
                ON redemption_totals.group_id = group_ids.group_id
            LEFT JOIN baseline_totals
                ON baseline_totals.group_id = group_ids.group_id
            ORDER BY granted DESC, joins DESC, group_ids.group_id
            """,
            (current,),
        )
        groups = [dict(row) async for row in groups_cursor]

        recent_redemptions_cursor = await self.connection.execute(
            """
            SELECT
                r.id,
                r.newapi_user_id,
                r.group_id,
                r.qq_id,
                r.amount_display,
                r.amount_quota,
                r.status,
                r.submitted_at,
                r.resolved_at,
                r.last_error
            FROM redemption_attempts r
            ORDER BY r.submitted_at DESC, r.id DESC
            LIMIT 8
            """
        )
        recent_redemptions = [
            dict(row) async for row in recent_redemptions_cursor
        ]
        recent_audit_cursor = await self.connection.execute(
            """
            SELECT
                id,
                created_at,
                kind,
                newapi_user_id,
                qq_id,
                redemption_id,
                details
            FROM audit_events
            ORDER BY created_at DESC, id DESC
            LIMIT 8
            """
        )
        recent_audit = [dict(row) async for row in recent_audit_cursor]
        return {
            "counts": counts,
            "trend": trend,
            "groups": groups,
            "recent_redemptions": recent_redemptions,
            "recent_audit": recent_audit,
        }

    async def dashboard_database_health(self) -> dict[str, Any]:
        quick_check = await _fetchone(self.connection, "PRAGMA quick_check")
        journal_mode = await _fetchone(self.connection, "PRAGMA journal_mode")
        foreign_keys = await _fetchone(self.connection, "PRAGMA foreign_keys")
        page_count = await _fetchone(self.connection, "PRAGMA page_count")
        page_size = await _fetchone(self.connection, "PRAGMA page_size")
        freelist_count = await _fetchone(self.connection, "PRAGMA freelist_count")
        schema_version = await _fetchone(
            self.connection,
            "SELECT value FROM meta WHERE key = 'schema_version'",
        )
        required_index_definitions = {
            "uq_redemptions_site_user": (
                "redemptions",
                ("site_key", "newapi_user_id"),
            ),
            "uq_redemptions_qq_global": ("redemptions", ("qq_id",)),
            "uq_join_events_qq_global": ("join_events", ("qq_id",)),
            "uq_challenges_qq_global": ("challenges", ("qq_id",)),
            "uq_redemptions_lock_token": ("redemptions", ("lock_token",)),
            "uq_redemption_attempts_lock_token": (
                "redemption_attempts",
                ("lock_token",),
            ),
        }
        index_health = {
            name: await _unique_index_is_valid(
                self.connection,
                table=table,
                name=name,
                columns=columns,
            )
            for name, (table, columns) in required_index_definitions.items()
        }
        invariants = await _fetchone(
            self.connection,
            """
            SELECT
                (
                    SELECT COUNT(*) FROM (
                        SELECT qq_id
                        FROM redemption_attempts
                        WHERE status = 'granted'
                        GROUP BY qq_id
                        HAVING COUNT(*) > 1
                    )
                ) AS duplicate_granted_qq,
                (
                    SELECT COUNT(*) FROM (
                        SELECT site_key, newapi_user_id
                        FROM redemption_attempts
                        WHERE status = 'granted'
                        GROUP BY site_key, newapi_user_id
                        HAVING COUNT(*) > 1
                    )
                ) AS duplicate_granted_newapi_id,
                (
                    SELECT COUNT(*)
                    FROM redemption_attempts a
                    JOIN group_baseline_members m ON m.qq_id = a.qq_id
                    WHERE a.status = 'granted'
                ) AS baseline_member_grants,
                (
                    SELECT COUNT(*)
                    FROM join_events j
                    JOIN group_baseline_members m ON m.qq_id = j.qq_id
                    WHERE j.eligible_until >= ?
                ) AS active_join_baseline_overlap,
                (
                    SELECT COUNT(*)
                    FROM redemptions r
                    LEFT JOIN redemption_attempts a ON a.id = r.id
                    WHERE a.id IS NULL
                ) AS locks_without_attempt,
                (
                    SELECT COUNT(*)
                    FROM redemption_attempts a
                    LEFT JOIN redemptions r ON r.id = a.id
                    WHERE a.status IN (
                        'submitting',
                        'uncertain',
                        'manual_not_received_locked',
                        'granted'
                    )
                      AND r.id IS NULL
                ) AS attempts_without_lock,
                (
                    SELECT COUNT(*)
                    FROM redemptions r
                    JOIN redemption_attempts a ON a.id = r.id
                    WHERE r.lock_token != a.lock_token
                       OR r.site_key != a.site_key
                       OR r.newapi_user_id != a.newapi_user_id
                       OR r.platform_id != a.platform_id
                       OR r.group_id != a.group_id
                       OR r.qq_id != a.qq_id
                       OR r.amount_display != a.amount_display
                       OR r.amount_quota != a.amount_quota
                       OR r.submitted_at != a.submitted_at
                ) AS lock_attempt_mismatch,
                (
                    SELECT COUNT(*)
                    FROM group_baselines g
                    WHERE (
                        SELECT COUNT(*)
                        FROM group_baseline_members m
                        WHERE m.platform_id = g.platform_id
                          AND m.group_id = g.group_id
                    ) < g.member_count
                ) AS baseline_snapshot_underflow,
                (
                    SELECT COUNT(*)
                    FROM redemptions
                    WHERE lock_token IS NULL OR lock_token = ''
                ) AS empty_lock_tokens
            """,
            (int(time.time()),),
        )
        invariant_payload = {
            key: int(invariants[key] or 0)
            for key in invariants.keys()
        } if invariants else {}
        constraints_ok = (
            all(index_health.values())
            and all(value == 0 for value in invariant_payload.values())
        )
        return {
            "quick_check": str(quick_check[0]) if quick_check else "unknown",
            "journal_mode": str(journal_mode[0]) if journal_mode else "unknown",
            "foreign_keys": bool(int(foreign_keys[0])) if foreign_keys else False,
            "page_count": int(page_count[0]) if page_count else 0,
            "page_size": int(page_size[0]) if page_size else 0,
            "freelist_count": int(freelist_count[0]) if freelist_count else 0,
            "schema_version": (
                int(schema_version["value"]) if schema_version else 0
            ),
            "required_unique_indexes": index_health,
            "security_invariants": invariant_payload,
            "constraints_ok": constraints_ok,
        }

    async def dashboard_table(
        self,
        dataset: str,
        *,
        filters: dict[str, Any] | None = None,
        page: int = 1,
        page_size: int | None = 25,
        now: int | None = None,
    ) -> dict[str, Any]:
        if dataset == "permanent_locks":
            return await self.safety_ledger.dashboard_locks(
                filters=filters,
                page=page,
                page_size=page_size,
            )
        builders = {
            "redemptions": self._dashboard_redemptions_query,
            "joins": self._dashboard_joins_query,
            "baseline": self._dashboard_baseline_query,
            "group_baselines": self._dashboard_group_baselines_query,
            "group_members": self._dashboard_group_members_query,
            "challenges": self._dashboard_challenges_query,
            "audit": self._dashboard_audit_query,
            "backups": self._dashboard_backups_query,
            "sites": self._dashboard_sites_query,
            "baseline_exemptions": self._dashboard_baseline_exemptions_query,
            "official_groups": self._dashboard_official_groups_query,
        }
        builder = builders.get(dataset)
        if builder is None:
            raise ValueError(f"不支持的数据集：{dataset}")
        select_sql, count_sql, parameters = builder(
            filters or {},
            int(now or time.time()),
        )
        count_row = await _fetchone(self.connection, count_sql, tuple(parameters))
        total = int(count_row[0]) if count_row else 0
        query_parameters = list(parameters)
        if page_size is not None:
            normalized_page_size = max(1, int(page_size))
            query_parameters.extend(
                [
                    normalized_page_size,
                    (max(1, int(page)) - 1) * normalized_page_size,
                ]
            )
            select_sql += " LIMIT ? OFFSET ?"
        cursor = await self.connection.execute(select_sql, tuple(query_parameters))
        items = [dict(row) async for row in cursor]
        return {
            "dataset": dataset,
            "items": items,
            "page": max(1, int(page)),
            "page_size": page_size if page_size is not None else total,
            "total": total,
            "pages": (
                max(1, (total + page_size - 1) // page_size)
                if page_size is not None
                else 1
            ),
        }

    @staticmethod
    def _dashboard_redemptions_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "r.site_key", filters.get("site_key"))
        _append_exact_filter(where, parameters, "r.status", filters.get("status"))
        _append_exact_filter(where, parameters, "r.group_id", filters.get("group_id"))
        _append_exact_filter(where, parameters, "r.qq_id", filters.get("qq_id"))
        _append_exact_filter(
            where,
            parameters,
            "r.newapi_user_id",
            filters.get("newapi_user_id"),
            integer=True,
        )
        _append_time_filters(
            where,
            parameters,
            "r.submitted_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            [
                "CAST(r.id AS TEXT)",
                "CAST(r.newapi_user_id AS TEXT)",
                "r.group_id",
                "r.qq_id",
                "r.platform_id",
                "r.status",
                "r.amount_display",
                "r.last_error",
                "s.base_url",
            ],
        )
        clause = _where_clause(where)
        from_sql = """
            FROM redemption_attempts r
            LEFT JOIN sites s ON s.site_key = r.site_key
        """
        columns = """
            SELECT
                r.id,
                r.site_key,
                s.base_url,
                r.newapi_user_id,
                r.platform_id,
                r.group_id,
                r.qq_id,
                r.amount_display,
                r.amount_quota,
                r.status,
                r.submitted_at,
                r.resolved_at,
                r.last_error,
                r.audit_match_id,
                r.audit_match_request_id,
                r.lock_token
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY r.submitted_at DESC, r.id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_joins_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "j.group_id", filters.get("group_id"))
        _append_exact_filter(where, parameters, "j.qq_id", filters.get("qq_id"))
        _append_exact_filter(
            where,
            parameters,
            "j.platform_id",
            filters.get("platform_id"),
        )
        if filters.get("state") == "active":
            where.append("j.eligible_until >= ?")
            parameters.append(now)
        elif filters.get("state") == "expired":
            where.append("j.eligible_until < ?")
            parameters.append(now)
        if filters.get("welcome") == "sent":
            where.append("j.welcome_sent_at IS NOT NULL")
        elif filters.get("welcome") == "pending":
            where.append("j.welcome_sent_at IS NULL")
        _append_time_filters(
            where,
            parameters,
            "j.joined_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["j.group_id", "j.qq_id", "j.platform_id"],
        )
        clause = _where_clause(where)
        from_sql = "FROM join_events j"
        columns = f"""
            SELECT
                j.platform_id,
                j.group_id,
                j.qq_id,
                j.joined_at,
                j.eligible_until,
                j.welcome_sent_at,
                CASE WHEN j.eligible_until >= {now} THEN 'active' ELSE 'expired' END
                    AS eligibility_state,
                (
                    SELECT r.status
                    FROM redemption_attempts r
                    WHERE r.qq_id = j.qq_id
                    ORDER BY r.submitted_at DESC, r.id DESC
                    LIMIT 1
                ) AS claim_status,
                (
                    SELECT r.newapi_user_id
                    FROM redemption_attempts r
                    WHERE r.qq_id = j.qq_id
                    ORDER BY r.submitted_at DESC, r.id DESC
                    LIMIT 1
                ) AS claimed_newapi_user_id
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY j.joined_at DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_baseline_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "b.site_key", filters.get("site_key"))
        _append_exact_filter(
            where,
            parameters,
            "b.newapi_user_id",
            filters.get("newapi_user_id"),
            integer=True,
        )
        _append_time_filters(
            where,
            parameters,
            "b.captured_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["CAST(b.newapi_user_id AS TEXT)", "s.base_url"],
        )
        clause = _where_clause(where)
        from_sql = """
            FROM baseline_user_ids b
            JOIN sites s ON s.site_key = b.site_key
        """
        columns = """
            SELECT
                b.site_key,
                s.base_url,
                b.newapi_user_id,
                b.captured_at
        """
        return (
            f"{columns} {from_sql} {clause} "
            "ORDER BY b.captured_at DESC, b.newapi_user_id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_baseline_exemptions_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "e.kind", filters.get("kind"))
        _append_exact_filter(where, parameters, "e.group_id", filters.get("group_id"))
        _append_exact_filter(where, parameters, "e.qq_id", filters.get("qq_id"))
        _append_exact_filter(where, parameters, "e.site_key", filters.get("site_key"))
        _append_exact_filter(
            where,
            parameters,
            "e.newapi_user_id",
            filters.get("newapi_user_id"),
            integer=True,
        )
        _append_time_filters(
            where,
            parameters,
            "e.created_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            [
                "CAST(e.id AS TEXT)",
                "e.kind",
                "e.site_key",
                "e.platform_id",
                "e.group_id",
                "e.qq_id",
                "CAST(e.newapi_user_id AS TEXT)",
                "e.operator",
                "e.reason",
            ],
        )
        clause = _where_clause(where)
        from_sql = "FROM baseline_exemptions e"
        columns = """
            SELECT
                e.id,
                e.kind,
                e.site_key,
                e.platform_id,
                e.group_id,
                e.qq_id,
                e.newapi_user_id,
                e.created_at,
                e.operator,
                e.reason
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY e.created_at DESC, e.id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_official_groups_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "g.platform_id", filters.get("platform_id"))
        _append_exact_filter(where, parameters, "g.group_id", filters.get("group_id"))
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["g.platform_id", "g.group_id", "g.group_name", "g.last_event_kind"],
        )
        _append_time_filters(
            where,
            parameters,
            "g.last_seen_at",
            filters.get("start"),
            filters.get("end"),
        )
        clause = _where_clause(where)
        from_sql = """
            FROM official_groups g
            LEFT JOIN group_activations a
              ON a.platform_id = g.platform_id AND a.group_id = g.group_id
        """
        columns = """
            SELECT g.platform_id, g.group_id, g.group_name,
                   g.first_seen_at, g.last_seen_at, g.last_event_kind,
                   g.last_member_openid,
                   COALESCE(a.active, 0) AS active,
                   a.activated_at
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY g.last_seen_at DESC, g.group_id",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_group_baselines_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(
            where,
            parameters,
            "g.platform_id",
            filters.get("platform_id"),
        )
        _append_exact_filter(
            where,
            parameters,
            "g.group_id",
            filters.get("group_id"),
        )
        _append_time_filters(
            where,
            parameters,
            "g.initialized_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["g.platform_id", "g.group_id"],
        )
        clause = _where_clause(where)
        from_sql = "FROM group_baselines g"
        columns = """
            SELECT
                g.platform_id,
                g.group_id,
                g.initialized_at,
                g.member_count AS snapshot_member_count,
                (
                    SELECT COUNT(*)
                    FROM group_baseline_members m
                    WHERE m.platform_id = g.platform_id
                      AND m.group_id = g.group_id
                ) AS permanent_member_rows,
                (
                    SELECT COUNT(*)
                    FROM group_baseline_members m
                    WHERE m.platform_id = g.platform_id
                      AND m.group_id = g.group_id
                      AND (
                          SELECT COUNT(DISTINCT m2.group_id)
                          FROM group_baseline_members m2
                          WHERE m2.qq_id = m.qq_id
                      ) > 1
                ) AS cross_group_duplicate_members
        """
        return (
            f"{columns} {from_sql} {clause} "
            "ORDER BY g.initialized_at DESC, g.platform_id, g.group_id",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_group_members_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(
            where,
            parameters,
            "m.platform_id",
            filters.get("platform_id"),
        )
        _append_exact_filter(
            where,
            parameters,
            "m.group_id",
            filters.get("group_id"),
        )
        _append_exact_filter(where, parameters, "m.qq_id", filters.get("qq_id"))
        _append_time_filters(
            where,
            parameters,
            "m.captured_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["m.platform_id", "m.group_id", "m.qq_id"],
        )
        clause = _where_clause(where)
        from_sql = "FROM group_baseline_members m"
        columns = """
            SELECT
                m.platform_id,
                m.group_id,
                m.qq_id,
                m.captured_at,
                'permanent_blocked' AS eligibility_state,
                'plugin_global' AS block_scope,
                (
                    SELECT COUNT(DISTINCT m2.group_id)
                    FROM group_baseline_members m2
                    WHERE m2.qq_id = m.qq_id
                ) AS group_occurrences,
                (
                    SELECT MIN(m2.captured_at)
                    FROM group_baseline_members m2
                    WHERE m2.qq_id = m.qq_id
                ) AS first_captured_at,
                (
                    SELECT COUNT(*)
                    FROM join_events j
                    WHERE j.qq_id = m.qq_id
                ) AS join_record_count,
                (
                    SELECT a.status
                    FROM redemption_attempts a
                    WHERE a.qq_id = m.qq_id
                    ORDER BY a.submitted_at DESC, a.id DESC
                    LIMIT 1
                ) AS latest_claim_status
        """
        return (
            f"{columns} {from_sql} {clause} "
            "ORDER BY m.captured_at DESC, m.group_id, CAST(m.qq_id AS INTEGER)",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_challenges_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "c.site_key", filters.get("site_key"))
        _append_exact_filter(where, parameters, "c.group_id", filters.get("group_id"))
        _append_exact_filter(where, parameters, "c.qq_id", filters.get("qq_id"))
        _append_exact_filter(
            where,
            parameters,
            "c.newapi_user_id",
            filters.get("newapi_user_id"),
            integer=True,
        )
        if filters.get("state") == "active":
            where.append("c.expires_at >= ?")
            parameters.append(now)
        elif filters.get("state") == "expired":
            where.append("c.expires_at < ?")
            parameters.append(now)
        _append_time_filters(
            where,
            parameters,
            "c.created_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            [
                "CAST(c.newapi_user_id AS TEXT)",
                "c.group_id",
                "c.qq_id",
                "c.platform_id",
                "s.base_url",
            ],
        )
        clause = _where_clause(where)
        from_sql = """
            FROM challenges c
            LEFT JOIN sites s ON s.site_key = c.site_key
        """
        columns = f"""
            SELECT
                c.site_key,
                s.base_url,
                c.newapi_user_id,
                c.platform_id,
                c.group_id,
                c.qq_id,
                c.created_at,
                c.expires_at,
                CASE WHEN c.expires_at >= {now} THEN 'active' ELSE 'expired' END
                    AS challenge_state
        """
        return (
            f"{columns} {from_sql} {clause} "
            "ORDER BY c.created_at DESC, c.newapi_user_id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_audit_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "a.site_key", filters.get("site_key"))
        _append_exact_filter(where, parameters, "a.kind", filters.get("kind"))
        _append_exact_filter(where, parameters, "a.qq_id", filters.get("qq_id"))
        _append_exact_filter(
            where,
            parameters,
            "a.newapi_user_id",
            filters.get("newapi_user_id"),
            integer=True,
        )
        _append_time_filters(
            where,
            parameters,
            "a.created_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            [
                "CAST(a.id AS TEXT)",
                "a.kind",
                "CAST(a.newapi_user_id AS TEXT)",
                "a.qq_id",
                "CAST(a.redemption_id AS TEXT)",
                "a.details",
                "s.base_url",
            ],
        )
        clause = _where_clause(where)
        from_sql = """
            FROM audit_events a
            LEFT JOIN sites s ON s.site_key = a.site_key
        """
        columns = """
            SELECT
                a.id,
                a.created_at,
                a.kind,
                a.site_key,
                s.base_url,
                a.newapi_user_id,
                a.qq_id,
                a.redemption_id,
                a.details
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY a.created_at DESC, a.id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_backups_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "b.kind", filters.get("kind"))
        success_filter = str(filters.get("success") or "").strip().lower()
        if success_filter in {"0", "false"}:
            where.append("b.success = 0")
        elif success_filter in {"1", "true"}:
            where.append("b.success = 1")
        _append_time_filters(
            where,
            parameters,
            "b.created_at",
            filters.get("start"),
            filters.get("end"),
        )
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            [
                "CAST(b.id AS TEXT)",
                "b.kind",
                "b.local_path",
                "b.external_path",
                "b.checksum",
                "b.message",
            ],
        )
        clause = _where_clause(where)
        from_sql = "FROM backup_runs b"
        columns = """
            SELECT
                b.id,
                b.created_at,
                b.kind,
                b.local_path,
                b.external_path,
                b.checksum,
                b.success,
                b.message
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY b.created_at DESC, b.id DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )

    @staticmethod
    def _dashboard_sites_query(
        filters: dict[str, Any],
        now: int,
    ) -> tuple[str, str, list[Any]]:
        del now
        where: list[str] = []
        parameters: list[Any] = []
        _append_exact_filter(where, parameters, "s.site_key", filters.get("site_key"))
        _append_search_filter(
            where,
            parameters,
            filters.get("q"),
            ["s.base_url", "s.site_key"],
        )
        clause = _where_clause(where)
        from_sql = """
            FROM sites s
            LEFT JOIN meta m
                ON m.key = 'active_site_key' AND m.value = s.site_key
        """
        columns = """
            SELECT
                s.site_key,
                s.base_url,
                s.initialized_at,
                s.baseline_count,
                CASE WHEN m.value IS NOT NULL THEN 1 ELSE 0 END AS active,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key
                ) AS redemptions,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key AND r.status = 'granted'
                ) AS granted,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key AND r.status = 'submitting'
                ) AS submitting,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key AND r.status = 'uncertain'
                ) AS uncertain,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key AND r.status = 'rejected'
                ) AS rejected,
                (
                    SELECT COUNT(*) FROM redemption_attempts r
                    WHERE r.site_key = s.site_key
                      AND r.status = 'manual_not_received_locked'
                ) AS manual_not_received_locked,
                (
                    SELECT COALESCE(SUM(r.amount_quota), 0)
                    FROM redemption_attempts r
                    WHERE r.site_key = s.site_key AND r.status = 'granted'
                ) AS amount_quota
        """
        return (
            f"{columns} {from_sql} {clause} ORDER BY active DESC, s.initialized_at DESC",
            f"SELECT COUNT(*) {from_sql} {clause}",
            parameters,
        )


async def _fetchone(
    connection: aiosqlite.Connection,
    query: str,
    parameters: tuple[Any, ...] = (),
) -> aiosqlite.Row | None:
    cursor = await connection.execute(query, parameters)
    return await cursor.fetchone()


async def _execute_schema(
    connection: aiosqlite.Connection,
    schema: str,
) -> None:
    for statement in schema.split(";"):
        normalized = statement.strip()
        if normalized:
            await connection.execute(normalized)


async def _apply_column_migrations(
    connection: aiosqlite.Connection,
) -> None:
    for table in ("redemptions", "redemption_attempts"):
        columns = await _table_columns(connection, table)
        if "lock_token" not in columns:
            await connection.execute(
                f"ALTER TABLE {table} ADD COLUMN lock_token TEXT"
            )
        if "audit_match_request_id" not in columns:
            await connection.execute(
                f"ALTER TABLE {table} ADD COLUMN audit_match_request_id TEXT"
            )
    await connection.execute(
        """
        UPDATE redemptions
        SET lock_token = 'legacy-' || printf('%016x', id) || '-' ||
            substr(site_key, 1, 16)
        WHERE lock_token IS NULL OR lock_token = ''
        """
    )
    await connection.execute(
        """
        UPDATE redemption_attempts
        SET lock_token = COALESCE(
            (
                SELECT r.lock_token
                FROM redemptions r
                WHERE r.id = redemption_attempts.id
            ),
            'legacy-attempt-' || printf('%016x', id) || '-' ||
                substr(site_key, 1, 16)
        )
        WHERE lock_token IS NULL OR lock_token = ''
        """
    )


async def _apply_security_migrations(
    connection: aiosqlite.Connection,
) -> None:
    await connection.execute(
        """
        INSERT OR IGNORE INTO redemption_attempts(
            id, lock_token, site_key, newapi_user_id,
            platform_id, group_id, qq_id,
            amount_display, amount_quota, status, submitted_at, resolved_at,
            last_error, audit_match_id, audit_match_request_id
        )
        SELECT
            id, lock_token, site_key, newapi_user_id,
            platform_id, group_id, qq_id,
            amount_display, amount_quota, status, submitted_at, resolved_at,
            last_error, audit_match_id, audit_match_request_id
        FROM redemptions
        """
    )
    await connection.execute(
        """
        INSERT INTO redemptions(
            id, lock_token, site_key, newapi_user_id,
            platform_id, group_id, qq_id,
            amount_display, amount_quota, status, submitted_at, resolved_at,
            last_error, audit_match_id, audit_match_request_id
        )
        SELECT
            a.id,
            a.lock_token,
            a.site_key,
            a.newapi_user_id,
            a.platform_id,
            a.group_id,
            a.qq_id,
            a.amount_display,
            a.amount_quota,
            CASE
                WHEN a.status = 'manual_not_received_locked'
                    THEN 'uncertain'
                ELSE a.status
            END,
            a.submitted_at,
            a.resolved_at,
            a.last_error,
            a.audit_match_id,
            a.audit_match_request_id
        FROM redemption_attempts a
        WHERE a.status IN (
            'submitting',
            'uncertain',
            'manual_not_received_locked',
            'granted'
        )
          AND NOT EXISTS (
              SELECT 1 FROM redemptions r WHERE r.id = a.id
          )
        """
    )
    inconsistent = await _fetchone(
        connection,
        """
        SELECT r.id
        FROM redemptions r
        JOIN redemption_attempts a ON a.id = r.id
        WHERE a.status = 'rejected'
           OR r.lock_token != a.lock_token
           OR r.site_key != a.site_key
           OR r.newapi_user_id != a.newapi_user_id
           OR r.platform_id != a.platform_id
           OR r.group_id != a.group_id
           OR r.qq_id != a.qq_id
           OR r.amount_display != a.amount_display
           OR r.amount_quota != a.amount_quota
           OR r.submitted_at != a.submitted_at
           OR COALESCE(r.audit_match_request_id, '') !=
              COALESCE(a.audit_match_request_id, '')
           OR r.status != CASE
                WHEN a.status = 'manual_not_received_locked'
                    THEN 'uncertain'
                ELSE a.status
              END
        LIMIT 1
        """,
    )
    if inconsistent is not None:
        raise RuntimeError(
            "兑换锁与永久发放尝试历史不一致，已拒绝启动以防止重复发放："
            f"#{int(inconsistent['id'])}"
        )
    for table in (
        "join_events",
        "challenges",
        "redemptions",
        "redemption_attempts",
        "group_baseline_members",
        "baseline_exemptions",
    ):
        invalid = await _fetchone(
            connection,
            f"""
            SELECT qq_id
            FROM {table}
            WHERE qq_id IS NULL
               OR trim(qq_id) = ''
               OR length(qq_id) > 128
            LIMIT 1
            """,
        )
        if invalid is not None:
            raise RuntimeError(
                f"数据库表 {table} 存在未规范化 QQ：{invalid['qq_id']}"
            )
    invalid_exemption = await _fetchone(
        connection,
        """
        SELECT id
        FROM baseline_exemptions
        WHERE kind NOT IN ('group_member', 'newapi_user')
           OR (kind = 'group_member' AND (qq_id IS NULL OR site_key IS NOT NULL))
           OR (kind = 'newapi_user' AND (site_key IS NULL OR newapi_user_id IS NULL))
        LIMIT 1
        """,
    )
    if invalid_exemption is not None:
        raise RuntimeError(
            f"数据库基线解锁记录 {int(invalid_exemption['id'])} 字段不一致。"
        )

    duplicate_cursor = await connection.execute(
        """
        SELECT qq_id, COUNT(*) AS duplicate_count
        FROM redemptions
        GROUP BY qq_id
        HAVING COUNT(*) > 1
        ORDER BY duplicate_count DESC, qq_id
        LIMIT 10
        """
    )
    duplicate_rows = [row async for row in duplicate_cursor]
    if duplicate_rows:
        duplicate_qq = ", ".join(str(row["qq_id"]) for row in duplicate_rows)
        raise RuntimeError(
            "数据库存在跨站点重复 QQ 领取记录，无法启用全局唯一安全约束："
            f"{duplicate_qq}"
        )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_redemptions_site_user
        ON redemptions(site_key, newapi_user_id)
        """
    )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_redemptions_qq_global
        ON redemptions(qq_id)
        """
    )
    duplicate_join = await _fetchone(
        connection,
        """
        SELECT qq_id
        FROM join_events
        GROUP BY qq_id
        HAVING COUNT(*) > 1
        LIMIT 1
        """,
    )
    if duplicate_join is not None:
        raise RuntimeError(
            "数据库存在重复 QQ 入群资格，无法启用全局首次入群约束："
            f"{duplicate_join['qq_id']}"
        )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_join_events_qq_global
        ON join_events(qq_id)
        """
    )
    duplicate_challenge = await _fetchone(
        connection,
        """
        SELECT qq_id
        FROM challenges
        GROUP BY qq_id
        HAVING COUNT(*) > 1
        LIMIT 1
        """,
    )
    if duplicate_challenge is not None:
        raise RuntimeError(
            "数据库存在重复 QQ 历史验证记录，无法启用兼容唯一约束："
            f"{duplicate_challenge['qq_id']}"
        )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_challenges_qq_global
        ON challenges(qq_id)
        """
    )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_redemptions_lock_token
        ON redemptions(lock_token)
        """
    )
    await connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_redemption_attempts_lock_token
        ON redemption_attempts(lock_token)
        """
    )
    await _verify_unique_index(
        connection,
        table="redemptions",
        name="uq_redemptions_site_user",
        columns=("site_key", "newapi_user_id"),
    )
    await _verify_unique_index(
        connection,
        table="redemptions",
        name="uq_redemptions_qq_global",
        columns=("qq_id",),
    )
    await _verify_unique_index(
        connection,
        table="join_events",
        name="uq_join_events_qq_global",
        columns=("qq_id",),
    )
    await _verify_unique_index(
        connection,
        table="challenges",
        name="uq_challenges_qq_global",
        columns=("qq_id",),
    )
    await _verify_unique_index(
        connection,
        table="redemptions",
        name="uq_redemptions_lock_token",
        columns=("lock_token",),
    )
    await _verify_unique_index(
        connection,
        table="redemption_attempts",
        name="uq_redemption_attempts_lock_token",
        columns=("lock_token",),
    )


async def _table_columns(
    connection: aiosqlite.Connection,
    table: str,
) -> set[str]:
    cursor = await connection.execute(f"PRAGMA table_info({table})")
    return {str(row["name"]) async for row in cursor}


async def _verify_unique_index(
    connection: aiosqlite.Connection,
    *,
    table: str,
    name: str,
    columns: tuple[str, ...],
) -> None:
    cursor = await connection.execute(f"PRAGMA index_list({table})")
    indexes = {
        str(row["name"]): int(row["unique"])
        async for row in cursor
    }
    if indexes.get(name) != 1:
        raise RuntimeError(f"数据库唯一索引 {name} 缺失或定义无效。")
    info_cursor = await connection.execute(f"PRAGMA index_info({name})")
    actual_columns = tuple(
        str(row["name"])
        for row in await info_cursor.fetchall()
    )
    if actual_columns != columns:
        raise RuntimeError(f"数据库唯一索引 {name} 的列定义不正确。")


async def _unique_index_is_valid(
    connection: aiosqlite.Connection,
    *,
    table: str,
    name: str,
    columns: tuple[str, ...],
) -> bool:
    cursor = await connection.execute(f"PRAGMA index_list({table})")
    indexes = {
        str(row["name"]): int(row["unique"])
        async for row in cursor
    }
    if indexes.get(name) != 1:
        return False
    info_cursor = await connection.execute(f"PRAGMA index_info({name})")
    actual_columns = tuple(
        str(row["name"])
        for row in await info_cursor.fetchall()
    )
    return actual_columns == columns


def _append_exact_filter(
    where: list[str],
    parameters: list[Any],
    column: str,
    value: Any,
    *,
    integer: bool = False,
) -> None:
    if value in (None, ""):
        return
    if integer:
        try:
            value = int(value)
        except (TypeError, ValueError):
            where.append("1 = 0")
            return
    where.append(f"{column} = ?")
    parameters.append(value)


def _normalize_qq_id(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("QQ/OpenID 不能为空。")
    if len(raw) > 128 or any(ord(char) < 32 for char in raw):
        raise ValueError("QQ/OpenID 格式无效。")
    if raw.isdigit():
        normalized = str(int(raw))
        if normalized == "0":
            raise ValueError("QQ/OpenID 格式无效。")
        return normalized
    return raw


def _normalize_newapi_user_id(value: Any) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("New API ID 必须是有效正整数。") from exc
    if normalized <= 0 or normalized > 9_223_372_036_854_775_807:
        raise ValueError("New API ID 超出 SQLite 安全整数范围。")
    return normalized


def _lock_matches_row(
    lock: Mapping[str, Any],
    row: aiosqlite.Row,
) -> bool:
    return (
        str(row["lock_token"]) == str(lock["lock_token"])
        and str(row["site_key"]) == str(lock["site_key"])
        and int(row["newapi_user_id"]) == int(lock["newapi_user_id"])
        and str(row["platform_id"]) == str(lock["platform_id"])
        and str(row["group_id"]) == str(lock["group_id"])
        and str(row["qq_id"]) == str(lock["qq_id"])
        and str(row["amount_display"]) == str(lock["amount_display"])
        and int(row["amount_quota"]) == int(lock["amount_quota"])
        and int(row["submitted_at"]) == int(lock["submitted_at"])
    )


def _append_time_filters(
    where: list[str],
    parameters: list[Any],
    column: str,
    start: Any,
    end: Any,
) -> None:
    try:
        start_value = int(start) if start not in (None, "") else None
    except (TypeError, ValueError):
        start_value = None
    try:
        end_value = int(end) if end not in (None, "") else None
    except (TypeError, ValueError):
        end_value = None
    if start_value is not None:
        where.append(f"{column} >= ?")
        parameters.append(start_value)
    if end_value is not None:
        where.append(f"{column} <= ?")
        parameters.append(end_value)


def _append_search_filter(
    where: list[str],
    parameters: list[Any],
    value: Any,
    columns: list[str],
) -> None:
    search = str(value or "").strip()
    if not search:
        return
    where.append("(" + " OR ".join(f"COALESCE({column}, '') LIKE ?" for column in columns) + ")")
    parameters.extend([f"%{search}%"] * len(columns))


def _where_clause(where: list[str]) -> str:
    return "WHERE " + " AND ".join(where) if where else ""


async def _insert_audit(
    connection: aiosqlite.Connection,
    *,
    kind: str,
    site_key: str | None = None,
    newapi_user_id: int | None = None,
    qq_id: str | None = None,
    redemption_id: int | None = None,
    details: dict[str, Any] | None = None,
    created_at: int | None = None,
) -> None:
    await connection.execute(
        """
        INSERT INTO audit_events(
            created_at, kind, site_key, newapi_user_id, qq_id,
            redemption_id, details
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(created_at or time.time()),
            kind,
            site_key,
            newapi_user_id,
            qq_id,
            redemption_id,
            json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
        ),
    )


def _site_from_row(row: aiosqlite.Row) -> SiteState:
    return SiteState(
        site_key=str(row["site_key"]),
        base_url=str(row["base_url"]),
        initialized_at=int(row["initialized_at"]),
        baseline_count=int(row["baseline_count"]),
    )


def _group_baseline_from_row(row: aiosqlite.Row) -> GroupBaselineState:
    return GroupBaselineState(
        platform_id=str(row["platform_id"]),
        group_id=str(row["group_id"]),
        initialized_at=int(row["initialized_at"]),
        member_count=int(row["member_count"]),
    )


def _redemption_from_row(row: aiosqlite.Row) -> Redemption:
    return Redemption(
        redemption_id=int(row["id"]),
        lock_token=str(row["lock_token"]),
        site_key=str(row["site_key"]),
        newapi_user_id=int(row["newapi_user_id"]),
        platform_id=str(row["platform_id"]),
        group_id=str(row["group_id"]),
        qq_id=str(row["qq_id"]),
        amount_display=str(row["amount_display"]),
        amount_quota=int(row["amount_quota"]),
        status=str(row["status"]),
        submitted_at=int(row["submitted_at"]),
        resolved_at=int(row["resolved_at"]) if row["resolved_at"] is not None else None,
        last_error=str(row["last_error"] or ""),
        audit_match_id=(
            int(row["audit_match_id"]) if row["audit_match_id"] is not None else None
        ),
        audit_match_request_id=(
            str(row["audit_match_request_id"])
            if row["audit_match_request_id"] is not None
            else None
        ),
    )


def _redemption_conflict_message(row: aiosqlite.Row) -> str:
    status = str(row["status"])
    if status == "granted":
        return "该 QQ 或 New API ID 已领取过新人礼。"
    if status == "uncertain":
        return f"该领取记录正在人工核对，记录号 #{int(row['id'])}。"
    return "该 QQ 或 New API ID 正在发放处理中。"
