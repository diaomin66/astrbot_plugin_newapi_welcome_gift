from __future__ import annotations

from pathlib import Path

PAGE_DIR = Path(__file__).resolve().parents[1] / "pages" / "newapi-gift"


def test_page_entry_loads_bridge_before_application_script() -> None:
    html = (PAGE_DIR / "index.html").read_text(encoding="utf-8")
    bridge_index = html.index("/api/plugin/page/bridge-sdk.js")
    app_index = html.index("./app.js")

    assert bridge_index < app_index
    assert 'data-dataset="redemptions"' in html
    assert 'data-dataset="permanent_locks"' in html
    assert 'data-dataset="joins"' in html
    assert 'data-dataset="group_baselines"' in html
    assert 'data-dataset="group_members"' in html
    assert 'data-dataset="baseline"' in html
    assert 'data-dataset="challenges"' in html
    assert 'data-dataset="audit"' in html
    assert 'data-dataset="backups"' in html
    assert 'data-dataset="sites"' in html


def test_page_frontend_is_read_only_and_covers_all_page_apis() -> None:
    script = (PAGE_DIR / "app.js").read_text(encoding="utf-8")

    assert 'apiGet("page/overview"' in script
    assert 'apiGet("page/table"' in script
    assert 'apiGet("page/export"' in script
    assert "apiPost(" not in script
    assert "bridge.apiPost" not in script
    assert "window.AstrBotPluginPage" in script
    assert "group_baselines" in script
    assert "group_members" in script
    assert "permanent_locks" in script
    assert "groupSecurityDetails" in script
    assert "admin_user_id" in script
    assert "uiTheme" in script
    assert "themeMode" in script
    assert "isDark" in script


def test_page_source_does_not_embed_secrets_or_verification_codes() -> None:
    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            PAGE_DIR / "index.html",
            PAGE_DIR / "app.js",
            PAGE_DIR / "style.css",
        )
    )

    assert "admin-pat" not in combined
    assert "NAG-ABC234" not in combined
    assert "innerHTML" not in combined
    assert "eval(" not in combined
