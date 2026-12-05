"""Guild-local Discord routing; SQLite stores no request contents or secrets."""
from contextlib import closing
from dataclasses import dataclass
import sqlite3

import discord

from bridge import positive_id


@dataclass(frozen=True)
class Route:
    guild: int
    requests: int
    replies: int
    role: int

    def __post_init__(self):
        if not all(positive_id(i) for i in (self.guild, self.requests, self.replies, self.role)):
            raise ValueError("Guild, channel and role IDs must be positive.")
        if self.role == self.guild:
            raise ValueError("The @everyone role is not allowed.")


def authorized_admin(member, guild):
    return (positive_id(guild) and isinstance(member, discord.Member)
            and member.guild.id == guild and member.guild_permissions.administrator)


class Routes:
    def __init__(self, config, path):
        self.config = config
        self.path = path

    def initialize(self):
        if self.config.mode == "multi":
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS guild_route (guild TEXT PRIMARY KEY, "
                    "requests TEXT NOT NULL, replies TEXT NOT NULL, role TEXT NOT NULL)"
                )

    def get(self, guild):
        if not positive_id(guild):
            return None
        if self.config.mode == "fixed":
            if guild == self.config.guild:
                return Route(guild, self.config.channel, self.config.channel, self.config.role)
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT requests, replies, role FROM guild_route WHERE guild = ?", (str(guild),)).fetchone()
        return Route(guild, *(int(value) for value in row)) if row else None

    def save(self, route):
        if self.config.mode != "multi":
            raise ValueError("Server configuration is disabled in fixed mode.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO guild_route (guild, requests, replies, role) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(guild) DO UPDATE SET requests=excluded.requests, replies=excluded.replies, role=excluded.role",
                tuple(str(value) for value in (route.guild, route.requests, route.replies, route.role)),
            )
