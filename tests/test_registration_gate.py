from __future__ import annotations

import asyncio
import json

import pytest

from choque.errors import ConflictError
from choque.models import MemberStatus

from .conftest import DISCORD_ID, GUILD_ID
from .test_identity_sync import FakeGuild, FakeMember, FakeRole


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
    outbox = await database.fetchall(
        "SELECT payload_json FROM web_action_outbox WHERE target_discord_id=9003"
    )
    assert len(outbox) == 1
    payload = json.loads(outbox[0]["payload_json"])
    assert payload == {"source": "REGISTRATION", "flow": "PORTARIA_DIGITAL"}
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
async def test_registration_review_notification_and_archive_are_persisted(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    pending = await gate.submit(
        GUILD_ID,
        9_033,
        mta_nick="Fila Portaria",
        bgr_id="9033",
    )

    notifications = await gate.pending_review_notifications(GUILD_ID)
    assert [int(row["id"]) for row in notifications] == [int(pending["id"])]
    await gate.record_review_notification(int(pending["id"]), 71, 72)

    approved = await gate.approve_new_member(
        int(pending["id"]),
        reviewer_id=DISCORD_ID,
        reason="Identidade conferida",
        discord_nick="Nome anterior",
    )
    results = await gate.undelivered_review_results(GUILD_ID)
    assert [int(row["id"]) for row in results] == [int(approved["id"])]
    assert int(results[0]["review_channel_id"]) == 71
    assert int(results[0]["review_message_id"]) == 72

    await gate.mark_review_result_delivered(
        int(approved["id"]),
        actor_id=DISCORD_ID,
        channel_id=81,
        message_id=82,
    )
    delivered = await gate.get(int(approved["id"]))
    assert delivered["delivery_status"] == "DELIVERED"
    assert int(delivered["result_channel_id"]) == 81
    assert int(delivered["result_message_id"]) == 82
    assert await gate.undelivered_review_results(GUILD_ID) == []


@pytest.mark.asyncio
async def test_approved_registration_projects_existing_functional_role(service_bundle):
    gate = service_bundle["registration_gate"]
    settings = service_bundle["settings"]
    database = service_bundle["database"]
    rank_sync = service_bundle["rank_sync"]
    await settings.set(GUILD_ID, "registration_gate_enabled", True, DISCORD_ID)
    await service_bundle["permissions"].ensure_defaults(GUILD_ID)
    instructor_profile = await database.fetchone(
        "SELECT id FROM access_profiles WHERE guild_id=? AND code='INSTRUTOR'",
        (GUILD_ID,),
    )
    assert instructor_profile is not None
    rank_role = FakeRole(81_001, "Recruta")
    functional_role = FakeRole(81_002, "Monitor de instrução")
    rank_id = await database.execute(
        """
        INSERT INTO ranks(
            guild_id, name, prefix, level, discord_role_id,
            rbac_profile, created_at
        ) VALUES (?, 'Recruta', '[REC]', 1, ?, 'RECRUTA', 1)
        """,
        (GUILD_ID, rank_role.id),
    )
    position_id = await database.execute(
        """
        INSERT INTO functional_positions(
            guild_id, code, name, priority, access_profile_id,
            is_primary_candidate, enabled, created_at, updated_at
        ) VALUES (?, 'TRAINING_MONITOR', 'Monitor de instrução', 500, ?, 1, 1, 1, 1)
        """,
        (GUILD_ID, instructor_profile["id"]),
    )
    await database.execute(
        """
        INSERT INTO discord_role_mappings(
            guild_id, discord_role_id, mapping_type, internal_code,
            display_name, priority, position_id, access_profile_id,
            is_primary_position_candidate, enabled, created_at, updated_at
        ) VALUES (?, ?, 'POSITION', 'TRAINING_MONITOR', 'Monitor de instrução',
                  500, ?, ?, 1, 1, 1, 1)
        """,
        (GUILD_ID, functional_role.id, position_id, instructor_profile["id"]),
    )
    pending = await gate.submit(
        GUILD_ID,
        9_020,
        mta_nick="Novo_Funcional",
        bgr_id="9020",
    )
    approved = await gate.approve_new_member(
        int(pending["id"]),
        reviewer_id=DISCORD_ID,
        reason="Identidade conferida na Portaria",
        discord_nick="Novo Funcional",
    )
    member_id = int(approved["member_id"])
    await database.execute(
        """
        UPDATE members
        SET unit='CHOQUE', notes='Dado administrativo preservado'
        WHERE id=?
        """,
        (member_id,),
    )
    before = await database.fetchone(
        """
        SELECT mta_nick, character_id, discord_nick, unit, notes, joined_at, status
        FROM members WHERE id=?
        """,
        (member_id,),
    )
    guild = FakeGuild([rank_role, functional_role])
    discord_member = FakeMember(
        guild,
        9_020,
        [functional_role],
        nick="Nome anterior",
    )

    result = await rank_sync.sync_to_member(
        discord_member,
        source="REGISTRATION_APPROVAL",
        actor_id=DISCORD_ID,
    )
    after = await database.fetchone(
        """
        SELECT mta_nick, character_id, discord_nick, unit, notes, joined_at, status
        FROM members WHERE id=?
        """,
        (member_id,),
    )
    projection = await database.fetchone(
        """
        SELECT fp.code, mp.source_role_id
        FROM member_positions mp
        JOIN functional_positions fp ON fp.id=mp.position_id
        WHERE mp.member_id=?
        """,
        (member_id,),
    )

    assert rank_id == result.rank_id
    assert {role.id for role in discord_member.roles} == {
        rank_role.id,
        functional_role.id,
    }
    assert result.primary_position_code == "TRAINING_MONITOR"
    assert result.access_profile == "INSTRUTOR"
    assert projection is not None
    assert (projection["code"], projection["source_role_id"]) == (
        "TRAINING_MONITOR",
        functional_role.id,
    )
    assert dict(after) == dict(before)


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
