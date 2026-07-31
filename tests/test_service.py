from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace

import pytest

from newapi_gift.client import NewApiUser
from newapi_gift.config import GiftConfig
from newapi_gift.database import GiftDatabase
from newapi_gift.errors import NewApiAmbiguousError, NewApiRejectedError
from newapi_gift.service import GiftService
from tests.conftest import activate_group_security


class FakeClient:
    def __init__(self, users: dict[int, NewApiUser]) -> None:
        self.users = users
        self.admin_user_id = 90001
        self.quota_display_type = "USD"
        self.get_calls: list[int] = []
        self.add_calls: list[tuple[int, int]] = []
        self.add_error: Exception | None = None
        self.add_delay = 0.0
        self.logs: list[dict] = []

    async def list_all_user_ids(self) -> list[int]:
        return sorted(self.users)

    async def healthcheck(self) -> None:
        return None

    async def get_user(self, user_id: int) -> NewApiUser:
        self.get_calls.append(user_id)
        return self.users[user_id]

    async def add_quota(self, user_id: int, value: int) -> None:
        self.add_calls.append((user_id, value))
        if self.add_delay:
            await asyncio.sleep(self.add_delay)
        if self.add_error:
            raise self.add_error

    async def get_manage_logs(
        self,
        *,
        start_timestamp: int,
        end_timestamp: int,
    ) -> list[dict]:
        return self.logs


def user(user_id: int, *, display_name: str = "", role: int = 1, status: int = 1):
    return NewApiUser(
        user_id=user_id,
        username=f"user-{user_id}",
        display_name=display_name,
        role=role,
        status=status,
        created_at=2_000_000_000,
    )


async def initialized_service(
    database: GiftDatabase,
    config: GiftConfig,
    fake: FakeClient,
) -> GiftService:
    service = GiftService(config=config, database=database, client=fake)  # type: ignore[arg-type]
    await service.initialize()
    await activate_group_security(
        database,
        groups=config.enabled_group_ids,
    )
    return service


async def record_join(service: GiftService, *, qq: str, now: int = 1_000) -> None:
    await service.record_join(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id=qq,
        joined_at=now,
    )


def extract_code(message: str) -> str:
    match = re.search(r"NAG-[A-Z2-9]{6}", message)
    assert match
    return match.group(0)


@pytest.mark.asyncio
async def test_full_challenge_and_grant_flow(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({1: user(1)})
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")

    first = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    assert first.code == "challenge_created"
    challenge = extract_code(first.message)

    fake.users[2] = replace(fake.users[2], display_name=f"新人 {challenge}")
    second = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    assert second.code == "granted"
    assert fake.add_calls == [(2, 2_500_000)]

    repeated = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_003,
    )
    assert repeated.code == "already_granted"
    assert fake.add_calls == [(2, 2_500_000)]


@pytest.mark.asyncio
async def test_baseline_and_join_window_are_enforced(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({1: user(1)})
    service = await initialized_service(database, config, fake)
    await record_join(service, qq="20001", now=1_000)

    baseline = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=1,
        now=1_001,
    )
    assert baseline.code == "baseline"

    fake.users[2] = user(2)
    expired = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_000 + 8 * 86_400,
    )
    assert expired.code == "not_eligible"


