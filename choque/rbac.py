from __future__ import annotations

from collections.abc import Iterable

import discord

from .models import RbacProfile
from .settings import SettingsService

PROFILE_PERMISSIONS: dict[str, frozenset[str]] = {
    RbacProfile.MEMBER.value: frozenset(
        {
            "shift.start",
            "shift.stop.self",
            "shift.view.self",
            "hours.view.self",
            "request.submit",
            "request.view.self",
            "career.view.self",
            "discipline.view.self",
            "training.view.self",
            "training.enroll",
            "activity.view.self",
            "activity.view.all",
            "patrol.queue",
            "patrol.view.self",
            "patrol.feedback",
            "qualification.view.self",
            "swap.request",
            "swap.respond",
        }
    ),
    RbacProfile.GRADUATE.value: frozenset(
        {"shift.view.all", "member.view", "hours.view.all", "patrol.view.all"}
    ),
    RbacProfile.INSTRUCTOR.value: frozenset(
        {
            "training.manage",
            "recruitment.review",
            "recruitment.view",
            "recruitment.read",
            "recruitment.assign",
            "recruitment.interview",
            "recruitment.evaluate",
            "recruitment.integrity.read",
            "recruitment.notes.read",
            "recruitment.notes.create",
            "recruitment.ai.read",
            "recruitment.ai.reanalyze",
            "training.evaluate",
            "qualification.view.all",
            "recruit.evaluate",
        }
    ),
    RbacProfile.COMMAND.value: frozenset(
        {
            "shift.view.all",
            "shift.adjust",
            "shift.review",
            "member.view",
            "member.edit",
            "hours.view.all",
            "panel.manage",
            "personnel.manage",
            "absence.review",
            "punishment.manage",
            "request.review",
            "career.manage",
            "discipline.manage",
            "training.manage",
            "activity.manage",
            "reports.view",
            "recruitment.review",
            "recruitment.view",
            "recruitment.read",
            "recruitment.assign",
            "recruitment.interview",
            "recruitment.evaluate",
            "recruitment.approve",
            "recruitment.reject",
            "recruitment.integrity.read",
            "recruitment.notes.read",
            "recruitment.notes.create",
            "recruitment.form.manage",
            "recruitment.campaign.manage",
            "recruitment.settings.manage",
            "recruitment.block.manage",
            "recruitment.adaptation.manage",
            "recruitment.ai.read",
            "recruitment.ai.reanalyze",
            "recruitment.ai.config",
            "ticket.review",
            "ticket.view",
            "ticket.manage",
            "ticket.claim",
            "ticket.participants.manage",
            "ticket.priority.manage",
            "ticket.notify",
            "ticket.transcript",
            "ticket.reopen",
            "patrol.view.all",
            "patrol.manage",
            "patrol.commander.override",
            "operations.view",
            "operations.flags.review",
            "integrity.view",
            "integrity.review",
            "identity.manage",
            "qualification.view.all",
            "course.requirements.manage",
            "training.evaluate",
            "recruit.evaluate",
            "promotion.eligibility.view",
            "dossier.view",
            "admin.inbox.view",
            "swap.review",
            "decisions.view",
            "changes.view",
            "maintenance.manage",
            "registration.view",
            "registration.review",
            "registration.manage",
            "registration.settings",
            "registration.bypass.manage",
        }
    ),
    RbacProfile.ADMIN.value: frozenset({"*"}),
}


class PermissionService:
    def __init__(self, settings: SettingsService):
        self.settings = settings

    async def permissions_for(
        self,
        guild_id: int,
        role_ids: Iterable[int],
        *,
        is_owner: bool = False,
        is_discord_admin: bool = False,
    ) -> set[str]:
        if is_owner or is_discord_admin:
            return {"*"}
        profiles = await self.settings.role_profiles(guild_id, set(role_ids))
        permissions: set[str] = set()
        for profile in profiles:
            permissions.update(PROFILE_PERMISSIONS.get(profile, ()))
        return permissions

    async def has(self, member: discord.Member, permission: str) -> bool:
        permissions = await self.permissions_for(
            member.guild.id,
            (role.id for role in member.roles),
            is_owner=member.id == member.guild.owner_id,
            is_discord_admin=member.guild_permissions.administrator,
        )
        return "*" in permissions or permission in permissions

    async def require(self, member: discord.Member, permission: str) -> None:
        if not await self.has(member, permission):
            raise PermissionError("Você não possui permissão para esta ação.")

    async def has_authorized_service_role(self, member: discord.Member) -> bool:
        rank_rows = await self.settings.database.fetchall(
            "SELECT discord_role_id FROM ranks WHERE guild_id = ? AND active = 1 AND discord_role_id IS NOT NULL",
            (member.guild.id,),
        )
        authorized = {int(row["discord_role_id"]) for row in rank_rows}
        configured = await self.settings.get(member.guild.id, "member_role_id")
        if configured:
            authorized.add(int(configured))
        return any(role.id in authorized for role in member.roles)
