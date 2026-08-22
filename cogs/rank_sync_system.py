from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast

import discord
from discord.ext import commands

LOGGER = logging.getLogger(__name__)


class RankSyncSystem(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = cast("ChoqueBot", bot)
        self.services = self.bot.services
        self._pending: dict[tuple[int, int], asyncio.Task[None]] = {}
        self._reconciled_guilds: set[int] = set()
        self._reconcile_lock = asyncio.Lock()

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def cog_unload(self) -> None:
        for task in tuple(self._pending.values()):
            task.cancel()
        self._pending.clear()

    async def _refresh_hierarchy(self, guild: discord.Guild) -> None:
        cog = self.bot.get_cog("HierarchyCommands")
        refresh = getattr(cog, "refresh_configured_panel", None)
        if refresh:
            try:
                await refresh(guild)
            except (discord.Forbidden, discord.HTTPException):
                LOGGER.exception("Falha ao atualizar painel de hierarquia da guild %s", guild.id)

    async def _run_debounced(self, member: discord.Member, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            result = await self.services.rank_sync.sync_from_member(
                member,
                source="DISCORD_MEMBER_UPDATE",
            )
            if result.db_changed:
                await self._refresh_hierarchy(member.guild)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception(
                "Falha na sincronização de patente da guild %s, membro %s",
                member.guild.id,
                member.id,
            )
        finally:
            key = (member.guild.id, member.id)
            if self._pending.get(key) is asyncio.current_task():
                self._pending.pop(key, None)

    async def _schedule(self, member: discord.Member) -> None:
        key = (member.guild.id, member.id)
        previous = self._pending.get(key)
        if previous:
            previous.cancel()
        delay = float(
            await self.services.settings.get(member.guild.id, "rank_sync_debounce_seconds", 1.0)
        )
        task = asyncio.create_task(
            self._run_debounced(member, max(0.0, min(delay, 10.0))),
            name=f"rank-sync:{member.guild.id}:{member.id}",
        )
        self._pending[key] = task

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        before_ids = {int(role.id) for role in before.roles}
        after_ids = {int(role.id) for role in after.roles}
        relevant_roles = await self.services.rank_sync.role_change_is_relevant(
            after.guild.id, before_ids, after_ids
        )
        nickname_changed = before.nick != after.nick and bool(
            await self.services.settings.get(after.guild.id, "enforce_member_nickname", True)
        )
        if relevant_roles or nickname_changed:
            await self._schedule(after)

    async def reconcile_guild(self, guild: discord.Guild) -> tuple[int, int]:
        checked = 0
        changed = 0
        for discord_id in await self.services.rank_sync.registered_discord_ids(guild.id):
            member = guild.get_member(discord_id)
            if member is None:
                try:
                    member = await guild.fetch_member(discord_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue
            result = await self.services.rank_sync.sync_from_member(
                member,
                source="STARTUP_RECONCILIATION",
            )
            checked += 1
            changed += int(result.db_changed)
        if changed:
            await self._refresh_hierarchy(guild)
        return checked, changed

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self.bot.check_mode:
            return
        async with self._reconcile_lock:
            for guild in self.bot.guilds:
                if guild.id in self._reconciled_guilds:
                    continue
                try:
                    checked, changed = await self.reconcile_guild(guild)
                except Exception:
                    LOGGER.exception("Falha na reconciliação de patentes da guild %s", guild.id)
                    continue
                self._reconciled_guilds.add(guild.id)
                LOGGER.info(
                    "Reconciliação de patentes concluída na guild %s: %s verificados, %s alterados",
                    guild.id,
                    checked,
                    changed,
                )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RankSyncSystem(bot))


if TYPE_CHECKING:
    from choque.bot import ChoqueBot
