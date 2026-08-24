from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

from .client import NewApiClient
from .config import QUOTA_PER_UNIT, GiftConfig
from .database import GiftDatabase
from .onebot import group_baseline_fingerprint
from .security import is_sensitive_key, redact_sensitive_text
from .service import GiftService

PAGE_DATASETS = {
    "redemptions",
    "joins",
    "baseline",
    "group_baselines",
    "group_members",
    "challenges",
    "audit",
    "backups",
    "sites",
    "permanent_locks",
    "baseline_exemptions",
    "official_groups",
}
PAGE_MAX_PAGE_SIZE = 200
PAGE_EXPORT_MAX_ROWS = 50_000
REMOTE_TOTAL_CACHE_SECONDS = 60
REMOTE_TOTAL_MIN_REFRESH_SECONDS = 15
REMOTE_TOTAL_TIMEOUT_SECONDS = 8


class PageRequestError(ValueError):
    pass

EXPORT_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "redemptions": [
        ("id", "记录ID"),
        ("lock_token", "永久锁标识"),
        ("base_url", "站点"),
        ("newapi_user_id", "New API ID"),
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("qq_id", "QQ"),
        ("amount_display", "发放金额"),
        ("amount_quota", "发放Quota"),
        ("status", "状态"),
        ("submitted_at", "提交时间戳"),
        ("resolved_at", "完成时间戳"),
        ("last_error", "最后错误"),
        ("audit_match_id", "New API审计ID"),
        ("audit_match_request_id", "New API请求ID"),
    ],
    "joins": [
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("qq_id", "QQ"),
        ("joined_at", "入群时间戳"),
        ("eligible_until", "领取截止时间戳"),
        ("welcome_sent_at", "欢迎发送时间戳"),
        ("eligibility_state", "资格状态"),
        ("claim_status", "领取状态"),
        ("claimed_newapi_user_id", "已绑定New API ID"),
    ],
    "baseline": [
        ("site_key", "站点指纹"),
        ("base_url", "站点"),
        ("newapi_user_id", "历史New API ID"),
        ("captured_at", "基线采集时间戳"),
    ],
    "group_baselines": [
        ("active_configuration", "当前配置"),
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("initialized_at", "基线完成时间戳"),
        ("snapshot_member_count", "最近快照人数"),
        ("permanent_member_rows", "永久禁领记录"),
        ("cross_group_duplicate_members", "跨群重复成员"),
    ],
    "group_members": [
        ("platform_id", "平台实例"),
        ("group_id", "快照群"),
        ("qq_id", "QQ"),
        ("captured_at", "采集时间戳"),
        ("first_captured_at", "首次采集时间戳"),
        ("eligibility_state", "资格状态"),
        ("block_scope", "禁领范围"),
        ("group_occurrences", "出现群数"),
        ("join_record_count", "历史新人记录数"),
        ("latest_claim_status", "最近发放状态"),
    ],
    "challenges": [
        ("site_key", "站点指纹"),
        ("base_url", "站点"),
        ("newapi_user_id", "New API ID"),
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("qq_id", "QQ"),
        ("created_at", "历史验证创建时间戳"),
        ("expires_at", "历史验证过期时间戳"),
        ("challenge_state", "历史验证状态"),
    ],
    "audit": [
        ("id", "审计ID"),
        ("created_at", "时间戳"),
        ("kind", "事件类型"),
        ("site_key", "站点指纹"),
        ("base_url", "站点"),
        ("newapi_user_id", "New API ID"),
        ("qq_id", "QQ"),
        ("redemption_id", "领取记录ID"),
        ("details_text", "安全详情"),
    ],
    "backups": [
        ("id", "备份ID"),
        ("created_at", "时间戳"),
        ("kind", "备份类型"),
        ("local_path", "本地路径"),
        ("local_exists", "本地文件存在"),
        ("external_path", "外部路径"),
        ("external_exists", "外部文件存在"),
        ("checksum", "SHA-256"),
        ("checksum_file_exists", "校验文件存在"),
        ("success", "记录结果"),
        ("message", "结果说明"),
    ],
    "sites": [
        ("active", "当前站点"),
        ("base_url", "站点"),
        ("site_key", "站点指纹"),
        ("initialized_at", "初始化时间戳"),
        ("baseline_count", "基线人数"),
        ("redemptions", "领取记录"),
        ("granted", "成功发放"),
        ("submitting", "发放中"),
        ("uncertain", "待核对"),
        ("rejected", "明确拒绝"),
        ("manual_not_received_locked", "人工未到账永久锁定"),
        ("amount_quota", "累计Quota"),
        ("amount_display", "累计金额"),
    ],
    "permanent_locks": [
        ("lock_token", "永久锁标识"),
        ("base_url", "站点"),
        ("site_key", "站点指纹"),
        ("newapi_user_id", "New API ID"),
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("qq_id", "QQ"),
        ("amount_display", "发放金额"),
        ("amount_quota", "发放Quota"),
        ("submitted_at", "额度提交时间戳"),
        ("first_recorded_at", "锁账本首次记录时间戳"),
    ],
    "baseline_exemptions": [
        ("id", "解锁记录ID"),
        ("kind", "解锁类型"),
        ("site_key", "站点指纹"),
        ("platform_id", "平台实例"),
        ("group_id", "群号"),
        ("qq_id", "指定QQ"),
        ("newapi_user_id", "New API ID"),
        ("created_at", "解锁时间戳"),
        ("operator", "操作人"),
        ("reason", "解锁原因"),
    ],
    "official_groups": [
        ("platform_id", "平台实例"),
        ("group_id", "群 OpenID"),
        ("group_name", "群名称"),
        ("first_seen_at", "首次发现时间戳"),
        ("last_seen_at", "最近事件时间戳"),
        ("last_event_kind", "最近事件"),
        ("last_member_openid", "最近成员 OpenID"),
        ("active", "当前已激活"),
        ("activated_at", "激活时间戳"),
    ],
}


