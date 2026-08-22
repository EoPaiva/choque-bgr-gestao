export type AccessContext = {
  guild_id: number;
  profile: string;
  permissions: string[];
  member: {
    discord_id: number;
    mta_nick: string;
    character_id?: string | null;
    status: string;
    rank_name?: string | null;
    rank_prefix?: string | null;
  };
};

export function can(context: AccessContext, permission: string): boolean {
  return context.permissions.includes("*") || context.permissions.includes(permission);
}

