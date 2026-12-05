"""Discord slash commands with explicit guild-local routing."""
import argparse
import asyncio
import logging
import os
import sqlite3
from dataclasses import dataclass, field

import discord
from discord import app_commands
from dotenv import dotenv_values

from bridge import Config, Queue, BridgeError, ISSUE_LIMIT, task_body
from routing import Route, Routes, authorized_admin
from github_hook import start_hook
from wake import Outbox

NO_MENTIONS = discord.AllowedMentions.none()


@dataclass(frozen=True)
class Features:
    wake_pr: int | None = None
    webhook_secret: str = field(default="", repr=False)
    webhook_port: int = 8080
    webhook_state: str = ".dot-webhook.sqlite3"
    guild_state: str = ".dot-guilds.sqlite3"
    wake_state: str = ".dot-wake.sqlite3"


class BridgeBot(discord.Client):
    def __init__(self, config, queue, features=None):
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=NO_MENTIONS)
        self.config = config
        self.queue = queue
        self.features = features or Features()
        self.hook_runner = None
        self.routes = Routes(config, self.features.guild_state)
        self.outbox = (Outbox(queue, self.features.wake_pr, self.features.wake_state, self.routes.get)
                       if self.features.wake_pr is not None else None)
        self.wake_event = asyncio.Event()
        self.wake_worker = None
        self.guild_target = discord.Object(id=config.guild) if config.mode == "fixed" else None
        tree_options = {}
        if config.mode == "multi":
            tree_options = {
                "allowed_contexts": app_commands.AppCommandContext(guild=True, dm_channel=False, private_channel=False),
                "allowed_installs": app_commands.AppInstallationType(guild=True, user=False),
            }
        self.tree = app_commands.CommandTree(self, **tree_options)
        self.register_commands()

    async def setup_hook(self):
        await asyncio.to_thread(self.queue.verify_private)
        await asyncio.to_thread(self.routes.initialize)
        await self.tree.sync(guild=self.guild_target)
        if self.features.webhook_secret:
            routing = {"route_queue": self.queue_for_ticket} if self.config.mode == "multi" else {}
            self.hook_runner = await start_hook(
                self.queue, self.features.webhook_secret, self.features.webhook_port,
                self.features.webhook_state, self.notify_ready, **routing,
            )

        if self.outbox is not None:
            try:
                await asyncio.to_thread(self.outbox.initialize)
            except sqlite3.Error:
                logging.warning("The wake outbox cannot initialize. Manual and scheduled pickup remain available.")
                self.outbox = None
            else:
                self.wake_worker = asyncio.create_task(self.drain_wake_outbox())

    async def drain_wake_outbox(self):
        while True:
            self.wake_event.clear()
            try:
                await asyncio.to_thread(self.outbox.run_pending)
            except sqlite3.Error:
                logging.warning("The wake outbox cannot open its local state.")
            try:
                await asyncio.wait_for(self.wake_event.wait(), timeout=30)
            except TimeoutError:
                pass

    async def close(self):
        try:
            if self.wake_worker is not None:
                self.wake_worker.cancel()
                await asyncio.gather(self.wake_worker, return_exceptions=True)
                self.wake_worker = None
            if self.hook_runner is not None:
                runner, self.hook_runner = self.hook_runner, None
                await runner.cleanup()
        finally:
            await super().close()

    async def notify_ready(self, requester, number, guild_id=None, request_channel=None):
        guild_id = self.config.guild if guild_id is None else guild_id
        request_channel = self.config.channel if request_channel is None else request_channel
        route = await asyncio.to_thread(self.routes.get, guild_id)
        if route is None or route.requests != request_channel:
            return
        await asyncio.wait_for(self.wait_until_ready(), timeout=12)
        guild = self.get_guild(guild_id)
        if guild is None:
            return
        try:
            member = await guild.fetch_member(requester)
            if member.id != requester or member.bot or not any(r.id == route.role for r in member.roles):
                return
            await member.send(
                f"Request #{number} has a response. Use /dot-status in the response channel on the original server.",
                allowed_mentions=NO_MENTIONS,
            )
        except (discord.Forbidden, discord.NotFound):
            # Never post in a public channel when a DM is unavailable.
            return

    async def queue_for_ticket(self, guild, channel):
        route = await asyncio.to_thread(self.routes.get, guild)
        if route is None or route.requests != channel:
            return None
        return self.queue if self.config.mode == "fixed" else self.queue.for_route(route)

    async def route_for(self, interaction, status=False):
        member = interaction.user
        route = await asyncio.to_thread(self.routes.get, interaction.guild_id)
        if (route is not None and isinstance(member, discord.Member) and member.guild.id == route.guild
                and interaction.channel_id == (route.replies if status else route.requests)
                and any(role.id == route.role for role in member.roles)):
            return route
        await interaction.response.send_message("This command is not available here.", ephemeral=True,
                                                allowed_mentions=NO_MENTIONS)
        return None

    async def configure_guild(self, interaction, requests, team, replies):
        guild = interaction.guild_id
        replies = requests if replies is None else replies
        if self.config.mode != "multi" or not authorized_admin(interaction.user, guild):
            text = "Only an administrator of this server can configure the bridge."
        elif (not isinstance(requests, discord.TextChannel) or not isinstance(replies, discord.TextChannel)
              or not isinstance(team, discord.Role)
              or requests.guild.id != guild or replies.guild.id != guild or team.guild.id != guild or team.id == guild):
            text = "Choose two text channels and a role from this server. Do not select @everyone."
        else:
            await asyncio.to_thread(self.routes.save, Route(guild, requests.id, replies.id, team.id))
            text = (f"Configured: requests <#{requests.id}>, responses <#{replies.id}>, role <@&{team.id}>. "
                    "Responses remain private. Confirm the selected role can use commands in both channels.")
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_MENTIONS)

    async def run_private(self, interaction, operation, *args):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            response = await asyncio.to_thread(operation, *args)
        except BridgeError as error:
            response = str(error)
        await interaction.followup.send(response, ephemeral=True, allowed_mentions=NO_MENTIONS,
                                        suppress_embeds=True)

    async def submit_request(self, interaction, request, queue=None):
        queue = self.queue if queue is None else queue

        def create():
            requester = interaction.user.id
            tracked = self.outbox
            if tracked is not None:
                task_body(queue.config, requester, interaction.id, request)
                try:
                    tracked.reserve(queue.config, requester, interaction.id)
                except sqlite3.Error:
                    logging.warning("The wake outbox could not record an intent. Skipping the signal.")
                    tracked = None
            number = queue.submit(requester, interaction.id, request)
            if tracked is not None:
                try:
                    tracked.bind(interaction.id, number)
                except sqlite3.Error:
                    logging.warning("Wake outbox could not bind a confirmed issue; reconciliation will check it.")
            return f"Request #{number} queued. Use /dot-status in this server's response channel. If this times out, ask the bridge owner before retrying."

        try:
            await self.run_private(interaction, create)
        finally:
            if self.outbox is not None:
                self.wake_event.set()

    def register_commands(self):
        scope = {"guild": self.guild_target} if self.guild_target is not None else {}

        @self.tree.command(name="dot-task", description="Send a private request to the configured Dot.", **scope)
        @app_commands.describe(request="Requests go to a private GitHub queue. Do not send secrets.")
        @app_commands.checks.cooldown(2, 60, key=lambda i: (i.guild_id, i.user.id))
        async def submit(interaction: discord.Interaction, request: app_commands.Range[str, 1, 1500]):
            route = await self.route_for(interaction)
            if route:
                queue = self.queue if self.config.mode == "fixed" else self.queue.for_route(route)
                await self.submit_request(interaction, request, queue)

        @self.tree.command(name="dot-status", description="Read the response to one of your requests.", **scope)
        @app_commands.checks.cooldown(4, 60, key=lambda i: (i.guild_id, i.user.id))
        async def status(interaction: discord.Interaction, number: app_commands.Range[int, 1, 2147483647]):
            route = await self.route_for(interaction, status=True)
            if route:
                queue = self.queue if self.config.mode == "fixed" else self.queue.for_route(route)
                await self.run_private(interaction, queue.status, number, interaction.user.id)

        if self.config.mode == "multi":
            @self.tree.command(name="dot-config", description="Configure this server's request and response channels.")
            @app_commands.default_permissions(administrator=True)
            @app_commands.describe(requests="Channel for /dot-task", team="Role allowed to use the bridge",
                                   replies="Channel for /dot-status (defaults to requests)")
            async def configure(interaction: discord.Interaction, requests: discord.TextChannel,
                                team: discord.Role, replies: discord.TextChannel | None = None):
                await self.configure_guild(interaction, requests, team, replies)

        @self.tree.error
        async def on_error(interaction, error):
            # Never log an interaction, request, exception traceback, or response text.
            if isinstance(error, app_commands.CommandOnCooldown):
                text = "Please wait before using that command again."
            else:
                logging.warning("A bridge command did not complete.")
                text = "The command did not complete. Ask the bridge owner before retrying a submission."
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)
            else:
                await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_MENTIONS)


