from __future__ import annotations

import json

import httpx
import pytest

from newapi_gift.client import NewApiClient
from newapi_gift.errors import (
    NewApiAmbiguousError,
    NewApiError,
)


@pytest.mark.asyncio
async def test_lists_all_users_with_pagination() -> None:
    seen_pages: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["p"])
        seen_pages.append(page)
        items = [{"id": index} for index in range(1, 101)] if page == 1 else [{"id": 101}]
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": page,
                    "page_size": 100,
                    "total": 101,
                    "items": items,
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.list_all_user_ids() == list(range(1, 102))
        assert seen_pages == [1, 2, 1, 2]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_get_user_total_uses_lightweight_first_page() -> None:
    captured: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": 1,
                    "page_size": 1,
                    "total": 345,
                    "items": [{"id": 1}],
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.get_user_total() == 345
    finally:
        await client.close()
    assert captured["p"] == "1"
    assert captured["page_size"] == "1"


@pytest.mark.asyncio
async def test_add_quota_uses_atomic_increment_payload() -> None:
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers["Authorization"]
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"success": True, "message": ""})

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.add_quota(123, 2_500_000)
    finally:
        await client.close()

    assert captured == {
        "path": "/api/user/manage",
        "auth": "Bearer pat",
        "json": {
            "id": 123,
            "action": "add_quota",
            "mode": "add",
            "value": 2_500_000,
        },
    }


@pytest.mark.asyncio
async def test_legacy_admin_user_header_is_sent_when_configured() -> None:
    captured: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["newapi_user"] = request.headers["New-Api-User"]
        return httpx.Response(200, json={"success": True, "message": ""})

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        admin_user_id=90001,
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.add_quota(123, 2_500_000)
    finally:
        await client.close()

    assert captured == {"newapi_user": "90001"}


@pytest.mark.asyncio
async def test_legacy_header_error_explains_required_config() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "quota_per_unit": 500_000,
                        "quota_display_type": "USD",
                    },
                },
            )
        return httpx.Response(
            401,
            json={
                "success": False,
                "message": "Unauthorized, New-Api-User header not provided",
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="newapi_admin_user_id"):
            await client.healthcheck()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_success_false_is_ambiguous_for_quota_mutation() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": False, "message": "denied"})

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiAmbiguousError, match="success=false"):
            await client.add_quota(1, 500_000)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_transport_failure_is_ambiguous_for_mutation() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lost response", request=request)

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiAmbiguousError):
            await client.add_quota(1, 500_000)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_server_error_is_ambiguous_even_with_success_false() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502,
            json={"success": False, "message": "bad gateway"},
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiAmbiguousError):
            await client.add_quota(1, 500_000)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_healthcheck_records_authenticated_admin_identity() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "quota_per_unit": 500_000,
                        "quota_display_type": "USD",
                    },
                },
            )
        if request.url.path == "/api/user/self":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {"id": 90001, "role": 10, "status": 1},
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": 1,
                    "page_size": 1,
                    "total": 0,
                    "items": [],
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.healthcheck()
        assert client.admin_user_id == 90001
        assert client.quota_per_unit == 500_000
        assert client.quota_display_type == "USD"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_healthcheck_rejects_mismatched_configured_admin_user_id() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "quota_per_unit": 500_000,
                        "quota_display_type": "USD",
                    },
                },
            )
        if request.url.path == "/api/user/self":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {"id": 90001, "role": 10, "status": 1},
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"page": 1, "page_size": 1, "total": 0, "items": []},
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        admin_user_id=90002,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="不一致"):
            await client.healthcheck()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_healthcheck_rejects_custom_quota_per_unit() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "quota_per_unit": 1_000_000,
                    "quota_display_type": "USD",
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="quota_per_unit"):
            await client.healthcheck()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_get_user_parses_required_fields() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "id": 42,
                    "username": "u",
                    "display_name": "User NAG-ABC234",
                    "role": 1,
                    "status": 1,
                    "created_at": 1234,
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        user = await client.get_user(42)
    finally:
        await client.close()
    assert user.user_id == 42
    assert user.display_name.endswith("NAG-ABC234")
    assert user.created_at == 1234


@pytest.mark.asyncio
async def test_user_scan_requires_total() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"page": 1, "page_size": 100, "items": [{"id": 1}]},
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="total"):
            await client.list_all_user_ids()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_user_scan_rejects_total_change() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["p"])
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": page,
                    "page_size": 100,
                    "total": 101 if page == 1 else 102,
                    "items": (
                        [{"id": index} for index in range(1, 101)]
                        if page == 1
                        else [{"id": 101}]
                    ),
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="total"):
            await client.list_all_user_ids()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_user_scan_rejects_duplicate_id() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": 1,
                    "page_size": 100,
                    "total": 2,
                    "items": [{"id": 1}, {"id": 1}],
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="ID"):
            await client.list_all_user_ids()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_user_scan_requires_two_identical_snapshots() -> None:
    scan = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal scan
        scan += 1
        user_id = 1 if scan == 1 else 2
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "page": 1,
                    "page_size": 100,
                    "total": 1,
                    "items": [{"id": user_id}],
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="涓ゆ|两次"):
            await client.list_all_user_ids()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_get_user_rejects_mismatched_id() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "id": 99,
                    "username": "u",
                    "display_name": "u",
                    "role": 1,
                    "status": 1,
                    "created_at": 1234,
                },
            },
        )

    client = NewApiClient(
        "https://newapi.example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="ID"):
            await client.get_user(42)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_user_scan_rejects_id_outside_sqlite_int64() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/user/"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": [{"id": 9_223_372_036_854_775_808}],
                    "total": 1,
                },
            },
        )

    client = NewApiClient(
        "https://example.com",
        "pat",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NewApiError, match="无效 ID"):
            await client.list_all_user_ids()
    finally:
        await client.close()
