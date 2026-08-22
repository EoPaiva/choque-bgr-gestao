from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cogs.registration_gate_system import RegistrationGateSystem


class FakeSettings:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    async def get(self, _guild_id: int, key: str, default=None):
        return self.values.get(key, default)


def fake_member(
    *,
    member_id: int = 10,
    owner_id: int = 999,
    bot: bool = False,
    role_ids: tuple[int, ...] = (),
    manage_roles: bool = True,
):
    roles = [SimpleNamespace(id=role_id) for role_id in role_ids]
    bot_member = SimpleNamespace(guild_permissions=SimpleNamespace(manage_roles=manage_roles))
    guild = SimpleNamespace(id=123, owner_id=owner_id, me=bot_member)
    return SimpleNamespace(id=member_id, bot=bot, guild=guild, roles=roles)


@pytest.mark.asyncio
async def test_registration_gate_protects_owner_bots_and_explicit_bypass() -> None:
    system = object.__new__(RegistrationGateSystem)
    system.services = SimpleNamespace(
        settings=FakeSettings(
            {
                "registration_bypass_user_ids": [20],
                "registration_bypass_role_ids": [30],
            }
        )
    )
    assert await system._protected(fake_member(member_id=999, owner_id=999))
    assert await system._protected(fake_member(bot=True))
    assert await system._protected(fake_member(member_id=20))
    assert await system._protected(fake_member(role_ids=(30,)))
    assert not await system._protected(fake_member(member_id=21))


@pytest.mark.asyncio
async def test_registration_gate_persists_sync_failure_without_manage_roles() -> None:
    gate = SimpleNamespace(
        status=AsyncMock(),
        mark_sync=AsyncMock(),
        record_finding=AsyncMock(),
    )
    system = object.__new__(RegistrationGateSystem)
    system.services = SimpleNamespace(
        settings=FakeSettings(
            {
                "registration_gate_enabled": True,
                "registration_bypass_user_ids": [],
                "registration_bypass_role_ids": [],
            }
        ),
        registration_gate=gate,
    )
    system._locks = {}
    member = fake_member(manage_roles=False)
    record = {"id": 77, "status": "REGISTERED", "member_id": 1}

    assert not await system.sync_member_access(member, record)
    gate.mark_sync.assert_awaited_once()
    assert gate.mark_sync.await_args.kwargs["success"] is False
    gate.record_finding.assert_awaited_once()
    assert gate.record_finding.await_args.args[1] == "BOT_PERMISSION_ERROR"
    assert system._locks == {}
