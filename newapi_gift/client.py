from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from .config import QUOTA_PER_UNIT
from .errors import NewApiAmbiguousError, NewApiError, NewApiRejectedError

SQLITE_INT64_MAX = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class NewApiUser:
    user_id: int
    username: str
    display_name: str
    role: int
    status: int
    created_at: int

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> NewApiUser:
        try:
            user_id = int(payload["id"])
            role = int(payload["role"])
            status = int(payload["status"])
            created_at = int(payload["created_at"])
        except (KeyError, TypeError, ValueError) as exc:
            raise NewApiError("New API 用户响应缺少必要字段。") from exc
        if user_id <= 0 or user_id > SQLITE_INT64_MAX or created_at <= 0:
            raise NewApiError("New API 用户响应包含无效 ID 或创建时间。")
        return cls(
            user_id=user_id,
            username=str(payload.get("username") or ""),
            display_name=str(payload.get("display_name") or ""),
            role=role,
            status=status,
            created_at=created_at,
        )


class NewApiClient:
    def __init__(
        self,
        base_url: str,
        admin_pat: str,
        *,
        admin_user_id: int | None = None,
        verify_tls: bool = True,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.configured_admin_user_id = admin_user_id
        self.admin_user_id: int | None = None
        self.quota_per_unit: int | None = None
        self.quota_display_type = ""
        headers = {
            "Authorization": f"Bearer {admin_pat}",
            "Accept": "application/json",
            "User-Agent": "astrbot-newapi-welcome-gift/1.0.2",
        }
        if admin_user_id is not None:
            headers["New-Api-User"] = str(admin_user_id)
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds),
            verify=verify_tls,
            follow_redirects=False,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def healthcheck(self) -> None:
        status_payload = await self._request_json("GET", "/api/status")
        status_data = self._success_data(status_payload)
        if not isinstance(status_data, dict):
            raise NewApiError("New API 站点状态响应无效。")
        try:
            quota_per_unit_decimal = Decimal(
                str(status_data["quota_per_unit"])
            )
        except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
            raise NewApiError("New API quota_per_unit 无效。") from exc
        if (
            not quota_per_unit_decimal.is_finite()
            or quota_per_unit_decimal <= 0
            or quota_per_unit_decimal
            != quota_per_unit_decimal.to_integral_value()
        ):
            raise NewApiError("New API quota_per_unit 必须是正整数。")
        quota_per_unit = int(quota_per_unit_decimal)
        if quota_per_unit != QUOTA_PER_UNIT:
            raise NewApiError(
                "目标站点 quota_per_unit 与插件兼容值 500000 不一致，"
                "为避免发错美元等值额度已锁定发放。"
            )
        quota_display_type = str(
            status_data.get("quota_display_type") or ""
        ).strip().upper()
        if quota_display_type not in {"USD", "CNY", "TOKENS", "CUSTOM"}:
            raise NewApiError("New API quota_display_type 无效。")
        self.quota_per_unit = quota_per_unit
        self.quota_display_type = quota_display_type

        payload = await self._request_json("GET", "/api/user/self")
        data = self._success_data(payload)
        if not isinstance(data, dict):
            raise NewApiError("New API 当前 PAT 用户响应无效。")
        try:
            admin_user_id = int(data["id"])
            role = int(data["role"])
            status = int(data["status"])
        except (KeyError, TypeError, ValueError) as exc:
            raise NewApiError("New API 当前 PAT 用户响应缺少必要字段。") from exc
        if admin_user_id <= 0 or role < 10 or status != 1:
            raise NewApiError("newapi_admin_pat 必须属于已启用的管理员账号。")
        if (
            self.configured_admin_user_id is not None
            and admin_user_id != self.configured_admin_user_id
        ):
            raise NewApiError(
                "newapi_admin_user_id 与管理员 PAT 所属用户 ID 不一致，"
                "已拒绝继续请求。"
            )
        self.admin_user_id = admin_user_id
        await self._get_user_page(page=1, page_size=1)

    async def get_user_total(self) -> int:
        data = await self._get_user_page(page=1, page_size=1)
        try:
            total = int(data["total"])
        except (KeyError, TypeError, ValueError) as exc:
            raise NewApiError("New API 用户列表 total 字段无效。") from exc
        if total < 0:
            raise NewApiError("New API 用户总数不能为负数。")
        return total

    async def list_all_user_ids(self) -> list[int]:
        first = await self._scan_all_user_ids()
        second = await self._scan_all_user_ids()
        if first != second:
            raise NewApiError(
                "New API 用户列表连续两次完整扫描结果不一致，拒绝提交不稳定基线。"
            )
        return first

    async def _scan_all_user_ids(self) -> list[int]:
        page = 1
        page_size = 100
        result: list[int] = []
        seen: set[int] = set()
        expected_total: int | None = None
        while True:
            data = await self._get_user_page(page=page, page_size=page_size)
            items = data.get("items")
            if not isinstance(items, list):
                raise NewApiError("New API 用户列表 items 字段无效。")
            for item in items:
                if not isinstance(item, dict):
                    raise NewApiError("New API 用户列表包含无效条目。")
                try:
                    user_id = int(item["id"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise NewApiError("New API 用户列表包含无效 ID。") from exc
                if (
                    user_id <= 0
                    or user_id > SQLITE_INT64_MAX
                    or user_id in seen
                ):
                    raise NewApiError("New API 用户列表包含重复或无效 ID。")
                seen.add(user_id)
                result.append(user_id)

            try:
                total = int(data["total"])
            except (KeyError, TypeError, ValueError) as exc:
                raise NewApiError("New API 用户列表 total 字段无效。") from exc
            if total < 0:
                raise NewApiError("New API 用户列表 total 不能为负数。")
            if expected_total is None:
                expected_total = total
            elif total != expected_total:
                raise NewApiError("New API 用户列表 total 在分页期间发生变化。")
            if len(result) > total:
                raise NewApiError("New API 用户列表条目数超过 total。")
            if len(result) == total:
                break
            if not items:
                raise NewApiError("New API 用户列表在达到 total 前提前结束。")
            page += 1
        return result

    async def get_user(self, user_id: int) -> NewApiUser:
        payload = await self._request_json("GET", f"/api/user/{int(user_id)}")
        data = self._success_data(payload)
        if not isinstance(data, dict):
            raise NewApiError("New API 用户详情 data 字段无效。")
        user = NewApiUser.from_payload(data)
        if user.user_id != int(user_id):
            raise NewApiError("New API 用户详情 ID 与请求目标不一致。")
        return user

    async def add_quota(self, user_id: int, value: int) -> None:
        try:
            response = await self._client.post(
                "/api/user/manage",
                json={
                    "id": int(user_id),
                    "action": "add_quota",
                    "mode": "add",
                    "value": int(value),
                },
            )
        except httpx.RequestError as exc:
            raise NewApiAmbiguousError(
                "额度请求结果未知，已停止自动重试。"
            ) from exc

        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise NewApiAmbiguousError(
                "额度请求返回了无法解析的响应，结果未知。"
            ) from exc
        if not isinstance(payload, dict):
            raise NewApiAmbiguousError("额度请求响应结构无效，结果未知。")
        if payload.get("success") is True and response.is_success:
            return
        if payload.get("success") is False:
            raise NewApiAmbiguousError(
                "New API 返回 success=false；官方额度更新可能已部分生效，"
                "已按结果不确定永久锁定，禁止自动重试。"
            )
        raise NewApiAmbiguousError(
            f"额度请求返回 HTTP {response.status_code}，结果未知。"
        )

    async def get_manage_logs(
        self,
        *,
        start_timestamp: int,
        end_timestamp: int,
    ) -> list[dict[str, Any]]:
        page = 1
        result: list[dict[str, Any]] = []
        while True:
            payload = await self._request_json(
                "GET",
                "/api/log/",
                params={
                    "p": page,
                    "page_size": 100,
                    "type": 3,
                    "start_timestamp": int(start_timestamp),
                    "end_timestamp": int(end_timestamp),
                },
            )
            data = self._success_data(payload)
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise NewApiError("New API 管理日志响应无效。")
            items = [item for item in data["items"] if isinstance(item, dict)]
            result.extend(items)
            total = int(data.get("total", len(result)))
            if len(result) >= total or not items:
                return result
            page += 1

    async def _get_user_page(self, *, page: int, page_size: int) -> dict[str, Any]:
        payload = await self._request_json(
            "GET",
            "/api/user/",
            params={
                "p": page,
                "page_size": page_size,
                "sort_by": "id",
                "sort_order": "asc",
            },
        )
        data = self._success_data(payload)
        if not isinstance(data, dict):
            raise NewApiError("New API 用户列表 data 字段无效。")
        return data

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, params=params)
        except httpx.RequestError as exc:
            raise NewApiError("无法连接 New API 站点。") from exc
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise NewApiError(
                f"New API 返回了无法解析的响应（HTTP {response.status_code}）。"
            ) from exc
        if not isinstance(payload, dict):
            raise NewApiError("New API 响应结构无效。")
        if not response.is_success or payload.get("success") is False:
            message = str(
                payload.get("message") or f"HTTP {response.status_code}"
            )
            if (
                self.configured_admin_user_id is None
                and "new-api-user" in message.lower()
            ):
                raise NewApiError(
                    "目标站点仍使用旧版 New API 鉴权，需要管理员用户 ID。"
                    "请在插件配置中填写 newapi_admin_user_id，"
                    "其值必须是管理员 PAT 所属账号的数字 ID。"
                )
            raise NewApiRejectedError(message)
        return payload

    @staticmethod
    def _success_data(payload: dict[str, Any]) -> Any:
        if payload.get("success") is not True:
            raise NewApiRejectedError(str(payload.get("message") or "请求失败"))
        return payload.get("data")
