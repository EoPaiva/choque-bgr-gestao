from __future__ import annotations

from typing import TYPE_CHECKING

import discord


async def sync_member_status_roles(
    bot: ChoqueBot,
    guild: discord.Guild,
    target: discord.Member,
    status: str,
) -> str | None:
    setting_keys = {
        "AWAY": "away_role_id",
        "RESERVE": "reserve_role_id",
        "SUSPENDED": "suspended_role_id",
    }
    configured: dict[str, int] = {}
    for state, key in setting_keys.items():
        value = await bot.services.settings.get(guild.id, key)
        if value:
            configured[state] = int(value)
    service_role_id = await bot.services.settings.get(guild.id, "service_role_id")
    member_role_id = await bot.services.settings.get(guild.id, "member_role_id")
    rank_rows = await bot.services.database.fetchall(
        "SELECT discord_role_id FROM ranks WHERE guild_id=? AND discord_role_id IS NOT NULL",
        (guild.id,),
    )
    rank_role_ids = {int(row["discord_role_id"]) for row in rank_rows}
    managed_status_ids = set(configured.values())
    if service_role_id:
        managed_status_ids.add(int(service_role_id))

    remove_ids = set(managed_status_ids)
    add_ids: set[int] = set()
    if status in configured:
        add_ids.add(configured[status])
    if status == "ACTIVE" and member_role_id:
        add_ids.add(int(member_role_id))
    if status == "DISMISSED":
        remove_ids.update(rank_role_ids)
        if member_role_id:
            remove_ids.add(int(member_role_id))

    to_remove = [role for role in target.roles if role.id in remove_ids and role.id not in add_ids]
    to_add = [guild.get_role(role_id) for role_id in add_ids if not target.get_role(role_id)]
    to_add = [role for role in to_add if role]
    warnings: list[str] = []
    try:
        if to_remove:
            await target.remove_roles(*to_remove, reason=f"Sincronização de status: {status}")
        if to_add:
            await target.add_roles(*to_add, reason=f"Sincronização de status: {status}")
    except (discord.Forbidden, discord.HTTPException):
        await bot.services.audit.record(
            guild.id,
            "MEMBER_STATUS_ROLE_SYNC_FAILED",
            target_id=target.id,
            reason=f"Hierarquia ou permissão insuficiente para o status {status}",
        )
        warnings.append("O status foi salvo, mas o Discord bloqueou a sincronização de cargos.")

    if status == "DISMISSED":
        member = await bot.services.database.fetchone(
            """
            SELECT original_discord_nickname, original_nickname_captured
            FROM members WHERE guild_id=? AND discord_id=?
            """,
            (guild.id, target.id),
        )
        if member and bool(member["original_nickname_captured"]):
            original_nickname = member["original_discord_nickname"]
            try:
                if target.nick != original_nickname:
                    await target.edit(
                        nick=original_nickname,
                        reason="Restauração do apelido anterior ao cadastro",
                    )
                await bot.services.audit.record(
                    guild.id,
                    "MEMBER_NICKNAME_RESTORED",
                    target_id=target.id,
                    before={"had_managed_nickname": target.nick is not None},
                    after={
                        "restored": True,
                        "had_original_guild_nickname": original_nickname is not None,
                    },
                )
            except (discord.Forbidden, discord.HTTPException):
                await bot.services.audit.record(
                    guild.id,
                    "MEMBER_NICKNAME_RESTORE_FAILED",
                    target_id=target.id,
                    reason="Hierarquia ou permissão insuficiente para restaurar o apelido",
                )
                warnings.append(
                    "O Discord bloqueou a restauração do apelido anterior ao cadastro."
                )
        else:
            await bot.services.audit.record(
                guild.id,
                "MEMBER_NICKNAME_RESTORE_SKIPPED",
                target_id=target.id,
                reason="Apelido anterior ao cadastro não estava disponível",
            )
            warnings.append("O apelido original não estava disponível para restauração automática.")
    return " ".join(warnings) or None


async def sync_member_identity(
    bot: ChoqueBot,
    guild: discord.Guild,
    target: discord.Member,
    actor_id: int | None = None,
) -> str | None:
    result = await bot.services.rank_sync.sync_to_member(
        target,
        source="MEMBER_DATA_CHANGE",
        actor_id=actor_id,
    )
    if not result.registered:
        return "O cadastro atualizado não foi localizado."
    return result.warning


async def sync_rank_to_discord(
    bot: ChoqueBot,
    guild: discord.Guild,
    target: discord.Member,
    result: dict[str, object],
    actor_id: int | None = None,
) -> str | None:
    previous_role_id = result.get("from_role_id")
    sync_result = await bot.services.rank_sync.sync_to_member(
        target,
        source="FORMAL_CAREER_ACTION",
        actor_id=actor_id,
        explicit_remove_role_ids={int(previous_role_id)} if previous_role_id else set(),
    )
    if not sync_result.registered:
        return "A patente foi salva, mas o cadastro não foi localizado para sincronização."
    return sync_result.warning


async def sync_registered_member(
    bot: ChoqueBot,
    guild: discord.Guild,
    target: discord.Member,
    actor_id: int | None = None,
) -> str | None:
    result = await bot.services.rank_sync.sync_to_member(
        target,
        source="REGISTRATION_APPROVED",
        actor_id=actor_id,
        ensure_member_role=True,
    )
    if not result.registered:
        return "Cadastro salvo, mas o perfil não foi localizado para sincronização."
    return result.warning


if TYPE_CHECKING:
    from choque.bot import ChoqueBot
