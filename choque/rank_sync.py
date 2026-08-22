from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import discord

from .audit import AuditService
from .database import Database
from .settings import SettingsService
from .time_utils import utc_now_ms


@dataclass(slots=True)
class RankSyncResult:
    registered: bool
    discord_id: int
    source: str
    db_changed: bool = False
    event_created: bool = False
    rank_id: int | None = None
    rank_name: str | None = None
    rank_role_id: int | None = None
    expected_nickname: str | None = None
    sync_status: str | None = None
    matched_role_ids: tuple[int, ...] = ()
    warning: str | None = None


@dataclass(slots=True)
class _LockEntry:
    lock: asyncio.Lock
    users: int = 0


def format_member_nickname(prefix: str | None, name: str, character_id: str | None) -> str:
    """Return the single official Discord nickname format: [PAT] NAME [ID]."""
    abbreviation = str(prefix or "").strip().strip("[]").strip()
    member_name = " ".join(str(name).split())
    member_id = str(character_id or "").strip().strip("[]").strip()
    prefix_part = f"[{abbreviation}] " if abbreviation else ""
    suffix_part = f" [{member_id}]" if member_id else ""
    # Discord limits nicknames to 32 characters. Preserve the bracketed
    # structure even for oversized legacy fields, trimming the ID first and
    # the abbreviation only when that is mathematically unavoidable.
    while len(prefix_part) + len(suffix_part) > 31:
        if len(member_id) > 1:
            member_id = member_id[:-1]
        elif len(abbreviation) > 1:
            abbreviation = abbreviation[:-1]
            prefix_part = f"[{abbreviation}] "
        else:
            break
        suffix_part = f" [{member_id}]" if member_id else ""
    available = max(1, 32 - len(prefix_part) - len(suffix_part))
    return f"{prefix_part}{member_name[:available].rstrip()}{suffix_part}"[:32]


