from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .errors import ConfigError

QUOTA_PER_UNIT = 500_000
SQLITE_INT64_MAX = 9_223_372_036_854_775_807
DEFAULT_WELCOME_TEMPLATE = (
    "{at} 欢迎加入！请在 {deadline_days} 天内发送 "
    "@机器人 {keyword} <New API ID> 领取新人礼。"
)


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return bool(value)


def _positive_int(value: Any, name: str, default: int, maximum: int) -> int:
    raw = default if value in (None, "") else value
    try:
        result = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是整数。") from exc
    if result < 1 or result > maximum:
        raise ConfigError(f"{name} 必须在 1 到 {maximum} 之间。")
    return result


def _optional_positive_int(value: Any, name: str, maximum: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是整数。") from exc
    if result < 1 or result > maximum:
        raise ConfigError(f"{name} 必须在 1 到 {maximum} 之间。")
    return result


def normalize_base_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ConfigError("newapi_base_url 未配置。")
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConfigError("newapi_base_url 必须是有效的 http 或 https 地址。")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ConfigError("newapi_base_url 不得包含账号、密码、查询参数或片段。")

    host = parsed.hostname
    if parsed.scheme == "http" and not _is_private_or_loopback_host(host):
        raise ConfigError("公网 New API 站点必须使用 HTTPS。")

    path = parsed.path.rstrip("/")
    if path == "/api":
        path = ""
    elif path:
        raise ConfigError("newapi_base_url 必须填写站点根地址，不得包含额外路径。")

    normalized_host = host.rstrip(".").encode("idna").decode("ascii").lower()
    try:
        port = parsed.port
    except ValueError as exc:
        raise ConfigError("newapi_base_url 端口无效。") from exc
    default_port = (
        parsed.scheme == "https" and port == 443
    ) or (
        parsed.scheme == "http" and port == 80
    )
    host_text = (
        f"[{normalized_host}]"
        if ":" in normalized_host
        else normalized_host
    )
    netloc = host_text if port is None or default_port else f"{host_text}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, path, "", "")).rstrip("/")


def _is_private_or_loopback_host(host: str) -> bool:
    normalized = host.strip("[]").lower()
    if normalized in {"localhost", "localhost.localdomain"}:
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def site_key(base_url: str) -> str:
    return hashlib.sha256(base_url.encode("utf-8")).hexdigest()


def parse_backup_time(value: Any) -> tuple[int, int]:
    raw = str(value or "03:00").strip()
    parts = raw.split(":")
    if len(parts) != 2:
        raise ConfigError("backup_time 必须使用 HH:MM 格式。")
    try:
        hour, minute = (int(part) for part in parts)
    except ValueError as exc:
        raise ConfigError("backup_time 必须使用 HH:MM 格式。") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ConfigError("backup_time 超出有效时间范围。")
    return hour, minute


def parse_group_ids(value: Any) -> frozenset[str]:
    if value is None:
        raw_items: list[Any] = []
    elif isinstance(value, (list, tuple, set, frozenset)):
        raw_items = list(value)
    else:
        raw_items = [part for part in str(value).replace("，", ",").split(",")]
    groups = frozenset(str(item).strip() for item in raw_items if str(item).strip())
    if not groups:
        raise ConfigError("enabled_group_ids 至少需要配置一个群号。")
    if any(not group.isdigit() for group in groups):
        raise ConfigError("enabled_group_ids 只能包含数字群号。")
    return groups


def parse_gift_amount(value: Any) -> tuple[Decimal, int]:
    raw = str(value if value not in (None, "") else "0").strip()
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise ConfigError("gift_amount 必须是有效十进制金额。") from exc
    if not amount.is_finite() or amount <= 0:
        raise ConfigError("gift_amount 必须大于零。")
    quota = amount * QUOTA_PER_UNIT
    if quota != quota.to_integral_value():
        raise ConfigError("gift_amount 精度过高，换算后必须是整数 quota。")
    if quota > SQLITE_INT64_MAX:
        raise ConfigError("gift_amount 过大，换算后超出安全整数范围。")
    return amount, int(quota)


@dataclass(frozen=True, slots=True)
class GiftConfig:
    base_url: str
    admin_pat: str
    admin_user_id: int | None
    gift_amount: Decimal
    gift_quota: int
    enabled_group_ids: frozenset[str]
    claim_keyword: str
    claim_window_days: int
    verification_ttl_minutes: int
    welcome_template: str
    external_backup_dir: Path | None
    backup_hour: int
    backup_minute: int
    tls_verify: bool

    @property
    def site_key(self) -> str:
        return site_key(self.base_url)

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> GiftConfig:
        base_url = normalize_base_url(mapping.get("newapi_base_url"))
        admin_pat = str(mapping.get("newapi_admin_pat") or "").strip()
        if not admin_pat:
            raise ConfigError("newapi_admin_pat 未配置。")
        if admin_pat.lower().startswith("bearer "):
            admin_pat = admin_pat[7:].strip()
        if not admin_pat:
            raise ConfigError("newapi_admin_pat 无效。")

        admin_user_id = _optional_positive_int(
            mapping.get("newapi_admin_user_id"),
            "newapi_admin_user_id",
            SQLITE_INT64_MAX,
        )
        amount, quota = parse_gift_amount(mapping.get("gift_amount"))
        keyword = str(mapping.get("claim_keyword") or "新人礼").strip()
        if not keyword or len(keyword) > 32:
            raise ConfigError("claim_keyword 必须为 1 到 32 个字符。")

        external_raw = str(mapping.get("external_backup_dir") or "").strip()
        external_dir = Path(external_raw).expanduser() if external_raw else None
        backup_hour, backup_minute = parse_backup_time(mapping.get("backup_time"))
        tls_verify = _as_bool(mapping.get("tls_verify"), True)
        normalized_host = urlsplit(base_url).hostname or ""
        if not tls_verify and not _is_private_or_loopback_host(normalized_host):
            raise ConfigError("公网 New API 站点禁止关闭 TLS 证书校验。")

        return cls(
            base_url=base_url,
            admin_pat=admin_pat,
            admin_user_id=admin_user_id,
            gift_amount=amount,
            gift_quota=quota,
            enabled_group_ids=parse_group_ids(mapping.get("enabled_group_ids")),
            claim_keyword=keyword,
            claim_window_days=_positive_int(
                mapping.get("claim_window_days"),
                "claim_window_days",
                7,
                30,
            ),
            verification_ttl_minutes=_positive_int(
                mapping.get("verification_ttl_minutes"),
                "verification_ttl_minutes",
                10,
                1_440,
            ),
            welcome_template=str(
                mapping.get("welcome_template") or DEFAULT_WELCOME_TEMPLATE
            ),
            external_backup_dir=external_dir,
            backup_hour=backup_hour,
            backup_minute=backup_minute,
            tls_verify=tls_verify,
        )
