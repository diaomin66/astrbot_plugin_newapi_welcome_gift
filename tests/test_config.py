from __future__ import annotations

from decimal import Decimal

import pytest

from newapi_gift.config import (
    QUOTA_PER_UNIT,
    GiftConfig,
    normalize_base_url,
    parse_gift_amount,
)
from newapi_gift.errors import ConfigError


def test_valid_config_uses_decimal_quota() -> None:
    config = GiftConfig.from_mapping(
        {
            "newapi_base_url": "https://Example.COM/api/",
            "newapi_admin_pat": "Bearer secret-token",
            "gift_amount": "0.01",
            "enabled_group_ids": ["123", 456],
        }
    )

    assert config.base_url == "https://example.com"
    assert config.admin_pat == "secret-token"
    assert config.admin_user_id is None
    assert config.gift_amount == Decimal("0.01")
    assert config.gift_quota == 5_000
    assert config.enabled_group_ids == frozenset({"123", "456"})


def test_legacy_verification_ttl_setting_is_ignored_after_upgrade() -> None:
    config = GiftConfig.from_mapping(
        {
            "newapi_base_url": "https://newapi.example.com",
            "newapi_admin_pat": "pat",
            "gift_amount": "5",
            "enabled_group_ids": ["123"],
            "verification_ttl_minutes": 10,
        }
    )

    assert not hasattr(config, "verification_ttl_minutes")


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com",
        "ftp://example.com",
        "https://user:pass@example.com",
        "https://example.com/path",
        "https://example.com?x=1",
    ],
)
def test_rejects_unsafe_or_invalid_site_urls(value: str) -> None:
    with pytest.raises(ConfigError):
        normalize_base_url(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:3000", "http://127.0.0.1:3000"),
        ("http://localhost:3000/", "http://localhost:3000"),
        ("http://192.168.1.10:3000", "http://192.168.1.10:3000"),
    ],
)
def test_allows_private_http_sites(value: str, expected: str) -> None:
    assert normalize_base_url(value) == expected


def test_rejects_fractional_internal_quota() -> None:
    with pytest.raises(ConfigError, match="精度过高"):
        parse_gift_amount("0.0000001")


def test_quota_constant_matches_current_newapi_contract() -> None:
    amount, quota = parse_gift_amount("5")
    assert amount == Decimal("5")
    assert quota == 5 * QUOTA_PER_UNIT == 2_500_000


def test_requires_admin_pat_and_group_whitelist() -> None:
    base = {
        "newapi_base_url": "https://newapi.example.com",
        "gift_amount": "5",
        "enabled_group_ids": ["123"],
    }
    with pytest.raises(ConfigError, match="newapi_admin_pat"):
        GiftConfig.from_mapping(base)
    with pytest.raises(ConfigError, match="enabled_group_ids"):
        GiftConfig.from_mapping(
            {
                **base,
                "newapi_admin_pat": "token",
                "enabled_group_ids": [],
            }
        )


def test_rejects_gift_quota_outside_sqlite_int64() -> None:
    with pytest.raises(ConfigError, match="安全整数"):
        parse_gift_amount("18446744073710")


def test_public_site_cannot_disable_tls_verification() -> None:
    with pytest.raises(ConfigError, match="TLS"):
        GiftConfig.from_mapping(
            {
                "newapi_base_url": "https://newapi.example.com",
                "newapi_admin_pat": "pat",
                "gift_amount": "5",
                "enabled_group_ids": ["123"],
                "tls_verify": False,
            }
        )


def test_optional_legacy_newapi_admin_user_id_is_validated() -> None:
    config = GiftConfig.from_mapping(
        {
            "newapi_base_url": "https://newapi.example.com",
            "newapi_admin_pat": "pat",
            "newapi_admin_user_id": "90001",
            "gift_amount": "5",
            "enabled_group_ids": ["123"],
        }
    )
    assert config.admin_user_id == 90001

    with pytest.raises(ConfigError, match="newapi_admin_user_id"):
        GiftConfig.from_mapping(
            {
                "newapi_base_url": "https://newapi.example.com",
                "newapi_admin_pat": "pat",
                "newapi_admin_user_id": "0",
                "gift_amount": "5",
                "enabled_group_ids": ["123"],
            }
        )
