from __future__ import annotations

import json
import sqlite3

import pytest

from choque.audit import AuditService
from choque.config import Branding
from choque.database import Database
from choque.errors import ConflictError
from choque.members import MemberService
from choque.models import RbacProfile
from choque.rbac import PermissionService
from choque.settings import SettingsService
from choque.time_utils import period_bounds

from .conftest import DISCORD_ID, GUILD_ID


@pytest.mark.asyncio
async def test_migration_copies_legacy_and_creates_pre_migration_backup(tmp_path):
    legacy = tmp_path / "oasis_custom_data.db"
    connection = sqlite3.connect(legacy)
    connection.execute("CREATE TABLE legacy_value (id INTEGER PRIMARY KEY, value TEXT)")
    connection.execute("INSERT INTO legacy_value(value) VALUES ('preserved')")
    connection.commit()
    connection.close()

    target = tmp_path / "data" / "choque_bgr.db"
    database = Database(target, legacy)
    await database.open()
    try:
        row = await database.fetchone("SELECT value FROM legacy_value")
        version = await database.fetchone("SELECT MAX(version) AS version FROM schema_migrations")
        assert row["value"] == "preserved"
        assert version["version"] == 22
        assert target.with_suffix(".db.migration-backup").exists()
        assert legacy.exists()
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_migration_nine_preserves_existing_tickets_and_allows_other_subject(tmp_path):
    target = tmp_path / "choque_bgr.db"
    connection = sqlite3.connect(target)
    connection.executescript(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at INTEGER NOT NULL
        );
        INSERT INTO schema_migrations(version, applied_at) VALUES (8, 1);

        CREATE TABLE member_applications (
            id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'PENDING',
            submitted_at INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE ranks (id INTEGER PRIMARY KEY);
            CREATE TABLE members (
                id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                discord_id INTEGER NOT NULL,
                character_id TEXT,
                rank_id INTEGER REFERENCES ranks(id)
            );
        CREATE TABLE authorized_voice_channels (
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            label TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            created_by INTEGER NOT NULL,
            PRIMARY KEY(guild_id, channel_id)
        );
        CREATE TABLE shifts (
            id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            started_at INTEGER NOT NULL,
            ended_at INTEGER
        );
        CREATE TABLE shift_segments (
            id INTEGER PRIMARY KEY,
            shift_id INTEGER NOT NULL,
            started_at INTEGER NOT NULL,
            ended_at INTEGER
        );
        CREATE TABLE service_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            discord_id INTEGER NOT NULL,
            ticket_type TEXT NOT NULL CHECK (
                ticket_type IN ('CANDIDACY','TRANSFER','REPORT')
            ),
            status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
                status IN ('PENDING','IN_REVIEW','APPROVED','REJECTED','CANCELLED','CLOSED')
            ),
            subject_discord_id INTEGER,
            payload_json TEXT NOT NULL,
            submitted_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            claimed_by INTEGER,
            claimed_at INTEGER,
            reviewed_by INTEGER,
            reviewed_at INTEGER,
            review_reason TEXT,
            member_application_id INTEGER REFERENCES member_applications(id) ON DELETE RESTRICT
        );
        CREATE UNIQUE INDEX ux_open_service_ticket
        ON service_tickets(guild_id, discord_id, ticket_type)
        WHERE status IN ('PENDING','IN_REVIEW');
        CREATE INDEX ix_service_tickets_queue
        ON service_tickets(guild_id, ticket_type, status, submitted_at);
        CREATE INDEX ix_service_tickets_requester
        ON service_tickets(guild_id, discord_id, submitted_at DESC);
        INSERT INTO service_tickets(
            guild_id, discord_id, ticket_type, payload_json, submitted_at, updated_at
        ) VALUES (1, 2, 'REPORT', '{"details":"legado"}', 3, 3);
        """
    )
    connection.commit()
    connection.close()

    database = Database(target)
    await database.open()
    try:
        version = await database.fetchone("SELECT MAX(version) AS version FROM schema_migrations")
        preserved = await database.fetchone("SELECT * FROM service_tickets WHERE id=1")
        new_id = await database.execute(
            """
            INSERT INTO service_tickets(
                guild_id, discord_id, ticket_type, payload_json, submitted_at, updated_at
            ) VALUES (?, ?, 'OTHER', ?, ?, ?)
            """,
            (1, 3, '{"subject":"Dúvida","details":"Preciso de ajuda"}', 4, 4),
        )
        assert version["version"] == 22
        assert preserved["ticket_type"] == "REPORT"
        assert json.loads(preserved["payload_json"])["details"] == "legado"
        assert new_id > int(preserved["id"])
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_legacy_config_imports_once_and_converts_ids(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "GUILD_ID": str(GUILD_ID),
                "STAFF_ROLE_ID": "9001",
                "REGISTERED_ROLE_ID_1": "9002",
                "HIERARQUIA": [{"display_name": ": Soldado", "prefix": "[SD]", "role_id": "9003"}],
            }
        ),
        encoding="utf-8",
    )
    database = Database(tmp_path / "db.sqlite")
    await database.open()
    settings = SettingsService(database)
    try:
        assert await settings.import_legacy(config) == GUILD_ID
        assert await settings.import_legacy(config) == GUILD_ID
        assert await settings.get(GUILD_ID, "member_role_id") == 9002
        rank_count = await database.fetchone("SELECT COUNT(*) AS total FROM ranks")
        assert rank_count["total"] == 1
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_rbac_profiles_and_bootstrap(service_bundle):
    settings = service_bundle["settings"]
    permissions = PermissionService(settings)
    await settings.bind_role(GUILD_ID, 81, RbacProfile.COMMAND, DISCORD_ID)
    command_permissions = await permissions.permissions_for(GUILD_ID, [81])
    assert {
        "shift.adjust",
        "member.edit",
        "panel.manage",
        "personnel.manage",
        "punishment.manage",
        "ticket.review",
        "recruitment.review",
    } <= command_permissions
    assert await permissions.permissions_for(GUILD_ID, [], is_owner=True) == {"*"}
    assert await permissions.permissions_for(GUILD_ID, [], is_discord_admin=True) == {"*"}


@pytest.mark.asyncio
async def test_application_approval_creates_active_member(tmp_path):
    database = Database(tmp_path / "db.sqlite")
    await database.open()
    settings = SettingsService(database)
    audit = AuditService(database, settings, Branding())
    members = MemberService(database, audit)
    try:
        await database.execute(
            """
            INSERT INTO ranks(guild_id, name, prefix, level, created_at)
            VALUES (?, 'Soldado', '[SD]', 1, 1)
            """,
            (GUILD_ID,),
        )
        application_id = await members.submit_application(
            GUILD_ID, DISCORD_ID, "MTA_Name", "88", "BGR", "Recrutador"
        )
        member = await members.review_application(
            application_id, 999, True, "Aprovado no recrutamento", "Discord Name"
        )
        assert member["status"] == "ACTIVE"
        assert member["rank_name"] == "Soldado"
        application = await members.get_application(application_id)
        assert application["status"] == "APPROVED"
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_application_decision_is_concurrency_safe_and_result_delivery_is_idempotent(
    service_bundle,
):
    import asyncio

    members = service_bundle["members"]
    database = service_bundle["database"]
    application_id = await members.submit_application(
        GUILD_ID,
        8001,
        "MTA_Concorrente",
        "801",
        "BGR",
        "Recrutador",
    )
    await members.record_application_review_message(application_id, 9101, 9201)

    results = await asyncio.gather(
        members.review_application(
            application_id,
            999,
            False,
            "Primeira decisão",
            "Discord Name",
        ),
        members.review_application(
            application_id,
            1000,
            True,
            "Segunda decisão",
            "Discord Name",
        ),
        return_exceptions=True,
    )
    assert sum(not isinstance(result, Exception) for result in results) == 1
    assert sum(isinstance(result, ConflictError) for result in results) == 1

    reviewed = await members.get_application(application_id)
    await members.mark_application_delivered(
        application_id,
        int(reviewed["reviewed_by"]),
        9301,
        9401,
    )
    await members.mark_application_delivered(
        application_id,
        int(reviewed["reviewed_by"]),
        9301,
        9401,
    )
    delivered = await members.get_application(application_id)
    audits = await database.fetchone(
        """
        SELECT COUNT(*) AS total FROM audit_logs
        WHERE action='MEMBER_APPLICATION_RESULT_DELIVERED' AND target_id=?
        """,
        (8001,),
    )
    assert delivered["delivery_status"] == "DELIVERED"
    assert delivered["review_channel_id"] == 9101
    assert delivered["review_message_id"] == 9201
    assert delivered["result_channel_id"] == 9301
    assert delivered["result_message_id"] == 9401
    assert audits["total"] == 1


def test_timezone_week_starts_on_monday():
    start, end = period_bounds("week", "America/Sao_Paulo")
    from datetime import datetime
    from zoneinfo import ZoneInfo

    local_start = datetime.fromtimestamp(start / 1000, ZoneInfo("America/Sao_Paulo"))
    assert local_start.weekday() == 0
    assert (local_start.hour, local_start.minute, local_start.second) == (0, 0, 0)
    assert end >= start