@pytest.mark.asyncio
async def test_only_enabled_common_users_can_claim(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    service = await initialized_service(database, config, fake)
    await record_join(service, qq="20001")
    fake.users[2] = user(2, role=2)

    admin_user = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    assert admin_user.code == "invalid_user"

    fake.users[2] = user(2, status=2)
    disabled = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    assert disabled.code == "invalid_user"


@pytest.mark.asyncio
async def test_concurrent_verified_claim_submits_quota_once(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    fake.add_delay = 0.05
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")

    first = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    fake.users[2] = replace(
        fake.users[2],
        display_name=extract_code(first.message),
    )

    results = await asyncio.gather(
        *(
            service.handle_claim(
                platform_id="adapter",
                bot_self_id="90001",
                group_id="10001",
                qq_id="20001",
                newapi_user_id=2,
                now=1_002,
            )
            for _ in range(20)
        )
    )
    assert len(fake.add_calls) == 1
    assert sum(result.code == "granted" for result in results) == 1
    assert all(
        result.code in {"granted", "submitting", "reservation_conflict"}
        or result.code == "already_granted"
        for result in results
    )


@pytest.mark.asyncio
async def test_ambiguous_result_is_locked_without_retry(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    fake.add_error = NewApiAmbiguousError("timeout")
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")

    first = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    fake.users[2] = replace(
        fake.users[2],
        display_name=extract_code(first.message),
    )
    uncertain = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    repeated = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_003,
    )
    assert uncertain.code == "uncertain"
    assert repeated.code == "uncertain_existing"
    assert len(fake.add_calls) == 1


@pytest.mark.asyncio
async def test_success_false_is_locked_as_uncertain(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    fake.add_error = NewApiRejectedError("denied")
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")
    first = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    fake.users[2] = replace(
        fake.users[2],
        display_name=extract_code(first.message),
    )
    rejected = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    assert rejected.code == "uncertain"
    conflict = await database.get_redemption_conflict(
        site_key=config.site_key,
        newapi_user_id=2,
        qq_id="20001",
    )
    assert conflict is not None
    assert conflict.status == "uncertain"


@pytest.mark.asyncio
async def test_audit_log_can_resolve_uncertain_record(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    fake.add_error = NewApiAmbiguousError("timeout")
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")
    challenge = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    fake.users[2] = replace(
        fake.users[2],
        display_name=extract_code(challenge.message),
    )
    uncertain = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    fake.logs = [
        {
            "id": 88,
            "request_id": "req-stable-88",
            "user_id": fake.admin_user_id,
            "created_at": 1_003,
            "other": json.dumps(
                {
                    "op": {
                        "action": "user.quota_add",
                        "params": {"target_user_id": 2, "quota": "$5"},
                    },
                    "admin_info": {
                        "admin_id": fake.admin_user_id,
                        "auth_method": "access_token",
                    },
                }
            ),
        }
    ]
    assert await service.reconcile_uncertain() == [uncertain.redemption_id]
    record = await database.get_redemption(uncertain.redemption_id)
    assert record is not None
    assert record.status == "granted"
    assert record.audit_match_id == 88
    assert record.audit_match_request_id == "req-stable-88"


@pytest.mark.asyncio
async def test_audit_log_from_other_admin_does_not_resolve(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({})
    fake.add_error = NewApiAmbiguousError("timeout")
    service = await initialized_service(database, config, fake)
    fake.users[2] = user(2)
    await record_join(service, qq="20001")
    challenge = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )
    fake.users[2] = replace(
        fake.users[2],
        display_name=extract_code(challenge.message),
    )
    uncertain = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_002,
    )
    fake.logs = [
        {
            "id": 89,
            "user_id": 90002,
            "created_at": 1_003,
            "other": json.dumps(
                {
                    "op": {
                        "action": "user.quota_add",
                        "params": {"target_user_id": 2, "quota": "$5"},
                    },
                    "admin_info": {
                        "admin_id": 90002,
                        "auth_method": "access_token",
                    },
                }
            ),
        }
    ]

    assert await service.reconcile_uncertain() == []
    record = await database.get_redemption(uncertain.redemption_id)
    assert record is not None
    assert record.status == "uncertain"


@pytest.mark.asyncio
async def test_account_not_newer_than_baseline_is_rejected(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({1: user(1)})
    service = await initialized_service(database, config, fake)
    assert service.active_site is not None
    fake.users[2] = replace(
        user(2),
        created_at=service.active_site.initialized_at,
    )
    await record_join(service, qq="20001")

    outcome = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10001",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )

    assert outcome.code == "baseline"
    assert fake.get_calls == [2]
    assert fake.add_calls == []
    challenge = await (
        await database.connection.execute(
            "SELECT 1 FROM challenges WHERE qq_id = '20001'"
        )
    ).fetchone()
    assert challenge is None


@pytest.mark.asyncio
async def test_initial_group_member_is_rejected_before_newapi_lookup(
    database: GiftDatabase,
    config: GiftConfig,
) -> None:
    fake = FakeClient({1: user(1), 2: user(2)})
    service = GiftService(
        config=config,
        database=database,
        client=fake,  # type: ignore[arg-type]
    )
    await service.initialize()
    await activate_group_security(
        database,
        groups=config.enabled_group_ids,
        snapshots={
            "10001": ["90001", "20001"],
            "10002": ["90001"],
        },
    )

    outcome = await service.handle_claim(
        platform_id="adapter",
        bot_self_id="90001",
        group_id="10002",
        qq_id="20001",
        newapi_user_id=2,
        now=1_001,
    )

    assert outcome.code == "existing_group_member"
    assert fake.get_calls == []
    assert fake.add_calls == []
