from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SQLITE_INT64_MAX = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class ClaimParseResult:
    addressed: bool
    user_id: int | None = None
    error: str = ""


def parse_claim_message(
    components: Iterable[Any],
    *,
    self_id: str,
    keyword: str,
) -> ClaimParseResult:
    addressed = False
    text_parts: list[str] = []
    for component in components:
        component_name = component.__class__.__name__
        if component_name in {"At", "AtAll"}:
            if str(getattr(component, "qq", "")) == str(self_id):
                addressed = True
        elif component_name == "Plain":
            text_parts.append(str(getattr(component, "text", "")))

    if not addressed:
        return ClaimParseResult(False)
    text = " ".join(text_parts).strip()
    if not text.startswith(keyword):
        return ClaimParseResult(True)

    pattern = re.compile(
        rf"^{re.escape(keyword)}\s+(?:ID\s*[:：]?\s*)?(\d+)$",
        re.IGNORECASE,
    )
    match = pattern.fullmatch(text)
    if not match:
        return ClaimParseResult(
            True,
            error=f"格式错误，请发送：@机器人 {keyword} <New API数字ID>",
        )
    raw_user_id = match.group(1)
    if len(raw_user_id) > 19:
        return ClaimParseResult(
            True,
            error=f"New API ID 必须在 1 到 {SQLITE_INT64_MAX} 之间。",
        )
    try:
        user_id = int(raw_user_id)
    except (ValueError, OverflowError):
        return ClaimParseResult(True, error="New API ID 无效。")
    if user_id <= 0 or user_id > SQLITE_INT64_MAX:
        return ClaimParseResult(
            True,
            error=f"New API ID 必须在 1 到 {SQLITE_INT64_MAX} 之间。",
        )
    return ClaimParseResult(True, user_id=user_id)


def render_welcome_parts(
    template: str,
    *,
    values: Mapping[str, Any],
) -> list[tuple[str, str]]:
    source = template if "{at}" in template else "{at} " + template
    parts: list[tuple[str, str]] = []
    for index, raw_part in enumerate(source.split("{at}")):
        if raw_part:
            # Use literal token replacement so Markdown braces, code blocks,
            # and JSON examples are preserved instead of being parsed as format syntax.
            rendered = raw_part
            for key, value in values.items():
                rendered = rendered.replace(
                    "{" + str(key) + "}",
                    str(value),
                )
            if rendered:
                parts.append(("text", rendered))
        if index < source.count("{at}"):
            parts.append(("at", ""))
    return parts


def normalize_markdown_line_breaks(content: str) -> str:
    """Make configured Markdown line breaks explicit for QQ's renderer."""
    normalized = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    result: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("```"):
            result.append(line)
            in_fence = not in_fence
            continue
        if in_fence or not line or line.endswith(("  ", "\\")):
            result.append(line)
            continue
        result.append(line + "  ")
    return "\n".join(result).strip()


def remove_duplicate_bot_mentions(content: str) -> str:
    """Remove literal self-mentions that duplicate the official At segment."""
    return re.sub(r"@(?:我|机器人)", "", str(content or ""))