class RankSyncService:
    """Keeps Discord rank roles, member records and nicknames consistent.

    Discord rank roles are the operational source of truth for reconciliation.
    Formal panel actions update the database first and use ``sync_to_member`` to
    apply that explicit decision to Discord without creating duplicate history.
    """

    def __init__(
        self,
        database: Database,
        settings: SettingsService,
        audit: AuditService,
        *,
        clock: Callable[[], int] = utc_now_ms,
    ) -> None:
        self.database = database
        self.settings = settings
        self.audit = audit
        self.clock = clock
        self._locks_guard = asyncio.Lock()
        self._locks: dict[tuple[int, int], _LockEntry] = {}

    @property
    def active_lock_count(self) -> int:
        return len(self._locks)

    @asynccontextmanager
    async def _member_lock(self, guild_id: int, discord_id: int) -> AsyncIterator[None]:
        key = (guild_id, discord_id)
        async with self._locks_guard:
            entry = self._locks.setdefault(key, _LockEntry(asyncio.Lock()))
            entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            async with self._locks_guard:
                entry.users -= 1
                if entry.users == 0 and not entry.lock.locked():
                    self._locks.pop(key, None)

    async def rank_role_ids(self, guild_id: int) -> set[int]:
        rows = await self.database.fetchall(
            """
            SELECT discord_role_id FROM ranks
            WHERE guild_id=? AND active=1 AND discord_role_id IS NOT NULL
            """,
            (guild_id,),
        )
        return {int(row["discord_role_id"]) for row in rows}

    async def role_change_is_relevant(
        self, guild_id: int, before_role_ids: set[int], after_role_ids: set[int]
    ) -> bool:
        changed = before_role_ids.symmetric_difference(after_role_ids)
        return bool(changed.intersection(await self.rank_role_ids(guild_id)))

    async def registered_discord_ids(self, guild_id: int) -> list[int]:
        rows = await self.database.fetchall(
            "SELECT discord_id FROM members WHERE guild_id=? ORDER BY id",
            (guild_id,),
        )
        return [int(row["discord_id"]) for row in rows]

    async def resolve_rank(self, guild_id: int, role_ids: set[int]):
        if not role_ids:
            return None, []
        placeholders = ",".join("?" for _ in role_ids)
        rows = await self.database.fetchall(
            f"""
            SELECT id, name, prefix, level, discord_role_id
            FROM ranks
            WHERE guild_id=? AND active=1 AND discord_role_id IN ({placeholders})
            ORDER BY level DESC, id DESC
            """,
            (guild_id, *sorted(role_ids)),
        )
        return (rows[0] if rows else None), rows

    async def initial_rank_id(self, guild_id: int, role_ids: set[int]) -> int | None:
        selected, _ = await self.resolve_rank(guild_id, role_ids)
        if selected:
            return int(selected["id"])
        lowest = await self.database.fetchone(
            "SELECT id FROM ranks WHERE guild_id=? AND active=1 ORDER BY level, id LIMIT 1",
            (guild_id,),
        )
        return int(lowest["id"]) if lowest else None

    async def sync_from_discord(
        self,
        guild_id: int,
        discord_id: int,
        role_ids: set[int],
        current_nickname: str | None,
        *,
        source: str,
        actor_id: int | None = None,
    ) -> RankSyncResult:
        async with self._member_lock(guild_id, discord_id):
            return await self._sync_from_discord_unlocked(
                guild_id,
                discord_id,
                role_ids,
                current_nickname,
                source=source,
                actor_id=actor_id,
            )

    async def _sync_from_discord_unlocked(
        self,
        guild_id: int,
        discord_id: int,
        role_ids: set[int],
        current_nickname: str | None,
        *,
        source: str,
        actor_id: int | None,
    ) -> RankSyncResult:
        missing_policy = str(
            await self.settings.get(guild_id, "missing_rank_role_policy", "KEEP_LAST")
        ).upper()
        now = self.clock()
        async with self.database.transaction() as connection:
            cursor = await connection.execute(
                """
                SELECT m.*, r.name AS current_rank_name, r.prefix AS current_rank_prefix,
                       r.level AS current_rank_level, r.discord_role_id AS current_rank_role_id
                FROM members m LEFT JOIN ranks r ON r.id=m.rank_id
                WHERE m.guild_id=? AND m.discord_id=?
                """,
                (guild_id, discord_id),
            )
            member = await cursor.fetchone()
            if not member:
                return RankSyncResult(False, discord_id, source)

            cursor = await connection.execute(
                """
                SELECT id, name, prefix, level, discord_role_id FROM ranks
                WHERE guild_id=? AND active=1 AND discord_role_id IS NOT NULL
                ORDER BY level DESC, id DESC
                """,
                (guild_id,),
            )
            configured = await cursor.fetchall()
            matched = [row for row in configured if int(row["discord_role_id"]) in role_ids]
            selected = matched[0] if matched else None
            old_rank_id = int(member["rank_id"]) if member["rank_id"] is not None else None
            old_level = (
                int(member["current_rank_level"])
                if member["current_rank_level"] is not None
                else None
            )
            old_status = str(member["rank_sync_status"])

            if selected:
                new_rank_id = int(selected["id"])
                new_level = int(selected["level"])
                rank_name = str(selected["name"])
                rank_prefix = str(selected["prefix"] or "")
                rank_role_id = int(selected["discord_role_id"])
                sync_status = "MULTIPLE_RANKS" if len(matched) > 1 else "SYNCED"
            elif missing_policy == "MARK_UNSYNCED":
                new_rank_id = None
                new_level = None
                rank_name = None
                rank_prefix = ""
                rank_role_id = None
                sync_status = "MISSING_ROLE"
            else:
                new_rank_id = old_rank_id
                new_level = old_level
                rank_name = (
                    str(member["current_rank_name"])
                    if member["current_rank_name"] is not None
                    else None
                )
                rank_prefix = str(member["current_rank_prefix"] or "")
                rank_role_id = (
                    int(member["current_rank_role_id"])
                    if member["current_rank_role_id"] is not None
                    else None
                )
                sync_status = "MISSING_ROLE"

            expected_nickname = format_member_nickname(
                rank_prefix,
                str(member["mta_nick"]),
                str(member["character_id"] or ""),
            )
            db_changed = old_rank_id != new_rank_id or old_status != sync_status
            event_created = db_changed
            await connection.execute(
                """
                UPDATE members
                SET rank_id=?, rank_sync_status=?, rank_sync_checked_at=?, updated_at=?
                WHERE id=?
                """,
                (new_rank_id, sync_status, now, now, member["id"]),
            )

            if event_created:
                if old_rank_id != new_rank_id:
                    if old_level is not None and new_level is not None:
                        event_type = "PROMOTION" if new_level > old_level else "DEMOTION"
                    else:
                        event_type = "SYNC"
                elif sync_status == "MULTIPLE_RANKS":
                    event_type = "INCONSISTENCY"
                elif sync_status == "MISSING_ROLE":
                    event_type = "MISSING_ROLE"
                else:
                    event_type = "SYNC"
                matched_ids = [int(row["discord_role_id"]) for row in matched]
                await connection.execute(
                    """
                    INSERT INTO rank_sync_events(
                        guild_id, member_id, discord_id, event_type, source,
                        from_rank_id, to_rank_id, actor_id, role_ids_json,
                        previous_nickname, expected_nickname, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        guild_id,
                        member["id"],
                        discord_id,
                        event_type,
                        source,
                        old_rank_id,
                        new_rank_id,
                        actor_id,
                        json.dumps(matched_ids),
                        current_nickname,
                        expected_nickname,
                        now,
                    ),
                )
                action = {
                    "MULTIPLE_RANKS": "RANK_ROLE_INCONSISTENCY",
                    "MISSING_ROLE": "RANK_ROLE_MISSING",
                }.get(sync_status, "RANK_SYNCED_FROM_DISCORD")
                await self.audit.record(
                    guild_id,
                    action,
                    actor_id=actor_id,
                    target_id=discord_id,
                    before={"rank_id": old_rank_id, "sync_status": old_status},
                    after={
                        "rank_id": new_rank_id,
                        "rank_name": rank_name,
                        "sync_status": sync_status,
                        "role_ids": matched_ids,
                        "source": source,
                    },
                    reason="Sincronização automática de patente pelo estado final dos cargos",
                    connection=connection,
                )

        return RankSyncResult(
            True,
            discord_id,
            source,
            db_changed=db_changed,
            event_created=event_created,
            rank_id=new_rank_id,
            rank_name=rank_name,
            rank_role_id=rank_role_id,
            expected_nickname=expected_nickname,
            sync_status=sync_status,
            matched_role_ids=tuple(int(row["discord_role_id"]) for row in matched),
        )

    async def sync_from_member(
        self,
        target: discord.Member,
        *,
        source: str,
        actor_id: int | None = None,
    ) -> RankSyncResult:
        guild_id = target.guild.id
        async with self._member_lock(guild_id, target.id):
            result = await self._sync_from_discord_unlocked(
                guild_id,
                target.id,
                {int(role.id) for role in target.roles},
                target.nick,
                source=source,
                actor_id=actor_id,
            )
            if not result.registered:
                return result
            auto_remove = bool(
                await self.settings.get(guild_id, "auto_remove_old_rank_roles", False)
            )
            remove_ids = (
                set(result.matched_role_ids) - {result.rank_role_id}
                if auto_remove and result.rank_role_id
                else set()
            )
            warnings = await self._apply_discord_state(
                target,
                result,
                remove_role_ids=remove_ids,
                add_role_ids=set(),
                reason=f"Sincronização de patente ({source})",
                actor_id=actor_id,
            )
            result.warning = " ".join(warnings) or None
            return result

    async def sync_to_member(
        self,
        target: discord.Member,
        *,
        source: str,
        actor_id: int | None = None,
        explicit_remove_role_ids: set[int] | None = None,
        ensure_member_role: bool = False,
    ) -> RankSyncResult:
        guild_id = target.guild.id
        async with self._member_lock(guild_id, target.id):
            member = await self.database.fetchone(
                """
                SELECT m.*, r.name AS rank_name, r.prefix AS rank_prefix,
                       r.discord_role_id AS rank_role_id
                FROM members m LEFT JOIN ranks r ON r.id=m.rank_id
                WHERE m.guild_id=? AND m.discord_id=?
                """,
                (guild_id, target.id),
            )
            if not member:
                return RankSyncResult(False, target.id, source)
            rank_role_id = (
                int(member["rank_role_id"]) if member["rank_role_id"] is not None else None
            )
            result = RankSyncResult(
                True,
                target.id,
                source,
                rank_id=int(member["rank_id"]) if member["rank_id"] is not None else None,
                rank_name=str(member["rank_name"]) if member["rank_name"] else None,
                rank_role_id=rank_role_id,
                expected_nickname=format_member_nickname(
                    str(member["rank_prefix"] or ""),
                    str(member["mta_nick"]),
                    str(member["character_id"] or ""),
                ),
                sync_status=str(member["rank_sync_status"]),
            )
            remove_ids = set(explicit_remove_role_ids or ())
            auto_remove = bool(
                await self.settings.get(guild_id, "auto_remove_old_rank_roles", False)
            )
            if auto_remove:
                remove_ids.update(await self.rank_role_ids(guild_id))
            if rank_role_id:
                remove_ids.discard(rank_role_id)
            add_ids = {rank_role_id} if rank_role_id else set()
            if ensure_member_role:
                member_role_id = await self.settings.get(guild_id, "member_role_id")
                if member_role_id:
                    add_ids.add(int(member_role_id))
            warnings = await self._apply_discord_state(
                target,
                result,
                remove_role_ids=remove_ids,
                add_role_ids=add_ids,
                reason=f"Aplicação da patente registrada ({source})",
                actor_id=actor_id,
            )
            result.warning = " ".join(warnings) or None
            return result

    async def _apply_discord_state(
        self,
        target: discord.Member,
        result: RankSyncResult,
        *,
        remove_role_ids: set[int],
        add_role_ids: set[int],
        reason: str,
        actor_id: int | None,
    ) -> list[str]:
        warnings: list[str] = []
        current_ids = {int(role.id) for role in target.roles}
        remove_roles = [role for role in target.roles if int(role.id) in remove_role_ids]
        add_roles = [
            role
            for role_id in sorted(add_role_ids - current_ids)
            if (role := target.guild.get_role(role_id)) is not None
        ]
        missing_ids = add_role_ids - current_ids - {int(role.id) for role in add_roles}
        if missing_ids:
            await self.audit.record(
                target.guild.id,
                "ROLE_HIERARCHY_ERROR",
                actor_id=actor_id,
                target_id=target.id,
                after={"missing_role_ids": sorted(missing_ids), "source": result.source},
                reason="Cargo de patente configurado não existe mais no servidor",
            )
            warnings.append("Um cargo configurado não existe mais no servidor.")
        try:
            if remove_roles:
                await target.remove_roles(*remove_roles, reason=reason)
            if add_roles:
                await target.add_roles(*add_roles, reason=reason)
        except (discord.Forbidden, discord.HTTPException) as exc:
            await self.audit.record(
                target.guild.id,
                "ROLE_HIERARCHY_ERROR",
                actor_id=actor_id,
                target_id=target.id,
                after={
                    "add_role_ids": sorted(add_role_ids),
                    "remove_role_ids": sorted(remove_role_ids),
                    "source": result.source,
                },
                reason=str(exc)[:500],
            )
            warnings.append("O Discord bloqueou a sincronização dos cargos por hierarquia.")

        enforce_nickname = bool(
            await self.settings.get(target.guild.id, "enforce_member_nickname", True)
        )
        if enforce_nickname and target.nick != result.expected_nickname:
            try:
                await target.edit(nick=result.expected_nickname, reason=reason)
            except (discord.Forbidden, discord.HTTPException) as exc:
                await self.audit.record(
                    target.guild.id,
                    "NICKNAME_PERMISSION_ERROR",
                    actor_id=actor_id,
                    target_id=target.id,
                    before={"nickname": target.nick},
                    after={"nickname": result.expected_nickname, "source": result.source},
                    reason=str(exc)[:500],
                )
                warnings.append("O Discord bloqueou a correção do apelido por hierarquia.")
        return warnings
