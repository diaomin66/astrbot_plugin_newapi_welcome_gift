from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import At, Plain
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.api.web import json_response, request

if __package__:
    from .newapi_gift.backup import BackupManager
    from .newapi_gift.client import NewApiClient
    from .newapi_gift.config import GiftConfig
    from .newapi_gift.database import GiftDatabase
    from .newapi_gift.errors import (
        BackupError,
        ConfigError,
        GroupBaselineError,
        NewApiError,
    )
    from .newapi_gift.messages import parse_claim_message, render_welcome_parts
    from .newapi_gift.onebot import (
        fetch_group_member_snapshot,
        group_baseline_fingerprint,
        resolve_onebot_self_id,
    )
    from .newapi_gift.page_api import GiftPageApi, page_error_payload
    from .newapi_gift.security import (
        is_dashboard_session,
        validate_notice_timestamp,
    )
    from .newapi_gift.service import GiftService
else:
    from newapi_gift.backup import BackupManager
    from newapi_gift.client import NewApiClient
    from newapi_gift.config import GiftConfig
    from newapi_gift.database import GiftDatabase
    from newapi_gift.errors import (
        BackupError,
        ConfigError,
        GroupBaselineError,
        NewApiError,
    )
    from newapi_gift.messages import parse_claim_message, render_welcome_parts
    from newapi_gift.onebot import (
        fetch_group_member_snapshot,
        group_baseline_fingerprint,
        resolve_onebot_self_id,
    )
    from newapi_gift.page_api import GiftPageApi, page_error_payload
    from newapi_gift.security import is_dashboard_session, validate_notice_timestamp
    from newapi_gift.service import GiftService

PLUGIN_NAME = "astrbot_plugin_newapi_welcome_gift"
PLUGIN_VERSION = "1.2.0"
SITE_SWITCH_CONFIRMATION = "确认切换"
GROUP_BASELINE_RETRY_SECONDS = 60
NOTICE_MAX_CLOCK_SKEW_SECONDS = 300


