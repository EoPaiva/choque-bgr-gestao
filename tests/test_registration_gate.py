from __future__ import annotations

import asyncio

import pytest

from choque.errors import ConflictError
from choque.models import MemberStatus

from .conftest import DISCORD_ID, GUILD_ID


@pytest.mark.asyncio
async def test_registration_gate_reconciles_active_member(service_bundle):
    gate = service_bundle["registration_gate"]
    record = await gate.reconcile_identity(GUILD_ID, DISCORD_ID, source="REJOIN")
    assert record["status"] == "REGISTERED"
    assert record["access_tier"] == "MEMBER"
    assert record["member_id"] is not None
    assert record["sync_status"] == "PENDING"


@pytest.mark.asyncio
async def test_registration_gate_does_not_reactivate_inactive_member(service_bundle):
    gate = service_bundle["registration_gate"]
    members = service_bundle["members"]
    await members.change_status(
        GUILD_ID,
        DISCORD_ID,
        MemberStatus.DISMISSED,
        DISCORD_ID,
        "Teste de ex-membro",
    )
    record = await gate.reconcile_identity(GUILD_ID, DISCORD_ID, source="REJOIN")
    assert record["status"] == "BLOCKED"
    assert record["access_tier"] == "REGISTERED_VISITOR"


@pytest.mark.asyncio
async def test_registration_gate_unknown_visitor_waits_for_human_review(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)

    first = await gate.submit(
        GUILD_ID,
        9001,
        mta_nick="Visitante",
        bgr_id="9001",
        idempotency_key="same-submit",
    )
    second = await gate.submit(
        GUILD_ID,
        9001,
        mta_nick="Visitante",
        bgr_id="9001",
        idempotency_key="same-submit",
    )

    assert first["id"] == second["id"]
    assert first["status"] == "PENDING"
    assert first["access_tier"] == "REGISTERED_VISITOR"
    total = await database.fetchone(
        "SELECT COUNT(*) AS total FROM registration_gate_records WHERE discord_id=9001"
    )
    assert int(total["total"]) == 1


@pytest.mark.asyncio
async def test_registration_gate_concurrent_double_submit_is_idempotent(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    rows = await asyncio.gather(
        *(
            gate.submit(
                GUILD_ID,
                9010,
                mta_nick="Concorrente",
                bgr_id="9010",
                idempotency_key="concurrent-submit",
            )
            for _ in range(2)
        )
    )
    assert rows[0]["id"] == rows[1]["id"]
    total = await database.fetchone(
        "SELECT COUNT(*) AS total FROM registration_gate_records WHERE discord_id=9010"
    )
    assert int(total["total"]) == 1


@pytest.mark.asyncio
async def test_registration_gate_duplicate_bgr_requires_review(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    record = await gate.submit(
        GUILD_ID,
        9002,
        mta_nick="Outro",
        bgr_id="77",
    )
    assert record["status"] == "REQUIRES_REVIEW"
    assert record["conflict_code"] == "BGR_ID_ALREADY_LINKED"
    assert record["conflict_member_id"] is not None


@pytest.mark.asyncio
async def test_registration_gate_completes_identity_for_preinserted_member(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    await database.execute(
        "UPDATE members SET character_id=NULL WHERE guild_id=? AND discord_id=?",
        (GUILD_ID, DISCORD_ID),
    )
    intent = await gate.registration_intent(GUILD_ID, DISCORD_ID)
    assert intent["mode"] == "FORM"
    record = await gate.submit(
        GUILD_ID,
        DISCORD_ID,
        mta_nick="Identidade Confirmada",
        bgr_id="7007",
    )
    assert record["status"] == "REGISTERED"
    member = await database.fetchone(
        "SELECT * FROM members WHERE guild_id=? AND discord_id=?",
        (GUILD_ID, DISCORD_ID),
    )
    assert member["mta_nick"] == "Identidade Confirmada"
    assert member["character_id"] == "7007"


@pytest.mark.asyncio
async def test_registration_gate_links_existing_profile_only_after_human_decision(
    service_bundle,
):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    pending = await gate.submit(
        GUILD_ID,
        9011,
        mta_nick="Choque User",
        bgr_id="77",
    )
    assert pending["status"] == "REQUIRES_REVIEW"

    linked = await gate.link_existing_member(
        int(pending["id"]),
        member_id=int(pending["conflict_member_id"]),
        reviewer_id=DISCORD_ID,
        reason="Conta Discord substituída após conferência",
    )
    assert linked["status"] == "REGISTERED"
    assert linked["discord_id"] == 9011
    member = await database.fetchone(
        "SELECT * FROM members WHERE guild_id=? AND id=?",
        (GUILD_ID, pending["conflict_member_id"]),
    )
    assert member["discord_id"] == 9011
    previous_account = await gate.status(GUILD_ID, DISCORD_ID)
    assert previous_account["status"] == "BLOCKED"
    assert previous_account["sync_status"] == "PENDING"


@pytest.mark.asyncio
async def test_registration_gate_approval_is_atomic_and_enqueues_sync(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    pending = await gate.submit(
        GUILD_ID,
        9003,
        mta_nick="Novo_Recruta",
        bgr_id="9003",
    )

    approved = await gate.approve_new_member(
        int(pending["id"]),
        reviewer_id=DISCORD_ID,
        reason="Aprovação de teste",
        discord_nick="Novo Recruta",
    )
    assert approved["status"] == "REGISTERED"
    assert approved["sync_status"] == "PENDING"
    member = await database.fetchone(
        "SELECT * FROM members WHERE guild_id=? AND discord_id=9003", (GUILD_ID,)
    )
    assert member is not None
    outbox = await database.fetchone(
        "SELECT COUNT(*) AS total FROM web_action_outbox WHERE target_discord_id=9003"
    )
    assert int(outbox["total"]) == 1
    checklist = await database.fetchone(
        "SELECT * FROM recruit_onboarding_checklists WHERE member_id=?", (member["id"],)
    )
    assert checklist["registration_status"] == "COMPLETED"

    with pytest.raises(ConflictError):
        await gate.approve_new_member(
            int(pending["id"]),
            reviewer_id=DISCORD_ID,
            reason="Duplicada",
            discord_nick="Novo Recruta",
        )


@pytest.mark.asyncio
async def test_registration_gate_classification_snapshot_and_counts(service_bundle):
    gate = service_bundle["registration_gate"]
    await gate.classify_resource(
        GUILD_ID,
        resource_type="CHANNEL",
        resource_id=100,
        internal_key="registration.panel",
        access_class="ONBOARDING_VISIBLE",
        actor_id=DISCORD_ID,
    )
    rows = await gate.classifications(GUILD_ID)
    assert [(row["internal_key"], row["access_class"]) for row in rows] == [
        ("registration.panel", "ONBOARDING_VISIBLE")
    ]
    operation_id = await gate.store_permission_snapshot(
        GUILD_ID,
        {"channels": {"100": {"view_channel": True}}},
        actor_id=DISCORD_ID,
    )
    assert operation_id
    counts = await gate.counts(GUILD_ID)
    assert counts["MEMBERS_WITHOUT_ID"] == 0