class GiftPageApi:
    def __init__(
        self,
        *,
        database_provider: Callable[[], GiftDatabase | None],
        client_provider: Callable[[], NewApiClient | None],
        service_provider: Callable[[], GiftService | None],
        config_provider: Callable[[], GiftConfig | None],
        data_dir_provider: Callable[[], Path | None],
        config_error_provider: Callable[[], str],
        group_security_error_provider: Callable[[], str] | None = None,
        plugin_version: str,
    ) -> None:
        self._database_provider = database_provider
        self._client_provider = client_provider
        self._service_provider = service_provider
        self._config_provider = config_provider
        self._data_dir_provider = data_dir_provider
        self._config_error_provider = config_error_provider
        self._group_security_error_provider = (
            group_security_error_provider or (lambda: "")
        )
        self.plugin_version = plugin_version
        self._remote_total_cache: (
            tuple[float, int, int | None, str] | None
        ) = None
        self._remote_total_lock = asyncio.Lock()

    async def overview(self, *, refresh_remote: bool = False) -> dict[str, Any]:
        generated_at = int(time.time())
        config = self._config_provider()
        service = self._service_provider()
        database = self._database_provider()

        if database is None:
            return self._redact_payload({
                "generated_at": generated_at,
                "plugin_version": self.plugin_version,
                "ready": False,
                "service": {
                    "state": "database_unavailable",
                    "ready": False,
                    "connection_ok": False,
                    "lock_reason": self._safe_text(
                        self._config_error_provider() or "数据库尚未初始化。"
                    ),
                },
                "configuration": self._configuration_payload(config),
                "counts": {},
                "trend": [],
                "groups": [],
                "recent_redemptions": [],
                "recent_audit": [],
                "sites": [],
                "group_security": {
                    "ready": False,
                    "configured_groups": (
                        len(config.enabled_group_ids) if config else 0
                    ),
                    "initialized_groups": 0,
                    "missing_groups": (
                        sorted(config.enabled_group_ids) if config else []
                    ),
                    "member_rows": 0,
                    "unique_members": 0,
                    "activation_total": 0,
                    "activation_inactive": 0,
                },
                "database": self._database_file_payload(None),
                "backups": self._backup_health_payload(config),
                "remote": {
                    "user_total": None,
                    "error": "数据库尚未初始化。",
                    "checked_at": None,
                },
            })

        overview_task = asyncio.create_task(
            database.dashboard_overview(now=generated_at, trend_days=30)
        )
        health_task = asyncio.create_task(database.dashboard_database_health())
        ledger_health_task = asyncio.create_task(database.safety_ledger_health())
        sites_task = asyncio.create_task(
            database.dashboard_table(
                "sites",
                page=1,
                page_size=None,
                now=generated_at,
            )
        )
        latest_backup_task = asyncio.create_task(database.latest_backup())
        official_groups_task = asyncio.create_task(database.list_official_groups())
        group_activation_stats_task = asyncio.create_task(
            database.group_activation_stats()
        )
        remote_task = asyncio.create_task(
            self._remote_user_total(refresh=refresh_remote)
        )
        (
            overview,
            database_health,
            ledger_health,
            sites,
            latest_backup,
            official_groups,
            group_activation_stats,
            remote,
        ) = await asyncio.gather(
            overview_task,
            health_task,
            ledger_health_task,
            sites_task,
            latest_backup_task,
            official_groups_task,
            group_activation_stats_task,
            remote_task,
        )

        counts = overview["counts"]
        granted_quota = int(counts.get("granted_quota") or 0)
        counts["granted_amount_display"] = _quota_to_display(granted_quota)

        overview["trend"] = [
            {
                **item,
                "amount_display": _quota_to_display(int(item["amount_quota"] or 0)),
            }
            for item in overview["trend"]
        ]
        overview["groups"] = [
            {
                **item,
                "amount_display": _quota_to_display(int(item["amount_quota"] or 0)),
            }
            for item in overview["groups"]
        ]
        overview["recent_redemptions"] = self._sanitize_rows(
            "redemptions",
            overview["recent_redemptions"],
        )
        overview["recent_audit"] = self._sanitize_rows(
            "audit",
            overview["recent_audit"],
        )
        site_rows = self._sanitize_rows("sites", sites["items"])
        active_site = next(
            (item for item in site_rows if bool(item.get("active"))),
            None,
        )
        counts["baseline_all_sites"] = int(counts.get("baseline") or 0)
        if active_site is not None:
            counts["baseline"] = int(active_site.get("baseline_count") or 0)
        counts["new_users_since_baseline_estimate"] = (
            max(int(remote["user_total"]) - int(counts.get("baseline") or 0), 0)
            if remote["user_total"] is not None
            else None
        )
        configured_groups = set(config.enabled_group_ids) if config else set()
        legacy_group_stats = (
            await database.group_baseline_stats() if not official_groups else {}
        )
        active_group_rows = [
            row
            for row in official_groups
            if str(row.get("group_id") or "") in configured_groups
        ]
        initialized_groups = {
            str(row["group_id"])
            for row in active_group_rows
            if bool(row.get("active"))
        }
        if not official_groups:
            initialized_groups = (
                set(configured_groups)
                if legacy_group_stats.get("groups")
                else set()
            )
        missing_groups = sorted(configured_groups - initialized_groups)
        group_platform_id = (
            str(active_group_rows[0].get("platform_id") or "")
            if active_group_rows
            else ""
        )
        group_bot_self_id = ""
        group_security_ready = bool(configured_groups) and not missing_groups
        if not official_groups:
            group_security_ready = bool(configured_groups) and int(
                legacy_group_stats.get("groups") or 0
            ) >= len(configured_groups)
        group_security = {
            "ready": group_security_ready and not missing_groups,
            "platform_id": group_platform_id,
            "bot_self_id": group_bot_self_id,
            "fingerprint": "event-time-activation",
            "configured_groups": len(configured_groups),
            "initialized_groups": len(initialized_groups),
            "missing_groups": missing_groups,
            "error": self._safe_text(self._group_security_error_provider()),
            "member_rows": int(legacy_group_stats.get("member_rows") or 0),
            "unique_members": int(legacy_group_stats.get("unique_members") or 0),
            "per_group": active_group_rows,
            "activation_total": int(group_activation_stats.get("total") or 0),
            "activation_inactive": int(group_activation_stats.get("inactive") or 0),
        }
        fully_ready = bool(
            service
            and service.ready
            and group_security["ready"]
        )
        public_lock_reason = (
            service.lock_reason
            if service and not service.ready
            else (
                "白名单群尚未完成激活；请确认官方机器人已收到群事件。"
                if not group_security["ready"]
                else ""
            )
        )

        payload = {
            "generated_at": generated_at,
            "plugin_version": self.plugin_version,
            "ready": fully_ready,
            "service": {
                "state": (
                    "ready"
                    if fully_ready
                    else "group_activation_pending"
                    if service and service.ready
                    else "locked"
                    if service
                    else "configuration_error"
                ),
                "ready": fully_ready,
                "newapi_ready": bool(service and service.ready),
                "connection_ok": bool(service and service.connection_ok),
                "lock_reason": self._safe_text(
                    public_lock_reason
                    if service
                    else self._config_error_provider()
                ),
            },
            "configuration": self._configuration_payload(config),
            "counts": counts,
            "trend": overview["trend"],
            "groups": overview["groups"],
            "recent_redemptions": overview["recent_redemptions"],
            "recent_audit": overview["recent_audit"],
            "sites": site_rows,
            "active_site": active_site,
            "group_security": group_security,
            "official_groups": official_groups,
            "database": {
                **database_health,
                **self._database_file_payload(database.path),
                "permanent_lock_ledger": ledger_health,
            },
            "backups": {
                **self._backup_health_payload(config),
                "latest": self._sanitize_backup_row(latest_backup),
                "inventory": await self._backup_inventory(config),
            },
            "remote": remote,
        }
        return self._redact_payload(payload)

    async def admin_unlock(
        self,
        payload: dict[str, Any],
        *,
        operator: str,
    ) -> dict[str, Any]:
        database = self._require_database()
        if not isinstance(payload, dict):
            raise PageRequestError("请求内容必须是 JSON 对象。")
        if str(payload.get("confirmation") or "").strip() != "确认解锁":
            raise PageRequestError("请输入确认词“确认解锁”后再执行。")
        kind = str(payload.get("kind") or "").strip().lower()
        if kind not in {"group_member", "newapi_user", "both"}:
            raise PageRequestError("解锁类型只能是 group_member、newapi_user 或 both。")
        config = self._config_provider()
        try:
            result = await database.admin_unlock_baseline(
                kind=kind,
                platform_id=str(payload.get("platform_id") or "").strip(),
                group_id=str(payload.get("group_id") or "").strip(),
                qq_id=str(payload.get("qq_id") or "").strip(),
                newapi_user_id=payload.get("newapi_user_id"),
                operator=operator,
                reason=str(payload.get("reason") or "").strip(),
                claim_window_days=int(
                    payload.get("claim_window_days")
                    or (config.claim_window_days if config else 7)
                ),
            )
        except (TypeError, ValueError) as exc:
            raise PageRequestError(self._safe_text(exc)) from exc
        return self._redact_payload({
            "success": True,
            "message": "基线锁已解除，指定 QQ 已获得临时领取资格。",
            "result": result,
        })

    async def table(self, params: dict[str, Any]) -> dict[str, Any]:
        database = self._require_database()
        dataset = self._dataset(params.get("dataset"))
        page = _bounded_int(params.get("page"), default=1, minimum=1, maximum=1_000_000)
        page_size = _bounded_int(
            params.get("page_size"),
            default=25,
            minimum=10,
            maximum=PAGE_MAX_PAGE_SIZE,
        )
        result = await database.dashboard_table(
            dataset,
            filters=self._filters(params),
            page=page,
            page_size=page_size,
        )
        result["items"] = self._sanitize_rows(dataset, result["items"])
        if dataset == "group_baselines":
            result["items"] = self._enrich_group_baseline_rows(
                result["items"],
                group_metadata=(
                    await database.get_active_group_baseline_metadata()
                ),
                config=self._config_provider(),
            )
        return self._redact_payload(result)

    async def export(self, params: dict[str, Any]) -> dict[str, Any]:
        database = self._require_database()
        dataset = self._dataset(params.get("dataset"))
        preview = await database.dashboard_table(
            dataset,
            filters=self._filters(params),
            page=1,
            page_size=1,
        )
        if int(preview.get("total") or 0) > PAGE_EXPORT_MAX_ROWS:
            raise PageRequestError(
                f"导出结果超过 {PAGE_EXPORT_MAX_ROWS} 行，请增加筛选条件后重试。"
            )
        result = await database.dashboard_table(
            dataset,
            filters=self._filters(params),
            page=1,
            page_size=None,
        )
        rows = self._sanitize_rows(dataset, result["items"])
        if dataset == "group_baselines":
            rows = self._enrich_group_baseline_rows(
                rows,
                group_metadata=(
                    await database.get_active_group_baseline_metadata()
                ),
                config=self._config_provider(),
            )
        columns = EXPORT_COLUMNS[dataset]
        stream = StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow([label for _, label in columns])
        for row in rows:
            writer.writerow(
                [_csv_value(row.get(column)) for column, _ in columns]
            )
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        payload = {
            "filename": f"newapi-gift-{dataset}-{stamp}.csv",
            "content": "\ufeff" + stream.getvalue(),
            "rows": len(rows),
            "content_type": "text/csv;charset=utf-8",
        }
        return self._redact_payload(payload)

    def safe_text(self, value: Any) -> str:
        return self._safe_text(value)

    def _require_database(self) -> GiftDatabase:
        database = self._database_provider()
        if database is None:
            raise RuntimeError("数据库尚未初始化。")
        return database

    @staticmethod
    def _dataset(value: Any) -> str:
        dataset = str(value or "redemptions").strip().lower()
        if dataset not in PAGE_DATASETS:
            raise PageRequestError("请求的数据集不存在。")
        return dataset

    @staticmethod
    def _filters(params: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "q",
            "status",
            "group_id",
            "qq_id",
            "newapi_user_id",
            "platform_id",
            "site_key",
            "state",
            "welcome",
            "kind",
            "success",
            "lock_token",
            "base_url",
            "amount_display",
            "amount_quota",
            "start",
            "end",
        }
        return {
            key: params[key]
            for key in allowed
            if key in params and params[key] not in (None, "")
        }

    async def _remote_user_total(self, *, refresh: bool) -> dict[str, Any]:
        now_monotonic = time.monotonic()
        cache = self._remote_total_cache
        if cache is not None:
            cache_age = now_monotonic - cache[0]
            allowed_age = (
                REMOTE_TOTAL_MIN_REFRESH_SECONDS
                if refresh
                else REMOTE_TOTAL_CACHE_SECONDS
            )
            if cache_age < allowed_age:
                _, checked_at, total, error = cache
                return {
                    "user_total": total,
                    "error": error,
                    "checked_at": checked_at,
                    "cached": True,
                }

        async with self._remote_total_lock:
            now_monotonic = time.monotonic()
            cache = self._remote_total_cache
            if cache is not None:
                cache_age = now_monotonic - cache[0]
                allowed_age = (
                    REMOTE_TOTAL_MIN_REFRESH_SECONDS
                    if refresh
                    else REMOTE_TOTAL_CACHE_SECONDS
                )
                if cache_age < allowed_age:
                    _, checked_at, total, error = cache
                    return {
                        "user_total": total,
                        "error": error,
                        "checked_at": checked_at,
                        "cached": True,
                    }

            client = self._client_provider()
            if client is None:
                return {
                    "user_total": None,
                    "error": "New API 客户端尚未初始化。",
                    "checked_at": None,
                    "cached": False,
                }

            checked_at = int(time.time())
            try:
                total = await asyncio.wait_for(
                    client.get_user_total(),
                    timeout=REMOTE_TOTAL_TIMEOUT_SECONDS,
                )
            except Exception:
                error = "New API 远端统计暂不可用。"
                self._remote_total_cache = (
                    now_monotonic,
                    checked_at,
                    None,
                    error,
                )
                return {
                    "user_total": None,
                    "error": error,
                    "checked_at": checked_at,
                    "cached": False,
                }

            self._remote_total_cache = (
                now_monotonic,
                checked_at,
                int(total),
                "",
            )
            return {
                "user_total": int(total),
                "error": "",
                "checked_at": checked_at,
                "cached": False,
            }

    @staticmethod
    def _enrich_group_baseline_rows(
        rows: list[dict[str, Any]],
        *,
        group_metadata: dict[str, Any],
        config: GiftConfig | None,
    ) -> list[dict[str, Any]]:
        configured_groups = set(config.enabled_group_ids) if config else set()
        active_platform = str(group_metadata.get("platform_id") or "")
        active_bot_self_id = str(group_metadata.get("bot_self_id") or "")
        active_groups = {
            str(group_id)
            for group_id in group_metadata.get("group_ids") or []
        }
        expected_fingerprint = (
            group_baseline_fingerprint(
                active_platform,
                active_bot_self_id,
                configured_groups,
            )
            if active_platform and active_bot_self_id and configured_groups
            else ""
        )
        configuration_matches = bool(
            expected_fingerprint
            and str(group_metadata.get("fingerprint") or "")
            == expected_fingerprint
            and active_groups == configured_groups
        )
        return [
            {
                **row,
                "active_configuration": bool(
                    configuration_matches
                    and str(row.get("platform_id") or "") == active_platform
                    and str(row.get("group_id") or "") in active_groups
                ),
            }
            for row in rows
        ]

    def _configuration_payload(self, config: GiftConfig | None) -> dict[str, Any]:
        if config is None:
            return {
                "valid": False,
                "error": self._safe_text(self._config_error_provider()),
            }
        return {
            "valid": True,
            "base_url": config.base_url,
            "admin_user_id": config.admin_user_id,
            "gift_amount": format(config.gift_amount.normalize(), "f"),
            "gift_quota": config.gift_quota,
            "enabled_group_ids": sorted(config.enabled_group_ids),
            "claim_keyword": config.claim_keyword,
            "claim_window_days": config.claim_window_days,
            "welcome_template": config.welcome_template,
            "backup_time": f"{config.backup_hour:02d}:{config.backup_minute:02d}",
            "next_backup_at": _next_backup_timestamp(
                config.backup_hour,
                config.backup_minute,
            ),
            "tls_verify": config.tls_verify,
            "external_backup_dir": (
                str(config.external_backup_dir)
                if config.external_backup_dir
                else ""
            ),
        }

    def _database_file_payload(self, path: Path | None) -> dict[str, Any]:
        if path is None:
            return {
                "path": "",
                "exists": False,
                "size_bytes": 0,
                "wal_size_bytes": 0,
                "shm_size_bytes": 0,
            }
        return {
            "path": str(path),
            "exists": path.exists(),
            "size_bytes": _file_size(path),
            "wal_size_bytes": _file_size(Path(str(path) + "-wal")),
            "shm_size_bytes": _file_size(Path(str(path) + "-shm")),
        }

    def _backup_health_payload(
        self,
        config: GiftConfig | None,
    ) -> dict[str, Any]:
        data_dir = self._data_dir_provider()
        local_dir = data_dir / "backups" if data_dir else None
        external_dir = config.external_backup_dir if config else None
        return {
            "local": _directory_health(local_dir, configured=local_dir is not None),
            "external": _directory_health(
                external_dir,
                configured=external_dir is not None,
            ),
        }

    def _sanitize_rows(
        self,
        dataset: str,
        rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        sanitized: list[dict[str, Any]] = []
        for original in rows:
            row = {
                key: self._redact_payload(value, key=key)
                for key, value in original.items()
                if key != "code"
            }
            if dataset == "audit":
                details = row.get("details")
                if isinstance(details, str):
                    try:
                        details = json.loads(details)
                    except json.JSONDecodeError:
                        details = {"message": details}
                details = self._redact_payload(details, key="details")
                row["details"] = details
                row["details_text"] = json.dumps(
                    details,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            elif dataset == "backups":
                row = self._sanitize_backup_row(row) or {}
            elif dataset == "sites":
                row["amount_display"] = _quota_to_display(
                    int(row.get("amount_quota") or 0)
                )
            sanitized.append(row)
        return sanitized

    def _sanitize_backup_row(
        self,
        original: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not original:
            return None
        row = {
            key: self._redact_payload(value, key=key)
            for key, value in original.items()
        }
        local_path = Path(str(row["local_path"])) if row.get("local_path") else None
        external_path = (
            Path(str(row["external_path"])) if row.get("external_path") else None
        )
        checksum_path = (
            local_path.with_suffix(local_path.suffix + ".sha256")
            if local_path
            else None
        )
        row["success"] = bool(row.get("success"))
        row["local_exists"] = bool(local_path and local_path.is_file())
        row["external_exists"] = bool(
            external_path and external_path.is_file()
        )
        row["checksum_file_exists"] = bool(
            checksum_path and checksum_path.is_file()
        )
        external_checksum_path = (
            external_path.with_suffix(external_path.suffix + ".sha256")
            if external_path
            else None
        )
        row["external_checksum_file_exists"] = bool(
            external_checksum_path and external_checksum_path.is_file()
        )
        return row

    async def _backup_inventory(
        self,
        config: GiftConfig | None,
    ) -> list[dict[str, Any]]:
        data_dir = self._data_dir_provider()
        roots: list[tuple[str, Path]] = []
        if data_dir is not None:
            roots.append(("local", data_dir / "backups"))
        if config and config.external_backup_dir:
            roots.append(("external", config.external_backup_dir))
        try:
            inventory = await asyncio.wait_for(
                asyncio.to_thread(_scan_backup_inventory, roots),
                timeout=8,
            )
        except (TimeoutError, OSError):
            return [
                {
                    "scope": "inventory",
                    "state": "unavailable",
                    "message": "备份清单校验超时或目录不可用。",
                }
            ]
        return self._redact_payload(inventory)

    def _redact_payload(self, value: Any, *, key: str = "") -> Any:
        if key != "lock_token" and is_sensitive_key(key):
            return "[已隐藏]"
        if isinstance(value, dict):
            return {
                str(item_key): self._redact_payload(
                    item_value,
                    key=str(item_key),
                )
                for item_key, item_value in value.items()
            }
        if isinstance(value, list):
            return [self._redact_payload(item, key=key) for item in value]
        if isinstance(value, tuple):
            return [self._redact_payload(item, key=key) for item in value]
        if isinstance(value, str):
            return self._safe_text(value)
        return value

    def _safe_text(self, value: Any) -> str:
        config = self._config_provider()
        return redact_sensitive_text(
            value,
            secret_values=((config.admin_pat,) if config else ()),
        )


def page_error_payload(
    exc: Exception,
    *,
    secret_values: tuple[str, ...] = (),
) -> tuple[dict[str, Any], int]:
    if isinstance(exc, PageRequestError):
        status = 400
        message = redact_sensitive_text(
            exc,
            secret_values=secret_values,
        )
        code = "INVALID_REQUEST"
    else:
        status = 503
        message = "页面数据暂不可用，请查看 AstrBot 服务端日志。"
        code = "PAGE_UNAVAILABLE"
    return (
        {
            "ok": False,
            "error": {
                "code": code,
                "message": message[:300],
            },
            "message": message[:300],
        },
        status,
    )


def _quota_to_display(value: int) -> str:
    return format((Decimal(int(value)) / Decimal(QUOTA_PER_UNIT)).normalize(), "f")


def _bounded_int(
    value: Any,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        result = default
    return max(minimum, min(result, maximum))


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _directory_health(path: Path | None, *, configured: bool) -> dict[str, Any]:
    if not configured or path is None:
        return {
            "configured": False,
            "path": "",
            "state": "not_configured",
            "exists": False,
            "writable": False,
        }
    exists = path.exists()
    is_dir = path.is_dir() if exists else False
    writable = bool(is_dir and os.access(path, os.W_OK))
    state = (
        "healthy"
        if writable
        else "not_created"
        if not exists
        else "not_directory"
        if not is_dir
        else "not_writable"
    )
    return {
        "configured": True,
        "path": str(path),
        "state": state,
        "exists": exists,
        "writable": writable,
    }


def _next_backup_timestamp(hour: int, minute: int) -> int:
    now = datetime.now().astimezone()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return int(target.timestamp())


def _scan_backup_inventory(
    roots: list[tuple[str, Path]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for scope, root in roots:
        if not root.is_dir():
            continue
        for path in sorted(
            root.rglob("*.db"),
            key=lambda item: str(item).lower(),
        ):
            result.append(_inspect_backup_file(scope, root, path))
    return result


def _inspect_backup_file(
    scope: str,
    root: Path,
    path: Path,
) -> dict[str, Any]:
    checksum_path = path.with_suffix(path.suffix + ".sha256")
    recorded_checksum = ""
    checksum_file_valid = False
    try:
        parts = checksum_path.read_text(encoding="ascii").strip().split()
        if (
            parts
            and len(parts[0]) == 64
            and all(character in "0123456789abcdefABCDEF" for character in parts[0])
        ):
            recorded_checksum = parts[0].lower()
            checksum_file_valid = True
    except (OSError, UnicodeError):
        pass
    actual_checksum = ""
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        actual_checksum = digest.hexdigest()
    except OSError:
        pass
    integrity = "unavailable"
    foreign_key_violations: int | None = None
    try:
        connection = sqlite3.connect(
            f"file:{path.resolve().as_posix()}?mode=ro",
            uri=True,
            timeout=3,
        )
        try:
            integrity_row = connection.execute(
                "PRAGMA integrity_check"
            ).fetchone()
            integrity = str(integrity_row[0]) if integrity_row else "unavailable"
            foreign_key_violations = len(
                connection.execute("PRAGMA foreign_key_check").fetchall()
            )
        finally:
            connection.close()
    except sqlite3.Error:
        integrity = "error"
    checksum_matches = bool(
        checksum_file_valid
        and actual_checksum
        and actual_checksum == recorded_checksum
    )
    healthy = (
        checksum_matches
        and integrity.lower() == "ok"
        and foreign_key_violations == 0
    )
    return {
        "scope": scope,
        "category": (
            str(path.parent.relative_to(root)).replace("\\", "/")
            if path.parent != root
            else "root"
        ),
        "name": path.name,
        "path": str(path),
        "size_bytes": _file_size(path),
        "modified_at": int(path.stat().st_mtime),
        "checksum_file_exists": checksum_path.is_file(),
        "checksum_file_valid": checksum_file_valid,
        "recorded_checksum": recorded_checksum,
        "actual_checksum": actual_checksum,
        "checksum_matches": checksum_matches,
        "integrity_check": integrity,
        "foreign_key_violations": foreign_key_violations,
        "healthy": healthy,
    }


def _csv_value(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    elif value is None:
        text = ""
    else:
        text = str(value)
    stripped = text.lstrip(" \t\r\n")
    if (
        text.startswith(("\t", "\r", "\n"))
        or (stripped and stripped[0] in {"=", "+", "-", "@"})
    ):
        return "'" + text
    return text
