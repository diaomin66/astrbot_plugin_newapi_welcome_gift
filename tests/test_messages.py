from __future__ import annotations

from newapi_gift.messages import (
    normalize_markdown_line_breaks,
    parse_claim_message,
    remove_duplicate_bot_mentions,
    render_welcome_parts,
)


class At:
    def __init__(self, qq: str) -> None:
        self.qq = qq


class Plain:
    def __init__(self, text: str) -> None:
        self.text = text


def test_claim_requires_real_at_to_bot() -> None:
    result = parse_claim_message(
        [Plain("新人礼 123")],
        self_id="999",
        keyword="新人礼",
    )
    assert result.addressed is False


def test_claim_parses_spacing_and_optional_id_label() -> None:
    result = parse_claim_message(
        [At("999"), Plain(" 新人礼   ID： 12345 ")],
        self_id="999",
        keyword="新人礼",
    )
    assert result.addressed is True
    assert result.user_id == 12345
    assert result.error == ""


def test_claim_ignores_other_addressed_content() -> None:
    result = parse_claim_message(
        [At("999"), Plain("你好")],
        self_id="999",
        keyword="新人礼",
    )
    assert result.addressed is True
    assert result.user_id is None
    assert result.error == ""


def test_claim_reports_bad_keyword_payload() -> None:
    result = parse_claim_message(
        [At("999"), Plain("新人礼 123 456")],
        self_id="999",
        keyword="新人礼",
    )
    assert result.user_id is None
    assert "格式错误" in result.error


def test_welcome_always_contains_at_and_safe_placeholders() -> None:
    parts = render_welcome_parts(
        "欢迎 {nickname}，使用 {keyword}，未知 {unknown}",
        values={"nickname": "新人", "keyword": "新人礼"},
    )
    assert parts[0] == ("at", "")
    assert "欢迎 新人" in parts[1][1]
    assert "{unknown}" in parts[1][1]


def test_welcome_markdown_preserves_formatting_and_literal_braces() -> None:
    parts = render_welcome_parts(
        "# 欢迎 {nickname}\n\n**领取方式**：`{keyword} 123`\n\n```json\n{\"id\": 123}\n```",
        values={
            "nickname": "新人",
            "keyword": "新人礼",
        },
    )
    rendered = "".join(text for kind, text in parts if kind == "text")
    assert "# 欢迎 新人" in rendered
    assert "**领取方式**" in rendered
    assert "`新人礼 123`" in rendered
    assert '{"id": 123}' in rendered


def test_markdown_line_breaks_are_explicit_but_code_fences_are_untouched() -> None:
    rendered = normalize_markdown_line_breaks(
        "第一行\n第二行\n\n```json\n{\"id\": 1}\n```"
    )
    assert "第一行  \n第二行" in rendered
    assert "```json\n{\"id\": 1}\n```" in rendered


def test_duplicate_literal_bot_mentions_are_removed() -> None:
    assert remove_duplicate_bot_mentions("请在 7 天内@我并发送 @机器人") == (
        "请在 7 天内并发送 "
    )