REQUIRED_SETTINGS = ("DISCORD_TOKEN", "GITHUB_TOKEN", "GITHUB_QUEUE", "GITHUB_QUEUE_ID", "GITHUB_OWNER_ID")
FIXED_SETTINGS = ("DISCORD_GUILD_ID", "DISCORD_CHANNEL_ID", "DISCORD_ROLE_ID")


def load_config(path=".env"):
    file_values = dotenv_values(path, interpolate=False)
    mode = os.environ.get("DISCORD_MODE", file_values.get("DISCORD_MODE")) or "fixed"
    if mode not in {"fixed", "multi"}:
        raise ValueError("DISCORD_MODE must be fixed or multi.")
    keys = REQUIRED_SETTINGS + (FIXED_SETTINGS if mode == "fixed" else ())
    settings = {key: os.environ.get(key, file_values.get(key)) or "" for key in keys}
    missing = [key for key, value in settings.items() if not value.strip()]
    if missing:
        raise ValueError("Missing settings: " + ", ".join(missing) + ". Copy .env.example to .env or set host variables.")
    return Config.from_env(settings | {"DISCORD_MODE": mode})


def load_features(path=".env"):
    known = ("GITHUB_WAKE_PR", "GITHUB_WAKE_STATE", "GITHUB_WEBHOOK_SECRET", "PORT", "GITHUB_WEBHOOK_STATE", "DISCORD_GUILD_STATE")
    raw = dotenv_values(path, interpolate=False)
    values = {key: os.environ.get(key, raw.get(key)) or "" for key in known}
    wake = values["GITHUB_WAKE_PR"]
    if wake and (not wake.isascii() or not wake.isdecimal() or len(wake) > 10 or not 1 <= int(wake) <= ISSUE_LIMIT):
        raise ValueError("GITHUB_WAKE_PR must be a positive pull request number.")
    secret = values["GITHUB_WEBHOOK_SECRET"]
    if secret and (len(secret) < 32 or any(ch.isspace() for ch in secret)):
        raise ValueError("GITHUB_WEBHOOK_SECRET needs at least 32 characters and no whitespace.")
    port = values["PORT"] or "8080"
    if secret and (not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535):
        raise ValueError("PORT must be between 1 and 65535 when the webhook is enabled.")
    state = values["GITHUB_WEBHOOK_STATE"] or ".dot-webhook.sqlite3"
    if secret and (state == ":memory:" or any(ord(char) < 32 for char in state)):
        raise ValueError("GITHUB_WEBHOOK_STATE must be a persistent file path.")
    guild_state = values["DISCORD_GUILD_STATE"] or ".dot-guilds.sqlite3"
    if guild_state == ":memory:" or any(ord(char) < 32 for char in guild_state):
        raise ValueError("DISCORD_GUILD_STATE must be a persistent file path.")
    wake_state = values["GITHUB_WAKE_STATE"] or ".dot-wake.sqlite3"
    if wake and (wake_state == ":memory:" or any(ord(char) < 32 for char in wake_state)):
        raise ValueError("GITHUB_WAKE_STATE must be a persistent file path.")
    return Features(int(wake) if wake else None, secret, int(port) if secret else 8080, state, guild_state, wake_state)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Dot-to-Discord bridge or check its configuration.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Validate local settings without connecting anywhere.")
    mode.add_argument("--check-github", action="store_true", help="Read the configured private GitHub repository metadata only.")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        features = load_features()
        if args.check:
            print("Local configuration is valid. No network checks were run.")
            return
        queue = Queue(config)
        if args.check_github:
            queue.verify_private()
            print("GitHub can read the expected private repository. No issues were written and Discord was not contacted.")
            return
        BridgeBot(config, queue, features).run(config.discord_token)
    except (ValueError, BridgeError) as error:
        raise SystemExit(str(error)) from None
    except sqlite3.Error:
        raise SystemExit("Cannot open the local persistent state. Check its path and permissions.") from None
    except discord.LoginFailure:
        raise SystemExit("Discord login failed. Check the configured bot token.") from None


if __name__ == "__main__":
    main()