@register(
    PLUGIN_NAME,
    "Codex",
    "QQ OneBot v11 New API 新人礼、历史用户基线与安全一次性额度发放。",
    PLUGIN_VERSION,
)
class NewApiWelcomeGiftPlugin(Star):
    def __init__(
        self,
        context: Context,
        config: AstrBotConfig | None = None,
    ) -> None:
        super().__init__(context)
        self.raw_config: Mapping[str, Any] = config or {}
        self.config: GiftConfig | None = None
        self.config_error = ""
        try:
            self.config = GiftConfig.from_mapping(self.raw_config)
        except ConfigError as exc:
            self.config_error = str(exc)

        self.data_dir: Path | None = None
        self.database: GiftDatabase | None = None
        self.client: NewApiClient | None = None
        self.service: GiftService | None = None
        self.backup_manager: BackupManager | None = None
        self._stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task[Any]] = []
        self._group_baseline_lock = asyncio.Lock()
        self._group_baseline_last_attempt = 0.0
        self._group_baseline_error = ""
        self.page_api = GiftPageApi(
            database_provider=lambda: self.database,
            client_provider=lambda: self.client,
            service_provider=lambda: self.service,
            config_provider=lambda: self.config,
            data_dir_provider=lambda: self.data_dir,
            config_error_provider=lambda: self.config_error,
            group_security_error_provider=lambda: self._group_baseline_error,
            plugin_version=PLUGIN_VERSION,
        )
        self._register_page_web_apis()

    async def initialize(self) -> None:
        try:
            self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
            self.database = GiftDatabase(
                self.data_dir / "newapi_gift.db",
                external_ledger_dir=(
                    self.config.external_backup_dir
                    if self.config is not None
                    else None
                ),
            )
            await self.database.open()
        except Exception as exc:
            self.config_error = f"插件数据目录或数据库初始化失败：{exc}"
            logger.exception("New API 新人礼数据库初始化失败。")
            return

        if self.config is None:
            logger.error("New API 新人礼配置无效：%s", self.config_error)
            return

        self.client = NewApiClient(
            self.config.base_url,
            self.config.admin_pat,
            admin_user_id=self.config.admin_user_id,
            verify_tls=self.config.tls_verify,
        )
        self.service = GiftService(
            config=self.config,
            database=self.database,
            client=self.client,
        )
        self.backup_manager = BackupManager(
            self.database,
            local_dir=self.data_dir / "backups",
            external_dir=self.config.external_backup_dir,
            backup_hour=self.config.backup_hour,
            backup_minute=self.config.backup_minute,
        )
        await self.service.initialize()
        if self.service.ready:
            logger.info(
                "New API 新人礼已连接，历史基线共 %d 个 ID。",
                self.service.active_site.baseline_count
                if self.service.active_site
                else 0,
            )
        else:
            logger.warning("New API 新人礼未就绪：%s", self.service.lock_reason)

        self._tasks = [
            asyncio.create_task(
                self.backup_manager.run_daily(self._stop_event),
                name="newapi-gift-backup",
            ),
            asyncio.create_task(
                self._maintenance_loop(),
                name="newapi-gift-maintenance",
            ),
            asyncio.create_task(
                self._group_baseline_loop(),
                name="newapi-gift-group-baseline",
            ),
        ]

    async def terminate(self) -> None:
        self._stop_event.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        if self.client is not None:
            await self.client.close()
        if self.database is not None:
            await self.database.close()
        logger.info("New API 新人礼插件已安全停止。")

    @filter.on_platform_loaded()
    async def on_platform_loaded(self) -> None:
        if self.database is None or self.config is None:
            return
        task = asyncio.create_task(
            self._refresh_group_member_baselines(force=True),
            name="newapi-gift-platform-baseline-refresh",
        )
        self._tasks.append(task)

    def _register_page_web_apis(self) -> None:
        context = getattr(self, "_context", None) or getattr(self, "context", None)
        register_web_api = getattr(context, "register_web_api", None)
        if not callable(register_web_api):
            return
        routes = (
            (
                "page/overview",
                self.page_overview,
                ["GET"],
                "New API 新人礼完整统计总览",
            ),
            (
                "page/table",
                self.page_table,
                ["GET"],
                "New API 新人礼只读明细查询",
            ),
            (
                "page/export",
                self.page_export,
                ["GET"],
                "New API 新人礼筛选结果 CSV 导出",
            ),
            (
                "page/admin-unlock",
                self.page_admin_unlock,
                ["POST"],
                "New API 新人礼管理员解除基线锁并授权",
            ),
        )
        for endpoint, handler, methods, description in routes:
            path = f"/{PLUGIN_NAME}/{endpoint}"
            try:
                register_web_api(path, handler, methods, description)
            except TypeError:
                register_web_api(path, handler, methods)

    async def _page_json(self, callback):
        username = str(request.username or "")
        headers = {
            "Cache-Control": "no-store, max-age=0",
            "Pragma": "no-cache",
        }
        if not is_dashboard_session(username):
            return json_response(
                {
                    "ok": False,
                    "error": {
                        "code": "DASHBOARD_SESSION_REQUIRED",
                        "message": "该数据总账仅允许 AstrBot Dashboard 登录会话访问。",
                    },
                    "message": "该数据总账仅允许 AstrBot Dashboard 登录会话访问。",
                },
                status_code=403,
                headers=headers,
            )
        try:
            data = await callback()
            return json_response(
                {"ok": True, "data": data},
                headers=headers,
            )
        except Exception as exc:
            secret_values = (
                (self.config.admin_pat,)
                if self.config and self.config.admin_pat
                else ()
            )
            payload, status = page_error_payload(
                exc,
                secret_values=secret_values,
            )
            logger.warning(
                "New API 新人礼 Page 读取失败：%s",
                self.page_api.safe_text(exc),
            )
            return json_response(
                payload,
                status_code=status,
                headers=headers,
            )

    async def page_overview(self):
        params = dict(request.query.items())
        refresh_remote = str(params.get("refresh_remote") or "").lower() in {
            "1",
            "true",
            "yes",
        }
        return await self._page_json(
            lambda: self.page_api.overview(refresh_remote=refresh_remote)
        )

    async def page_table(self):
        params = dict(request.query.items())
        return await self._page_json(lambda: self.page_api.table(params))

    async def page_export(self):
        params = dict(request.query.items())
        return await self._page_json(lambda: self.page_api.export(params))

    async def page_admin_unlock(self):
        username = str(request.username or "").strip()

        async def callback():
            try:
                payload = await request.json(default={})
            except TypeError:
                try:
                    payload = await request.json()
                except Exception:
                    payload = {}
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            return await self.page_api.admin_unlock(payload, operator=username)

        return await self._page_json(callback)

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE)
    async def handle_group_event(self, event: AstrMessageEvent):
        if event.get_platform_name() != "aiocqhttp":
            return
        raw = getattr(event.message_obj, "raw_message", None)
        event_group_id = str(
            _raw_get(raw, "group_id")
            or event.get_group_id()
            or ""
        )
        if (
            self.config is not None
            and event_group_id in self.config.enabled_group_ids
        ):
            await self._refresh_group_member_baselines(
                platform_id=event.get_platform_id(),
                bot=getattr(event, "bot", None),
                self_id=event.get_self_id(),
            )
        if _raw_get(raw, "post_type") == "notice":
            await self._handle_notice(event, raw)
            return
        if self.config is None or self.service is None:
            return

        parsed = parse_claim_message(
            event.get_messages(),
            self_id=event.get_self_id(),
            keyword=self.config.claim_keyword,
        )
        if not parsed.addressed:
            return
        if parsed.user_id is None and not parsed.error:
            return

        event.stop_event()
        if parsed.error:
            yield event.plain_result(parsed.error)
            return
        outcome = await self.service.handle_claim(
            platform_id=event.get_platform_id(),
            bot_self_id=str(event.get_self_id()),
            group_id=str(event.get_group_id()),
            qq_id=str(event.get_sender_id()),
            newapi_user_id=int(parsed.user_id),
        )
        yield event.plain_result(outcome.message)

    @filter.command_group("新人礼管理")
    def gift_admin(self):
        """New API 新人礼管理员命令。"""
        pass

    @gift_admin.command("状态")
    async def admin_status(self, event: AstrMessageEvent):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        if self.database is None:
            yield event.plain_result(
                f"插件不可用：{self.config_error or '数据库尚未初始化。'}"
            )
            return
        stats = await self.database.stats()
        active = await self.database.get_active_site()
        latest_backup = await self.database.latest_backup()
        service_state = (
            "已就绪"
            if self.service and self.service.ready
            else f"已锁定：{self.service.safe_error(self.service.lock_reason)}"
            if self.service
            else f"配置错误：{self.config_error}"
        )
        external_health = _external_backup_health(
            self.config.external_backup_dir if self.config else None
        )
        backup_text = (
            f"{latest_backup['created_at']} / "
            f"{'成功' if latest_backup['success'] else '失败'}"
            if latest_backup
            else "无"
        )
        group_security = await self._group_security_status()
        lines = [
            f"运行状态：{service_state}",
            f"当前站点：{active.base_url if active else '未初始化'}",
            f"基线 ID：{active.baseline_count if active else 0}",
            f"成功领取：{stats['granted']}",
            f"发放中：{stats['submitting']}",
            f"待核对：{stats['uncertain']}",
            f"入群记录：{stats['joins']}",
            (
                "群成员基线："
                f"{'已完成' if group_security['ready'] else '已锁定'} / "
                f"{group_security['initialized_groups']}/"
                f"{group_security['configured_groups']} 群 / "
                f"{group_security['baseline_members']} 名永久禁领成员"
            ),
            (
                f"群基线错误：{group_security['error']}"
                if group_security["error"]
                else "群基线错误：无"
            ),
            f"最近备份：{backup_text}",
            f"外部备份：{external_health}",
        ]
        yield event.plain_result("\n".join(lines))

    @gift_admin.command("立即备份")
    async def admin_backup(self, event: AstrMessageEvent):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        if self.backup_manager is None:
            yield event.plain_result("备份不可用：插件尚未完成初始化。")
            return
        try:
            result = await self.backup_manager.create_backup(kind="manual")
        except BackupError as exc:
            message = self.service.safe_error(exc) if self.service else "备份失败。"
            yield event.plain_result(f"备份失败：{message}")
            return
        message = f"本地备份成功：{result.local_path}"
        if result.external_path:
            message += f"\n外部备份成功：{result.external_path}"
        elif result.external_error:
            message += f"\n警告：外部备份失败：{result.external_error}"
        yield event.plain_result(message)

    @gift_admin.command("待核对")
    async def admin_uncertain(self, event: AstrMessageEvent):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        if self.database is None:
            yield event.plain_result("数据库尚未初始化。")
            return
        site_key = self.config.site_key if self.config else None
        records = await self.database.list_uncertain(site_key=site_key)
        if not records:
            yield event.plain_result("当前没有待核对记录。")
            return
        lines = [
            (
                f"#{record.redemption_id} QQ={record.qq_id} "
                f"NewAPI={record.newapi_user_id} "
                f"额度={record.amount_display} 提交={record.submitted_at}"
            )
            for record in records[:20]
        ]
        yield event.plain_result("待核对记录：\n" + "\n".join(lines))

    @gift_admin.command("核对")
    async def admin_resolve(
        self,
        event: AstrMessageEvent,
        record_id: int,
        result: str,
    ):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        if self.service is None:
            yield event.plain_result("服务尚未初始化。")
            return
        try:
            message = await self.service.manual_resolve(int(record_id), result.strip())
        except ValueError as exc:
            yield event.plain_result(f"核对失败：{exc}")
            return
        yield event.plain_result(message)

    @gift_admin.command("切换站点并重建基线")
    async def admin_switch_site(
        self,
        event: AstrMessageEvent,
        confirmation: str = "",
    ):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        if confirmation.strip() != SITE_SWITCH_CONFIRMATION:
            yield event.plain_result(
                "危险操作未执行。请使用："
                f"/新人礼管理 切换站点并重建基线 {SITE_SWITCH_CONFIRMATION}"
            )
            return
        if self.service is None or self.backup_manager is None:
            yield event.plain_result("服务尚未初始化，无法切换站点。")
            return
        try:
            await self.backup_manager.create_backup(kind="pre-site-switch")
            site = await self.service.rebuild_and_activate_site()
        except (BackupError, NewApiError, RuntimeError, ValueError) as exc:
            safe_error = self.service.safe_error(exc)
            yield event.plain_result(f"切换失败，未启用新基线：{safe_error}")
            return
        yield event.plain_result(
            f"站点已切换并重建基线：{site.base_url}\n"
            f"历史 ID 数量：{site.baseline_count}"
        )

    async def _handle_notice(self, event: AstrMessageEvent, raw: Any) -> None:
        if self.config is None or self.service is None or self.database is None:
            return
        if _raw_get(raw, "notice_type") != "group_increase":
            return
        group_id = str(_raw_get(raw, "group_id") or "")
        qq_id = str(_raw_get(raw, "user_id") or "")
        if (
            not group_id
            or not qq_id
            or group_id not in self.config.enabled_group_ids
            or qq_id == str(event.get_self_id())
        ):
            return
        joined_at = int(time.time())
        raw_event_time, notice_time_error = validate_notice_timestamp(
            _raw_get(raw, "time"),
            received_at=joined_at,
            max_skew_seconds=NOTICE_MAX_CLOCK_SKEW_SECONDS,
        )
        if notice_time_error:
            await self.database.record_audit_event(
                kind="group_join_notice_ignored",
                qq_id=qq_id,
                details={
                    "platform_id": event.get_platform_id(),
                    "group_id": group_id,
                    "reason": (
                        notice_time_error
                    ),
                    "received_at": joined_at,
                    "event_time": raw_event_time,
                    "max_skew_seconds": NOTICE_MAX_CLOCK_SKEW_SECONDS,
                },
                created_at=joined_at,
            )
            return
        should_welcome = await self.service.record_join(
            platform_id=event.get_platform_id(),
            bot_self_id=str(event.get_self_id()),
            group_id=group_id,
            qq_id=qq_id,
            joined_at=joined_at,
        )
        if not should_welcome:
            return

        chain = _welcome_chain(
            self.config,
            qq_id=qq_id,
            nickname=qq_id,
        )
        try:
            await event.send(chain)
        except Exception:
            logger.exception("发送 New API 新人礼欢迎消息失败。")
            return
        await self.database.mark_welcome_sent(
            platform_id=event.get_platform_id(),
            group_id=group_id,
            qq_id=qq_id,
        )
        event.stop_event()

    async def _maintenance_loop(self) -> None:
        assert self.service is not None
        while not self._stop_event.is_set():
            try:
                if not self.service.ready and "站点不一致" not in self.service.lock_reason:
                    await self.service.initialize()
                if self.service.ready:
                    resolved = await self.service.reconcile_uncertain()
                    if resolved:
                        logger.info("自动核对完成记录：%s", resolved)
            except Exception:
                logger.exception("New API 新人礼维护任务失败。")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=300)
            except TimeoutError:
                continue

    async def _group_baseline_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self._refresh_group_member_baselines()
            except Exception:
                logger.exception("群成员历史基线维护任务失败。")
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=GROUP_BASELINE_RETRY_SECONDS,
                )
            except TimeoutError:
                continue

    async def _refresh_group_member_baselines(
        self,
        *,
        platform_id: str | None = None,
        bot: Any = None,
        self_id: str | int | None = None,
        force: bool = False,
    ) -> bool:
        if self.database is None or self.config is None or self.service is None:
            return False
        async with self._group_baseline_lock:
            platforms = self._onebot_platforms()
            if len(platforms) != 1:
                self._group_baseline_error = (
                    "必须且只能启用一个 aiocqhttp 平台实例，"
                    f"当前发现 {len(platforms)} 个。"
                )
                return False

            detected_platform_id, detected_bot = platforms[0]
            if platform_id and str(platform_id) != detected_platform_id:
                self._group_baseline_error = "事件平台与唯一 aiocqhttp 实例不一致。"
                return False
            platform_id = detected_platform_id
            bot = bot or detected_bot
            if bot is None:
                self._group_baseline_error = "OneBot 客户端尚未就绪。"
                return False

            try:
                bot_self_id = await resolve_onebot_self_id(
                    bot,
                    expected_self_id=self_id,
                )
            except GroupBaselineError as exc:
                self._group_baseline_error = self.service.safe_error(exc)
                return False
            fingerprint = group_baseline_fingerprint(
                platform_id,
                bot_self_id,
                self.config.enabled_group_ids,
            )
            if await self.database.is_group_baseline_configuration_active(
                fingerprint
            ):
                self._group_baseline_error = ""
                return True

            now_monotonic = time.monotonic()
            if (
                not force
                and now_monotonic - self._group_baseline_last_attempt
                < GROUP_BASELINE_RETRY_SECONDS
            ):
                return False
            self._group_baseline_last_attempt = now_monotonic

            metadata = await self.database.get_active_group_baseline_metadata()
            previous_groups = {
                str(group_id)
                for group_id in metadata.get("group_ids") or []
            }
            same_identity = (
                str(metadata.get("platform_id") or "") == platform_id
                and str(metadata.get("bot_self_id") or "") == bot_self_id
            )
            groups_to_refresh: set[str] = set()
            for group_id in self.config.enabled_group_ids:
                if (
                    not same_identity
                    or group_id not in previous_groups
                    or await self.database.get_group_baseline(
                        platform_id=platform_id,
                        group_id=group_id,
                    )
                    is None
                ):
                    groups_to_refresh.add(group_id)

            snapshots: dict[str, tuple[str, ...]] = {}
            try:
                for group_id in sorted(
                    groups_to_refresh,
                    key=int,
                ):
                    snapshot = await fetch_group_member_snapshot(
                        bot,
                        group_id=group_id,
                        self_id=bot_self_id,
                    )
                    snapshots[group_id] = snapshot.member_qq_ids
                states = (
                    await self.service.activate_group_baseline_configuration(
                        fingerprint=fingerprint,
                        platform_id=platform_id,
                        bot_self_id=bot_self_id,
                        enabled_group_ids=self.config.enabled_group_ids,
                        snapshots=snapshots,
                    )
                )
            except (GroupBaselineError, ValueError) as exc:
                safe_error = self.service.safe_error(exc)
                self._group_baseline_error = safe_error
                logger.warning(
                    "群成员历史基线未完成，领取保持全局锁定：%s",
                    safe_error,
                )
                return False

            self._group_baseline_error = ""
            logger.info(
                "群成员历史基线已整批提交：%d 个群，%d 条成员记录。",
                len(states),
                sum(state.member_count for state in states),
            )
            return True

    def _onebot_platforms(self) -> list[tuple[str, Any]]:
        context = getattr(self, "_context", None) or getattr(self, "context", None)
        manager = getattr(context, "platform_manager", None)
        if manager is None:
            return []
        getter = getattr(manager, "get_insts", None)
        instances = getter() if callable(getter) else getattr(manager, "platform_insts", [])
        result: list[tuple[str, Any]] = []
        for instance in instances or []:
            meta_getter = getattr(instance, "meta", None)
            meta = meta_getter() if callable(meta_getter) else None
            if str(getattr(meta, "name", "")) != "aiocqhttp":
                continue
            platform_id = str(getattr(meta, "id", "") or "").strip()
            client_getter = getattr(instance, "get_client", None)
            client = (
                client_getter()
                if callable(client_getter)
                else getattr(instance, "bot", None)
            )
            if platform_id:
                result.append((platform_id, client))
        return result

    async def _group_security_status(self) -> dict[str, Any]:
        configured_groups = len(self.config.enabled_group_ids) if self.config else 0
        if self.database is None or self.config is None:
            return {
                "ready": False,
                "configured_groups": configured_groups,
                "initialized_groups": 0,
                "baseline_members": 0,
                "error": self.config_error or "数据库尚未初始化。",
            }
        platforms = self._onebot_platforms()
        fingerprint = ""
        bot_self_id = ""
        if len(platforms) == 1 and platforms[0][1] is not None:
            try:
                bot_self_id = await resolve_onebot_self_id(platforms[0][1])
                fingerprint = group_baseline_fingerprint(
                    platforms[0][0],
                    bot_self_id,
                    self.config.enabled_group_ids,
                )
            except GroupBaselineError as exc:
                self._group_baseline_error = str(exc)
        stats = await self.database.group_baseline_stats()
        return {
            "ready": await self.database.is_group_baseline_configuration_active(
                fingerprint
            ),
            "configured_groups": configured_groups,
            "initialized_groups": stats["groups"],
            "baseline_members": stats["unique_members"],
            "member_rows": stats["member_rows"],
            "error": self._group_baseline_error,
            "platform_id": platforms[0][0] if len(platforms) == 1 else "",
            "bot_self_id": bot_self_id,
            "fingerprint": fingerprint,
        }


def _welcome_chain(
    config: GiftConfig,
    *,
    qq_id: str,
    nickname: str,
) -> MessageChain:
    parts = render_welcome_parts(
        config.welcome_template,
        values={
            "nickname": nickname,
            "keyword": config.claim_keyword,
            "deadline_days": config.claim_window_days,
            "site_url": config.base_url,
        },
    )
    components = []
    for kind, text in parts:
        if kind == "at":
            components.append(At(qq=qq_id, name=nickname))
        elif text:
            components.append(Plain(text))
    return MessageChain(components)


def _raw_get(raw: Any, key: str) -> Any:
    if raw is None:
        return None
    getter = getattr(raw, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except TypeError:
            pass
    try:
        return raw[key]
    except (KeyError, TypeError):
        return getattr(raw, key, None)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default




def _external_backup_health(path: Path | None) -> str:
    if path is None:
        return "未配置"
    if not path.exists():
        return f"目录不存在：{path}"
    if not path.is_dir():
        return f"不是目录：{path}"
    if not os.access(path, os.W_OK):
        return f"不可写：{path}"
    return f"正常：{path}"
