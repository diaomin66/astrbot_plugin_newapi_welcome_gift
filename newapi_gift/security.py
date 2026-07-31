from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

VERIFICATION_CODE_PATTERN = re.compile(r"\bNAG-[A-Z2-9]{6}\b")
AUTHORIZATION_PATTERN = re.compile(
    r"\bAuthorization\s*[:=]\s*(?:Bearer|Basic)\s+[^\s,;]+",
    re.IGNORECASE,
)
BEARER_PATTERN = re.compile(r"\bBearer\s+[^\s,;]+", re.IGNORECASE)
BASIC_AUTH_PATTERN = re.compile(r"\bBasic\s+[A-Za-z0-9+/=_-]+", re.IGNORECASE)
CREDENTIAL_ASSIGNMENT_PATTERN = re.compile(
    (
        r"\b(?:api[_-]?key|apikey|x[_-]?api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|client[_-]?secret|token|secret|password|"
        r"credential|cookie|set[_-]?cookie|session|private[_-]?key|"
        r"auth|authorization|jwt)\b\s*[:=]\s*"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
    ),
    re.IGNORECASE,
)

SENSITIVE_KEY_NAMES = frozenset(
    {
        "pat",
        "token",
        "secret",
        "password",
        "authorization",
        "verificationcode",
        "apikey",
        "xapikey",
        "credential",
        "cookie",
        "setcookie",
        "session",
        "privatekey",
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "auth",
        "jwt",
    }
)


def is_sensitive_key(value: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    return normalized in SENSITIVE_KEY_NAMES or any(
        normalized.endswith(name) for name in SENSITIVE_KEY_NAMES
    )


def redact_sensitive_text(
    value: Any,
    *,
    secret_values: Iterable[str] = (),
) -> str:
    text = str(value or "")
    for secret in secret_values:
        if secret:
            text = text.replace(str(secret), "[已隐藏]")
    text = AUTHORIZATION_PATTERN.sub("Authorization: [已隐藏]", text)
    text = BEARER_PATTERN.sub("Bearer [已隐藏]", text)
    text = BASIC_AUTH_PATTERN.sub("Basic [已隐藏]", text)
    text = CREDENTIAL_ASSIGNMENT_PATTERN.sub("[敏感凭据已隐藏]", text)
    text = VERIFICATION_CODE_PATTERN.sub("[验证码已隐藏]", text)
    return text


def is_dashboard_session(username: Any) -> bool:
    normalized = str(username or "").strip()
    return bool(normalized) and not normalized.startswith("api_key:")


def validate_notice_timestamp(
    value: Any,
    *,
    received_at: int,
    max_skew_seconds: int,
) -> tuple[int | None, str]:
    try:
        timestamp = int(value)
    except (TypeError, ValueError, OverflowError):
        return None, "invalid_event_time"
    if timestamp <= 0:
        return None, "invalid_event_time"
    if abs(int(received_at) - timestamp) > max(int(max_skew_seconds), 0):
        return timestamp, "stale_or_future_event"
    return timestamp, ""
