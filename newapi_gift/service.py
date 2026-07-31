from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import NewApiClient, NewApiUser
from .config import GiftConfig
from .database import GiftDatabase, Redemption, SiteState
from .errors import (
    ClaimConflictError,
    NewApiAmbiguousError,
    NewApiError,
    NewApiRejectedError,
)
from .onebot import group_baseline_fingerprint
from .security import redact_sensitive_text

COMMON_USER_ROLE = 1
ENABLED_USER_STATUS = 1
CHALLENGE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True, slots=True)
class ClaimOutcome:
    code: str
    message: str
    redemption_id: int | None = None


class GiftService:
    def __init__(
        self,
        *,
        config: GiftConfig,
        database: GiftDatabase,
        client: NewApiClient,
    ) -> None:
        self.config = config
        self.database = database
        self.client = client
        self.ready = False
        self.connection_ok = False
        self.lock_reason = ""
        self.active_site: SiteState | None = None
        self._site_lock = asyncio.Lock()

    async def initialize(self) -> None:
        async with self._site_lock:
            await self.database.recover_submitting_as_uncertain()
            active = await self.database.get_active_site()
            if active is not None and active.site_key != self.config.site_key:
                self.active_site = active
                self.ready = False
                self.connection_ok = False
                self.lock_reason = (
                    "配置站点与已初始化站点不一致，请执行管理员切换命令。"
                )
                return

            try:
                await self.client.healthcheck()
                if active is None:
                    user_ids = await self.client.list_all_user_ids()
                    active = await self.database.initialize_site(
                        site_key=self.config.site_key,
                        base_url=self.config.base_url,
                        user_ids=user_ids,
                        replace=True,
                    )
            except NewApiError as exc:
                self.active_site = active
                self.ready = False
                self.connection_ok = False
                self.lock_reason = self.safe_error(exc)
                return

            self.active_site = active
            self.ready = True
            self.connection_ok = True
            self.lock_reason = ""

    async def rebuild_and_activate_site(self) -> SiteState:
        self.ready = False
        self.connection_ok = False
        self.lock_reason = "站点基线正在重建，领取已暂停。"
        async with self._site_lock:
            user_ids = await self.client.list_all_user_ids()
            site = await self.database.initialize_site(
                site_key=self.config.site_key,
                base_url=self.config.base_url,
                user_ids=user_ids,
                replace=True,
            )
            self.active_site = site
            self.ready = True
            self.connection_ok = True
            self.lock_reason = ""
            return site

    async def activate_group_baseline_configuration(
        self,
        *,
        fingerprint: str,
        platform_id: str,
        bot_self_id: str,
        enabled_group_ids: frozenset[str],
        snapshots: Mapping[str, tuple[str, ...]],
    ):
        async with self._site_lock:
            return await self.database.initialize_group_baseline_configuration(
                fingerprint=fingerprint,
                platform_id=platform_id,
                bot_self_id=bot_self_id,
                enabled_group_ids=enabled_group_ids,
                snapshots=snapshots,
            )

    def safe_error(self, value: Any) -> str:
        return redact_sensitive_text(
            value,
            secret_values=(self.config.admin_pat,),
        )

    async def record_join(
        self,
        *,
        platform_id: str,
        bot_self_id: str,
        group_id: str,
        qq_id: str,
        joined_at: int | None = None,
    ) -> bool:
        timestamp = int(joined_at or time.time())
        required_group_baseline = group_baseline_fingerprint(
            platform_id,
            bot_self_id,
            self.config.enabled_group_ids,
        )
        if not await self.database.is_group_baseline_configuration_active(
            required_group_baseline
        ):
            return False
        eligible_until = timestamp + self.config.claim_window_days * 86_400
        return await self.database.record_join(
            platform_id=platform_id,
            group_id=group_id,
            qq_id=qq_id,
            joined_at=timestamp,
            eligible_until=eligible_until,
        )

    async def handle_claim(
        self,
        *,
        platform_id: str,
        bot_self_id: str,
        group_id: str,
        qq_id: str,
        newapi_user_id: int,
        now: int | None = None,
    ) -> ClaimOutcome:
        async with self._site_lock:
            return await self._handle_claim_locked(
                platform_id=platform_id,
                bot_self_id=bot_self_id,
                group_id=group_id,
                qq_id=qq_id,
                newapi_user_id=newapi_user_id,
                now=now,
            )

    async def _handle_claim_locked(
        self,
        *,
        platform_id: str,
        bot_self_id: str,
        group_id: str,
        qq_id: str,
        newapi_user_id: int,
        now: int | None = None,
    ) -> ClaimOutcome:
        timestamp = int(now or time.time())
        if not self.ready or self.active_site is None:
            reason = self.lock_reason or "插件尚未完成基线初始化。"
            return ClaimOutcome("not_ready", f"新人礼当前不可领取：{reason}")
        if group_id not in self.config.enabled_group_ids:
            return ClaimOutcome("wrong_group", "该群未启用新人礼。")
        required_group_baseline = group_baseline_fingerprint(
            platform_id,
            bot_self_id,
            self.config.enabled_group_ids,
        )
        if not await self.database.is_group_baseline_configuration_active(
            required_group_baseline
        ):
            return ClaimOutcome(
                "group_baseline_not_ready",
                "全部白名单群的安装前成员基线尚未整批完成，为防止跨群绕过，当前全局暂停领取。",
            )
        group_baseline = await self.database.get_group_baseline(
            platform_id=platform_id,
            group_id=group_id,
        )
        if group_baseline is None:
            return ClaimOutcome(
                "group_baseline_not_ready",
                "该群的安装前成员基线尚未完整建立，为防止误领，当前暂停领取。",
            )
        if await self.database.is_group_baseline_member(qq_id):
            return ClaimOutcome(
                "existing_group_member",
                "你属于插件启用时已在群内的历史成员，不能领取新人礼。",
            )

        join = await self.database.get_valid_join(
            platform_id=platform_id,
            group_id=group_id,
            qq_id=qq_id,
            now=timestamp,
        )
        if join is None:
            return ClaimOutcome(
                "not_eligible",
                f"未找到有效入群记录，或已超过 {self.config.claim_window_days} 天领取期。",
            )
        if await self.database.is_baseline_user(
            self.active_site.site_key,
            newapi_user_id,
        ):
            return ClaimOutcome("baseline", "该 New API ID 属于安装前已有用户，不能领取新人礼。")

        conflict = await self.database.get_redemption_conflict(
            site_key=self.active_site.site_key,
            newapi_user_id=newapi_user_id,
            qq_id=qq_id,
        )
        if conflict is not None:
            return _conflict_outcome(conflict, newapi_user_id, qq_id)

        try:
            user = await self.client.get_user(newapi_user_id)
        except NewApiError:
            return ClaimOutcome(
                "lookup_failed",
                "暂时无法核验 New API 用户，请稍后重试或联系管理员。",
            )
        validation = _validate_user(user)
        if validation:
            return ClaimOutcome("invalid_user", validation)
        if user.created_at <= self.active_site.initialized_at:
            return ClaimOutcome(
                "baseline",
                "该 New API 账号创建时间不晚于插件基线完成时间，按历史账号永久拒绝领取。",
            )

        generated_code = _new_challenge_code()
        try:
            challenge, created = await self.database.get_or_create_challenge(
                site_key=self.active_site.site_key,
                newapi_user_id=newapi_user_id,
                platform_id=platform_id,
                group_id=group_id,
                qq_id=qq_id,
                code=generated_code,
                created_at=timestamp,
                expires_at=timestamp
                + self.config.verification_ttl_minutes * 60,
            )
        except ClaimConflictError as exc:
            return ClaimOutcome("challenge_conflict", str(exc))

        if created:
            return ClaimOutcome(
                "challenge_created",
                _challenge_message(
                    challenge.code,
                    self.config.verification_ttl_minutes,
                    newapi_user_id,
                    self.config.claim_keyword,
                ),
            )
        if challenge.code not in user.display_name:
            remaining = max((challenge.expires_at - timestamp + 59) // 60, 1)
            return ClaimOutcome(
                "challenge_pending",
                _challenge_message(
                    challenge.code,
                    remaining,
                    newapi_user_id,
                    self.config.claim_keyword,
                ),
            )

        try:
            redemption = await self.database.reserve_redemption(
                site_key=self.active_site.site_key,
                newapi_user_id=newapi_user_id,
                platform_id=platform_id,
                group_id=group_id,
                qq_id=qq_id,
                amount_display=_format_amount(self.config.gift_amount),
                amount_quota=self.config.gift_quota,
                submitted_at=timestamp,
                group_baseline_fingerprint=required_group_baseline,
            )
        except ClaimConflictError as exc:
            return ClaimOutcome("reservation_conflict", str(exc))

        try:
            await self.client.add_quota(
                newapi_user_id,
                self.config.gift_quota,
            )
        except (NewApiRejectedError, NewApiAmbiguousError) as exc:
            await self.database.mark_uncertain(
                redemption.redemption_id,
                message=self.safe_error(exc),
            )
            return ClaimOutcome(
                "uncertain",
                "额度请求结果未知，系统已锁定该 ID 并停止自动重试，"
                f"请联系管理员核对记录 #{redemption.redemption_id}。",
                redemption.redemption_id,
            )
        try:
            await self.database.mark_granted(redemption.redemption_id)
        except Exception:
            try:
                await self.database.mark_uncertain(
                    redemption.redemption_id,
                    message=(
                        "New API 已返回成功，但本地成功状态写入失败；"
                        "记录保持永久锁定并等待人工核对。"
                    ),
                )
            except Exception:
                pass
            return ClaimOutcome(
                "uncertain",
                "额度请求已返回成功，但本地记录确认失败；"
                f"记录 #{redemption.redemption_id} 已永久锁定，请联系管理员核对。",
                redemption.redemption_id,
            )
        return ClaimOutcome(
            "granted",
            f"领取成功：New API ID {newapi_user_id} 已增加 "
            f"{_format_amount(self.config.gift_amount)} 美元等值额度。",
            redemption.redemption_id,
        )

    async def reconcile_uncertain(self) -> list[int]:
        if not self.ready or self.active_site is None:
            return []
        quota_display_type = str(
            getattr(self.client, "quota_display_type", "")
        ).upper()
        if quota_display_type not in {"USD", "TOKENS"}:
            return []
        resolved: list[int] = []
        for redemption in await self.database.list_uncertain(
            site_key=self.active_site.site_key
        ):
            try:
                logs = await self.client.get_manage_logs(
                    start_timestamp=max(redemption.submitted_at - 10, 0),
                    end_timestamp=int(time.time()) + 10,
                )
            except NewApiError:
                continue
            matches = [
                log
                for log in logs
                if _is_matching_quota_log(
                    log,
                    redemption,
                    admin_user_id=getattr(
                        self.client,
                        "admin_user_id",
                        None,
                    ),
                    quota_display_type=quota_display_type,
                )
            ]
            if len(matches) == 1:
                log_id = _safe_int(matches[0].get("id"))
                request_id = str(matches[0].get("request_id") or "").strip() or None
                await self.database.mark_granted(
                    redemption.redemption_id,
                    audit_match_id=log_id,
                    audit_match_request_id=request_id,
                    source="newapi_audit_log",
                )
                resolved.append(redemption.redemption_id)
        return resolved

    async def manual_resolve(self, redemption_id: int, result: str) -> str:
        redemption = await self.database.get_redemption(redemption_id)
        if redemption is None or redemption.status != "uncertain":
            raise ValueError("记录不存在或不处于待核对状态。")
        if result == "已到账":
            await self.database.mark_granted(
                redemption_id,
                source="manual_confirmed",
            )
            return f"记录 #{redemption_id} 已确认到账并永久锁定。"
        if result == "未到账":
            await self.database.release_not_received(redemption_id)
            return (
                f"记录 #{redemption_id} 已标记为管理员判断未到账。"
                "为绝对防止重复发放，QQ 与 New API ID 仍永久锁定。"
            )
        raise ValueError("核对结果只能是“已到账”或“未到账”。")


def _validate_user(user: NewApiUser) -> str:
    if user.role != COMMON_USER_ROLE:
        return "仅状态正常的普通 New API 用户可以领取。"
    if user.status != ENABLED_USER_STATUS:
        return "该 New API 用户未启用，不能领取。"
    return ""


def _new_challenge_code() -> str:
    return "NAG-" + "".join(secrets.choice(CHALLENGE_ALPHABET) for _ in range(6))


def _challenge_message(
    code: str,
    minutes: int,
    user_id: int,
    keyword: str,
) -> str:
    return (
        f"请登录 New API，将显示名临时追加验证码 {code}，"
        f"然后在 {minutes} 分钟内再次发送同一命令："
        f"@机器人 {keyword} {user_id}。验证成功后可恢复原显示名。"
    )


def _conflict_outcome(
    redemption: Redemption,
    requested_user_id: int,
    qq_id: str,
) -> ClaimOutcome:
    if redemption.status == "granted":
        if redemption.newapi_user_id == requested_user_id:
            message = "该 New API ID 已领取过新人礼。"
        elif redemption.qq_id == qq_id:
            message = "该 QQ 已领取过新人礼。"
        else:
            message = "该 QQ 或 New API ID 已领取过新人礼。"
        return ClaimOutcome("already_granted", message, redemption.redemption_id)
    if redemption.status == "uncertain":
        return ClaimOutcome(
            "uncertain_existing",
            f"已有待核对记录 #{redemption.redemption_id}，系统不会重复发放。",
            redemption.redemption_id,
        )
    return ClaimOutcome(
        "submitting",
        f"领取记录 #{redemption.redemption_id} 正在发放处理中，请勿重复提交。",
        redemption.redemption_id,
    )


def _format_amount(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _is_matching_quota_log(
    log: dict[str, Any],
    redemption: Redemption,
    *,
    admin_user_id: int | None,
    quota_display_type: str,
) -> bool:
    if admin_user_id is None or _safe_int(log.get("user_id")) != admin_user_id:
        return False
    created_at = _safe_int(log.get("created_at"))
    if (
        created_at is None
        or created_at < redemption.submitted_at - 10
        or created_at > redemption.submitted_at + 120
    ):
        return False
    raw_other = log.get("other")
    if isinstance(raw_other, str):
        try:
            other = json.loads(raw_other)
        except json.JSONDecodeError:
            return False
    elif isinstance(raw_other, dict):
        other = raw_other
    else:
        return False
    op = other.get("op")
    if not isinstance(op, dict) or op.get("action") != "user.quota_add":
        return False
    params = op.get("params")
    if not isinstance(params, dict):
        return False
    if _safe_int(params.get("target_user_id")) != redemption.newapi_user_id:
        return False
    admin_info = other.get("admin_info")
    if (
        not isinstance(admin_info, dict)
        or _safe_int(admin_info.get("admin_id")) != admin_user_id
        or str(admin_info.get("auth_method") or "") != "access_token"
    ):
        return False
    quota_text = str(params.get("quota") or log.get("content") or "")
    return _quota_text_matches(
        quota_text,
        redemption,
        quota_display_type=quota_display_type,
    )


def _quota_text_matches(
    text: str,
    redemption: Redemption,
    *,
    quota_display_type: str,
) -> bool:
    numeric_values = re.findall(
        r"-?\d+(?:\.\d+)?",
        text.replace(",", ""),
    )
    if len(numeric_values) != 1:
        return False
    try:
        numeric = Decimal(numeric_values[0])
    except InvalidOperation:
        return False
    if quota_display_type == "USD":
        return (
            ("$" in text or "＄" in text)
            and numeric == Decimal(redemption.amount_display)
        )
    if quota_display_type == "TOKENS":
        return numeric == Decimal(redemption.amount_quota)
    return False


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
