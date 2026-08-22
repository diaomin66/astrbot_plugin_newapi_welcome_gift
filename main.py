from __future__ import annotations

import asyncio
import inspect
import os
import random
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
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
    from .newapi_gift.onebot import group_baseline_fingerprint
    from .newapi_gift.page_api import GiftPageApi, page_error_payload
    from .newapi_gift.qqofficial import (
        enable_qqofficial_group_member_intent,
        fetch_qqofficial_group_info,
        fetch_qqofficial_group_member_snapshot,
        install_qqofficial_event_parsers,
        is_qqofficial_platform,
    )
    from .newapi_gift.security import is_dashboard_session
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
    from newapi_gift.onebot import group_baseline_fingerprint
    from newapi_gift.page_api import GiftPageApi, page_error_payload
    from newapi_gift.qqofficial import (
        enable_qqofficial_group_member_intent,
        fetch_qqofficial_group_info,
        fetch_qqofficial_group_member_snapshot,
        install_qqofficial_event_parsers,
        is_qqofficial_platform,
    )
    from newapi_gift.security import is_dashboard_session
    from newapi_gift.service import GiftService

PLUGIN_NAME = "astrbot_plugin_newapi_welcome_gift"
PLUGIN_VERSION = "1.2.1"
SITE_SWITCH_CONFIRMATION = "确认切换"
GROUP_BASELINE_RETRY_SECONDS = 60


