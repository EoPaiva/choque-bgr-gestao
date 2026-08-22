from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast

import discord
from discord.ext import commands, tasks

from choque.registration_gate import ACCESS_CLASSES

LOGGER = logging.getLogger(__name__)


class RegistrationGateSystem(commands.Cog):
    """Adapter Discord da Portaria Digital.

    A fonte de verdade vive em RegistrationGateService. Este cog aplica apenas
    os cargos gerenciados explicitamente e nunca limpa cargos arbitrários.
    """

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = cast("ChoqueBot", bot)
        self.services = self.bot.services
        self._locks: dict[tuple[int, int], asyncio.Lock] = {}
        self._startup_done: set[int] = set()
        if not self.bot.check_mode:
            self.retry_pending_sync.start()

    async def cog_unload(self) -> None:
        if self.retry_pending_sync.is_running():
            self.retry_pending_sync.cancel()

    async def _protected(self, member: discord.Member) -> bool:
        if member.bot or member.id == member.guild.owner_id:
            return True
        bypass_users = {
            int(value)
            for value in await self.services.settings.get(
                member.guild.id, "registration_bypass_user_ids", []
            )
        }
        if member.id in bypass_users:
            return True
        bypass_roles = {
            int(value)
            for value in await self.services.settings.get(
                member.guild.id, "registration_bypass_role_ids", []
            )
        }
        return any(role.id in bypass_roles for role in member.roles)

    async def _role(self, guild: discord.Guild, setting_key: str) -> discord.Role | None:
        role_id = await self.services.settings.get(guild.id, setting_key)
        return guild.get_role(int(role_id)) if role_id else None

    async def _expected_role_state(
        self, member: discord.Member, record
    ) -> tuple[set[int], set[int]]:
        unregistered = await self._role(member.guild, "unregistered_role_id")
        candidate = await self._role(member.guild, "candidate_role_id")
        add_ids: set[int] = set()
        remove_ids: set[int] = set()
        if record["status"] == "REGISTERED":
            if unregistered:
                remove_ids.add(unregistered.id)
            if record["access_tier"] == "CANDIDATE" and candidate:
                add_ids.add(candidate.id)
            elif candidate:
                remove_ids.add(candidate.id)
        elif unregistered:
            add_ids.add(unregistered.id)
            if candidate:
                remove_ids.add(candidate.id)
        return add_ids, remove_ids

    async def sync_member_access(
        self,
        member: discord.Member,
        record=None,
        *,
        actor_id: int | None = None,
    ) -> bool:
        if await self._protected(member):
            return True
        if not await self.services.settings.get(
            member.guild.id, "registration_gate_enabled", False
        ):
            return True
        if record is None:
            record = await self.services.registration_gate.status(member.guild.id, member.id)
        if record is None:
            record = await self.services.registration_gate.reconcile_identity(
                member.guild.id, member.id
            )

        key = (member.guild.id, member.id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        success = False
        async with lock:
            try:
                bot_member = member.guild.me
                if not bot_member or not bot_member.guild_permissions.manage_roles:
                    raise PermissionError("O bot não possui Manage Roles.")
                add_ids, remove_ids = await self._expected_role_state(member, record)
                if record["status"] == "REGISTERED" and record["member_id"]:
                    result = await self.services.rank_sync.sync_to_member(
                        member,
                        source="REGISTRATION_GATE",
                        actor_id=actor_id,
                        ensure_member_role=True,
                        explicit_remove_role_ids=remove_ids,
                    )
                    if not result.registered:
                        raise RuntimeError("Perfil de membro não localizado durante o sync.")
                    if result.warning:
                        raise RuntimeError(result.warning)
                else:
                    if record["status"] == "BLOCKED" and record["member_id"]:
                        member_role = await self._role(member.guild, "member_role_id")
                        rank_rows = await self.services.database.fetchall(
                            """
                            SELECT discord_role_id FROM ranks
                            WHERE guild_id=? AND discord_role_id IS NOT NULL
                            """,
                            (member.guild.id,),
                        )
                        if member_role:
                            remove_ids.add(member_role.id)
                        remove_ids.update(int(row["discord_role_id"]) for row in rank_rows)
                    to_remove = [
                        role
                        for role in member.roles
                        if role.id in remove_ids and role.id not in add_ids
                    ]
                    to_add = [
                        role
                        for role_id in add_ids
                        if not member.get_role(role_id)
                        and (role := member.guild.get_role(role_id)) is not None
                    ]
                    if to_remove:
                        await member.remove_roles(
                            *to_remove, reason="Portaria Digital • revogação de acesso"
                        )
                    if to_add:
                        await member.add_roles(*to_add, reason="Portaria Digital • acesso")
                await self.services.registration_gate.mark_sync(
                    int(record["id"]), success=True, actor_id=actor_id
                )
                success = True
            except (discord.Forbidden, discord.HTTPException, PermissionError, RuntimeError) as exc:
                LOGGER.warning(
                    "Falha ao sincronizar Portaria para %s/%s: %s",
                    member.guild.id,
                    member.id,
                    exc,
                )
                await self.services.registration_gate.mark_sync(
                    int(record["id"]), success=False, actor_id=actor_id, error=str(exc)
                )
                await self.services.registration_gate.record_finding(
                    member.guild.id,
                    "BOT_PERMISSION_ERROR"
                    if isinstance(exc, discord.Forbidden | PermissionError)
                    else "SYNC_FAILURE",
                    fingerprint=f"registration-sync:{member.guild.id}:{member.id}",
                    discord_id=member.id,
                    evidence={"error": str(exc), "registration_id": int(record["id"])},
                )
        self._locks.pop(key, None)
        return success

    async def reconcile_member(
        self,
        member: discord.Member,
        *,
        source: str = "SYSTEM_RECONCILIATION",
        actor_id: int | None = None,
    ):
        if await self._protected(member):
            return None
        record = await self.services.registration_gate.reconcile_identity(
            member.guild.id,
            member.id,
            source=source,
            actor_id=actor_id,
        )
        await self.sync_member_access(member, record, actor_id=actor_id)
        return record

    async def validate_access(self, guild: discord.Guild) -> dict[str, object]:
        unregistered = await self._role(guild, "unregistered_role_id")
        if unregistered is None:
            return {"protected": 0, "onboarding": 0, "leaks": [], "unclassified": []}
        classifications = await self.services.registration_gate.classifications(guild.id)
        by_resource = {
            (str(row["resource_type"]), int(row["resource_id"])): str(row["access_class"])
            for row in classifications
        }
        leaks: list[int] = []
        unclassified: list[int] = []
        protected = 0
        onboarding = 0
        for channel in guild.channels:
            resource_type = "CATEGORY" if isinstance(channel, discord.CategoryChannel) else "CHANNEL"
            access_class = by_resource.get((resource_type, channel.id))
            if access_class is None:
                unclassified.append(channel.id)
                access_class = "MEMBER_ONLY"
                await self.services.registration_gate.record_finding(
                    guild.id,
                    "UNCLASSIFIED_RESOURCE",
                    fingerprint=f"unclassified:{guild.id}:{channel.id}",
                    resource_id=channel.id,
                    evidence={"resource_type": resource_type, "default": "MEMBER_ONLY"},
                )
            if access_class not in ACCESS_CLASSES:
                continue
            if access_class in {"ONBOARDING_VISIBLE", "PUBLIC"}:
                onboarding += 1
            else:
                protected += 1
                if channel.permissions_for(unregistered).view_channel:
                    leaks.append(channel.id)
                    await self.services.registration_gate.record_finding(
                        guild.id,
                        "UNREGISTERED_ACCESS_LEAK",
                        fingerprint=f"access-leak:{guild.id}:{channel.id}",
                        resource_id=channel.id,
                        evidence={"role_id": unregistered.id, "access_class": access_class},
                    )
        return {
            "protected": protected,
            "onboarding": onboarding,
            "leaks": leaks,
            "unclassified": unclassified,
        }

    async def _welcome(self, member: discord.Member) -> None:
        if not await self.services.settings.get(member.guild.id, "registration_dm_enabled", True):
            return
        channel_id = await self.services.settings.get(
            member.guild.id, "registration_panel_channel_id"
        )
        channel = member.guild.get_channel(int(channel_id)) if channel_id else None
        destination = channel.mention if isinstance(channel, discord.TextChannel) else "a Portaria Digital"
        try:
            await member.send(
                "🛡️ **CHOQUE - BGR • Portaria Digital**\n"
                "Seu acesso está temporariamente limitado. "
                f"Conclua sua identificação em {destination}."
            )
        except (discord.Forbidden, discord.HTTPException):
            pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if self.bot.check_mode or await self._protected(member):
            return
        record = await self.reconcile_member(member, source="REJOIN")
        if record and record["status"] != "REGISTERED":
            await self._welcome(member)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if self.bot.check_mode or {role.id for role in before.roles} == {
            role.id for role in after.roles
        }:
            return
        if await self._protected(after):
            return
        record = await self.services.registration_gate.status(after.guild.id, after.id)
        if not record:
            return
        add_ids, remove_ids = await self._expected_role_state(after, record)
        current = {role.id for role in after.roles}
        if not add_ids.issubset(current) or bool(remove_ids & current):
            await self.sync_member_access(after, record)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if self.bot.check_mode:
            return
        resource_type = "CATEGORY" if isinstance(channel, discord.CategoryChannel) else "CHANNEL"
        await self.services.registration_gate.record_finding(
            channel.guild.id,
            "UNCLASSIFIED_RESOURCE",
            fingerprint=f"unclassified:{channel.guild.id}:{channel.id}",
            resource_id=channel.id,
            evidence={"resource_type": resource_type, "default": "MEMBER_ONLY"},
        )

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self.bot.check_mode:
            return
        for guild in self.bot.guilds:
            if guild.id in self._startup_done:
                continue
            self._startup_done.add(guild.id)
            if not await self.services.settings.get(guild.id, "registration_gate_enabled", False):
                continue
            for member in guild.members:
                if await self._protected(member):
                    continue
                record = await self.services.registration_gate.status(guild.id, member.id)
                if record is None:
                    await self.reconcile_member(member)
                elif record["sync_status"] in {"PENDING", "FAILED"}:
                    await self.sync_member_access(member, record)
            await self.validate_access(guild)

    @tasks.loop(minutes=2)
    async def retry_pending_sync(self) -> None:
        if self.bot.check_mode or not self.bot.is_ready():
            return
        for guild in self.bot.guilds:
            if not await self.services.settings.get(guild.id, "registration_gate_enabled", False):
                continue
            for record in await self.services.registration_gate.pending_sync(guild.id, limit=25):
                member = guild.get_member(int(record["discord_id"]))
                if member:
                    await self.sync_member_access(member, record)

    @retry_pending_sync.before_loop
    async def before_retry_pending_sync(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RegistrationGateSystem(bot))


if TYPE_CHECKING:
    from choque.bot import ChoqueBot