@register(
    PLUGIN_NAME,
    "Codex",
    "QQ 官方机器人 New API 新人礼、OpenID 群基线与安全一次性额度发放。",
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
        self._official_callback_clients: set[int] = set()
        self._official_original_callbacks: dict[int, tuple[Any, dict[str, Any]]] = {}
        self._official_proactive_groups: dict[str, bool] = {}
        self._official_group_catalog: dict[str, dict[str, Any]] = {}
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

        install_qqofficial_event_parsers()
        self._enable_qqofficial_group_member_intents()
        self._install_qqofficial_callbacks()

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
        self._restore_qqofficial_callbacks()
        if self.client is not None:
            await self.client.close()
        if self.database is not None:
            await self.database.close()
        logger.info("New API 新人礼插件已安全停止。")

    @filter.on_platform_loaded()
    async def on_platform_loaded(self) -> None:
        if self.database is None or self.config is None:
            return
        install_qqofficial_event_parsers()
        self._enable_qqofficial_group_member_intents()
        self._install_qqofficial_callbacks()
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
                "page/groups",
                self.page_groups,
                ["GET"],
                "QQ 官方机器人可用群列表",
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

    async def page_groups(self):
        return await self._page_json(self._official_group_choices)

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE)
    async def handle_group_event(self, event: AstrMessageEvent):
        if not is_qqofficial_platform(event.get_platform_name()):
            return
        event_group_id = str(event.get_group_id() or "").strip()
        if event_group_id:
            await self._remember_qqofficial_group(
                getattr(event, "bot", None),
                event_group_id,
            )
        if (
            self.config is not None
            and event_group_id in self.config.enabled_group_ids
        ):
            await self._refresh_group_member_baselines(
                platform_id=event.get_platform_id(),
                bot=getattr(event, "bot", None),
            )
        if self.config is None or self.service is None:
            return
        if event_group_id not in self.config.enabled_group_ids:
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
            bot_self_id=self._official_identity_for_client(
                event.get_platform_id(),
                getattr(event, "bot", None),
            ),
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

    @gift_admin.command("群列表")
    async def admin_group_list(self, event: AstrMessageEvent):
        event.stop_event()
        if not event.is_admin():
            yield event.plain_result("无权限：仅 AstrBot 管理员可执行。")
            return
        groups = await self._official_group_choices()
        if not groups:
            yield event.plain_result(
                "暂未发现官方群。请确认机器人已入群并开启群消息/群成员事件，"
                "然后重试本命令。"
            )
            return
        lines = ["QQ 官方机器人可用群（配置时填写 group_openid，不是传统 QQ 群号）："]
        for item in groups:
            status = "已选中" if item["selected"] else "未选中"
            number = item["qq_group_number"] or "官方接口未返回数字群号"
            name = item["group_name"] or "未返回群名"
            error = f"；读取错误：{item['error']}" if item["error"] else ""
            lines.append(
                f"- {name}｜QQ群号：{number}｜OpenID：{item['group_openid']}｜"
                f"{status}{error}"
            )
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
                self._install_qqofficial_callbacks()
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
        force: bool = False,
    ) -> bool:
        if self.database is None or self.config is None or self.service is None:
            return False
        async with self._group_baseline_lock:
            platforms = self._official_platforms()
            if len(platforms) != 1:
                self._group_baseline_error = (
                    "必须且只能启用一个 QQ 官方机器人平台实例，"
                    f"当前发现 {len(platforms)} 个。"
                )
                return False

            detected_platform_id, detected_bot, detected_identity = platforms[0]
            if platform_id and str(platform_id) != detected_platform_id:
                self._group_baseline_error = "事件平台与唯一 QQ 官方机器人实例不一致。"
                return False
            platform_id = detected_platform_id
            bot = bot or detected_bot
            if bot is None:
                self._group_baseline_error = "QQ 官方机器人客户端尚未就绪。"
                return False
            bot_self_id = detected_identity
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
                    key=str,
                ):
                    await self._remember_qqofficial_group(bot, group_id)
                    if group_id.isdigit():
                        raise GroupBaselineError(
                            "配置的群标识无法通过官方群信息接口校验；"
                            "请在‘新人礼管理 群列表’中复制 group_openid。"
                        )
                    snapshot = await fetch_qqofficial_group_member_snapshot(
                        bot,
                        group_openid=group_id,
                        bot_identity=bot_self_id,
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

    def _official_platforms(self) -> list[tuple[str, Any, str]]:
        context = getattr(self, "_context", None) or getattr(self, "context", None)
        manager = getattr(context, "platform_manager", None)
        if manager is None:
            return []
        getter = getattr(manager, "get_insts", None)
        instances = getter() if callable(getter) else getattr(manager, "platform_insts", [])
        result: list[tuple[str, Any, str]] = []
        for instance in instances or []:
            meta_getter = getattr(instance, "meta", None)
            meta = meta_getter() if callable(meta_getter) else None
            if not is_qqofficial_platform(str(getattr(meta, "name", ""))):
                continue
            platform_id = str(getattr(meta, "id", "") or "").strip()
            client_getter = getattr(instance, "get_client", None)
            client = (
                client_getter()
                if callable(client_getter)
                else getattr(instance, "bot", None)
            )
            if platform_id:
                result.append(
                    (
                        platform_id,
                        client,
                        self._official_identity(platform_id, client, instance),
                    )
                )
        return result

    def _install_qqofficial_callbacks(self) -> None:
        for platform_id, client, _identity in self._official_platforms():
            if client is None or id(client) in self._official_callback_clients:
                continue
            self._official_callback_clients.add(id(client))
            originals: dict[str, Any] = {}
            callbacks = {
                "on_group_add_robot": self._on_qqofficial_group_add_robot,
                "on_group_del_robot": self._on_qqofficial_group_del_robot,
                "on_group_msg_receive": self._on_qqofficial_group_msg_receive,
                "on_group_msg_reject": self._on_qqofficial_group_msg_reject,
                "on_group_member_add": self._on_qqofficial_group_member_add,
                "on_group_member_remove": self._on_qqofficial_group_member_remove,
                "on_group_join_request": self._on_qqofficial_group_join_request,
            }
            for method_name, handler in callbacks.items():
                previous = getattr(client, method_name, None)
                originals[method_name] = previous

                async def callback(
                    manage_event: Any,
                    *,
                    _previous: Any = previous,
                    _handler: Any = handler,
                    _platform_id: str = platform_id,
                    _client: Any = client,
                ) -> None:
                    if callable(_previous):
                        result = _previous(manage_event)
                        if inspect.isawaitable(result):
                            await result
                    await _handler(
                        _platform_id,
                        _client,
                        manage_event,
                    )

                setattr(client, method_name, callback)
            self._official_original_callbacks[id(client)] = (client, originals)

    def _restore_qqofficial_callbacks(self) -> None:
        for client, originals in self._official_original_callbacks.values():
            for method_name, previous in originals.items():
                try:
                    if previous is None:
                        delattr(client, method_name)
                    else:
                        setattr(client, method_name, previous)
                except (AttributeError, TypeError):
                    logger.warning(
                        "恢复 QQ 官方机器人回调失败：%s",
                        method_name,
                    )
        self._official_original_callbacks.clear()
        self._official_callback_clients.clear()

    async def _on_qqofficial_group_add_robot(
        self,
        platform_id: str,
        client: Any,
        manage_event: Any,
    ) -> None:
        group_id = _manage_event_value(manage_event, "group_openid")
        operator_id = _manage_event_value(manage_event, "op_member_openid")
        await self._record_qqofficial_manage_event(
            "qqofficial_group_add_robot",
            platform_id,
            group_id,
            operator_id,
            manage_event,
        )
        await self._remember_qqofficial_group(client, group_id)
        if self.config and group_id in self.config.enabled_group_ids:
            await self._refresh_group_member_baselines(
                platform_id=platform_id,
                bot=client,
                force=True,
            )

    async def _on_qqofficial_group_del_robot(
        self,
        platform_id: str,
        _client: Any,
        manage_event: Any,
    ) -> None:
        await self._record_qqofficial_manage_event(
            "qqofficial_group_del_robot",
            platform_id,
            _manage_event_value(manage_event, "group_openid"),
            _manage_event_value(manage_event, "op_member_openid"),
            manage_event,
        )

    async def _on_qqofficial_group_msg_receive(
        self,
        platform_id: str,
        _client: Any,
        manage_event: Any,
    ) -> None:
        group_id = _manage_event_value(manage_event, "group_openid")
        self._official_proactive_groups[group_id] = True
        await self._remember_qqofficial_group(_client, group_id)
        await self._record_qqofficial_manage_event(
            "qqofficial_group_msg_receive",
            platform_id,
            group_id,
            _manage_event_value(manage_event, "op_member_openid"),
            manage_event,
        )

    async def _on_qqofficial_group_msg_reject(
        self,
        platform_id: str,
        _client: Any,
        manage_event: Any,
    ) -> None:
        group_id = _manage_event_value(manage_event, "group_openid")
        self._official_proactive_groups[group_id] = False
        await self._record_qqofficial_manage_event(
            "qqofficial_group_msg_reject",
            platform_id,
            group_id,
            _manage_event_value(manage_event, "op_member_openid"),
            manage_event,
        )

    async def _on_qqofficial_group_member_add(
        self,
        platform_id: str,
        client: Any,
        manage_event: Any,
    ) -> None:
        group_id = _manage_event_value(manage_event, "group_openid")
        qq_id = _manage_event_value(manage_event, "member_openid")
        timestamp = _official_event_timestamp(manage_event)
        await self._remember_qqofficial_group(client, group_id)
        await self._record_qqofficial_manage_event(
            "qqofficial_group_member_add",
            platform_id,
            group_id,
            qq_id,
            manage_event,
        )
        if (
            self.config is None
            or self.service is None
            or self.database is None
            or group_id not in self.config.enabled_group_ids
            or not qq_id
            or timestamp is None
        ):
            return
        await self._record_qqofficial_join_and_welcome(
            platform_id=platform_id,
            bot=client,
            group_id=group_id,
            qq_id=qq_id,
            joined_at=timestamp,
            nickname=_manage_event_value(manage_event, "username") or qq_id,
        )

    async def _on_qqofficial_group_member_remove(
        self,
        platform_id: str,
        _client: Any,
        manage_event: Any,
    ) -> None:
        await self._remember_qqofficial_group(
            _client,
            _manage_event_value(manage_event, "group_openid"),
        )
        await self._record_qqofficial_manage_event(
            "qqofficial_group_member_remove",
            platform_id,
            _manage_event_value(manage_event, "group_openid"),
            _manage_event_value(manage_event, "member_openid"),
            manage_event,
        )

    async def _on_qqofficial_group_join_request(
        self,
        platform_id: str,
        _client: Any,
        manage_event: Any,
    ) -> None:
        await self._remember_qqofficial_group(
            _client,
            _manage_event_value(manage_event, "group_openid"),
        )
        await self._record_qqofficial_manage_event(
            "qqofficial_group_join_request",
            platform_id,
            _manage_event_value(manage_event, "group_openid"),
            _manage_event_value(manage_event, "member_openid"),
            manage_event,
        )

    async def _record_qqofficial_manage_event(
        self,
        kind: str,
        platform_id: str,
        group_id: str,
        operator_id: str,
        manage_event: Any,
    ) -> None:
        if self.database is None:
            return
        await self.database.record_audit_event(
            kind=kind,
            qq_id=operator_id,
            details={
                "platform_id": platform_id,
                "group_openid": group_id,
                "operator_member_openid": operator_id,
                "member_openid": _manage_event_value(manage_event, "member_openid"),
                "user_openid": _manage_event_value(manage_event, "user_openid"),
                "join_request_id": _manage_event_value(
                    manage_event,
                    "join_request_id",
                ),
                "username": _manage_event_value(manage_event, "username"),
                "event_id": str(getattr(manage_event, "event_id", "") or ""),
                "timestamp": str(getattr(manage_event, "timestamp", "") or ""),
            },
            created_at=int(time.time()),
        )

    def _official_identity(
        self,
        platform_id: str,
        bot: Any = None,
        instance: Any = None,
    ) -> str:
        for owner in (instance, bot):
            for attr in ("appid", "app_id", "bot_id"):
                value = str(getattr(owner, attr, "") or "").strip()
                if value:
                    return value
            config = getattr(owner, "config", None) or getattr(owner, "platform_config", None)
            if isinstance(config, Mapping):
                for key in ("appid", "app_id", "id"):
                    value = str(config.get(key) or "").strip()
                    if value:
                        return value
        return f"qq_official:{str(platform_id).strip()}"

    def _official_identity_for_client(self, platform_id: str, client: Any) -> str:
        for candidate_platform_id, candidate_client, identity in self._official_platforms():
            if (
                candidate_platform_id == str(platform_id)
                and candidate_client is client
            ):
                return identity
        return self._official_identity(platform_id, client)

    def _enable_qqofficial_group_member_intents(self) -> None:
        for _platform_id, client, _identity in self._official_platforms():
            enable_qqofficial_group_member_intent(client)

    async def _remember_qqofficial_group(
        self,
        bot: Any,
        group_openid: str,
    ) -> dict[str, Any] | None:
        normalized = str(group_openid or "").strip()
        if bot is None or not normalized:
            return None
        try:
            info = await fetch_qqofficial_group_info(
                bot,
                group_openid=normalized,
            )
        except GroupBaselineError as exc:
            item = self._official_group_catalog.setdefault(
                normalized,
                {
                    "group_openid": normalized,
                    "group_name": "",
                    "qq_group_number": "",
                    "member_count": None,
                    "error": self.service.safe_error(exc)
                    if self.service
                    else str(exc),
                },
            )
            item["error"] = (
                self.service.safe_error(exc) if self.service else str(exc)
            )
            return item
        item = {
            "group_openid": info.group_openid,
            "group_name": info.group_name,
            "qq_group_number": info.qq_group_number,
            "member_count": info.member_count,
            "error": "",
        }
        self._official_group_catalog[normalized] = item
        return item

    async def _official_group_choices(self) -> list[dict[str, Any]]:
        platforms = self._official_platforms()
        if len(platforms) != 1 or platforms[0][1] is None:
            return [
                {
                    **item,
                    "selected": bool(
                        self.config
                        and item["group_openid"] in self.config.enabled_group_ids
                    ),
                }
                for key, item in sorted(
                    self._official_group_catalog.items(), key=lambda pair: pair[0]
                )
            ]
        _platform_id, bot, _identity = platforms[0]
        group_ids = set(self._official_group_catalog)
        if self.config is not None:
            group_ids.update(self.config.enabled_group_ids)
        if self.database is not None:
            group_ids.update(await self.database.list_qqofficial_group_ids())
        for group_id in sorted(group_ids, key=str):
            await self._remember_qqofficial_group(bot, group_id)
        result: list[dict[str, Any]] = []
        selected = self.config.enabled_group_ids if self.config else frozenset()
        for group_id in sorted(self._official_group_catalog, key=str):
            item = dict(self._official_group_catalog[group_id])
            item["selected"] = group_id in selected
            result.append(item)
        return result

    async def _record_qqofficial_join_and_welcome(
        self,
        *,
        platform_id: str,
        bot: Any,
        group_id: str,
        qq_id: str,
        joined_at: int,
        nickname: str,
    ) -> None:
        assert self.service is not None
        assert self.database is not None
        should_welcome = await self.service.record_join(
            platform_id=platform_id,
            bot_self_id=self._official_identity_for_client(platform_id, bot),
            group_id=group_id,
            qq_id=qq_id,
            joined_at=joined_at,
        )
        if not should_welcome or self.config is None:
            return
        welcome_text = _welcome_text(
            self.config,
            qq_id=qq_id,
            nickname=nickname,
        )
        try:
            await _send_qqofficial_group_text(
                bot,
                group_openid=group_id,
                content=welcome_text,
                claim_keyword=self.config.claim_keyword,
            )
        except Exception:
            logger.exception("发送 New API 新人礼欢迎消息失败。")
            return
        await self.database.mark_welcome_sent(
            platform_id=platform_id,
            group_id=group_id,
            qq_id=qq_id,
        )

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
        platforms = self._official_platforms()
        fingerprint = ""
        bot_self_id = ""
        if len(platforms) == 1 and platforms[0][1] is not None:
            bot_self_id = platforms[0][2]
            fingerprint = group_baseline_fingerprint(
                platforms[0][0],
                bot_self_id,
                self.config.enabled_group_ids,
            )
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


def _welcome_text(
    config: GiftConfig,
    *,
    qq_id: str,
    nickname: str,
) -> str:
    parts = render_welcome_parts(
        config.welcome_template,
        values={
            "nickname": nickname,
            "keyword": config.claim_keyword,
            "deadline_days": config.claim_window_days,
            "site_url": config.base_url,
        },
    )
    text_parts: list[str] = []
    for kind, text in parts:
        if kind == "at":
            text_parts.append(f"<@{qq_id}>")
        elif text:
            text_parts.append(text)
    return "".join(text_parts)


def _official_member_name(raw: Any) -> str:
    author = getattr(raw, "author", None)
    return str(
        getattr(author, "username", None)
        or getattr(author, "nick", None)
        or getattr(author, "member_openid", None)
        or ""
    ).strip()


def _manage_event_value(event: Any, key: str) -> str:
    return str(getattr(event, key, None) or "").strip()


def _official_event_timestamp(event: Any) -> int | None:
    try:
        timestamp = int(getattr(event, "timestamp", 0) or 0)
    except (TypeError, ValueError):
        return None
    if timestamp <= 0 or timestamp > int(time.time()) + 300:
        return None
    return timestamp


async def _send_qqofficial_group_text(
    bot: Any,
    *,
    group_openid: str,
    content: str,
    event_id: str = "",
    claim_keyword: str = "",
) -> None:
    api = getattr(bot, "api", None)
    post_group_message = getattr(api, "post_group_message", None)
    if callable(post_group_message):
        payload: dict[str, Any] = {
            "group_openid": group_openid,
            "msg_type": 2 if claim_keyword else 0,
            "msg_seq": random.randint(1, 10_000),
        }
        if claim_keyword:
            payload["markdown"] = {"content": content}
            payload["keyboard"] = {
                "content": {
                    "rows": [
                        {
                            "buttons": [
                                {
                                    "id": "newapi_gift_claim",
                                    "render_data": {
                                        "label": "领取新人礼",
                                        "visited_label": "请输入数字 ID",
                                        "style": 1,
                                    },
                                    "action": {
                                        "type": 2,
                                        "permission": {
                                            "type": 2,
                                            "specify_role_ids": [],
                                            "specify_user_ids": [],
                                        },
                                        "click_limit": 0,
                                        "data": f"{claim_keyword} ",
                                        "at_bot_show_channel_list": False,
                                    },
                                }
                            ]
                        }
                    ]
                }
            }
        else:
            payload["content"] = content
        if event_id:
            payload["event_id"] = event_id
        await post_group_message(**payload)
        return
    raise RuntimeError("QQ 官方机器人客户端不支持群消息发送。")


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
