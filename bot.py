"""Discord slash commands for a single guild, channel, and role."""
import argparse
import asyncio
import logging
import os
from dataclasses import dataclass, field

import discord
from discord import app_commands
from dotenv import dotenv_values

from bridge import Config, Queue, BridgeError, ISSUE_LIMIT, allowed
from github_hook import start_hook
from wake import signal_wake

NO_MENTIONS = discord.AllowedMentions.none()


@dataclass(frozen=True)
class Features:
    wake_pr: int | None = None
    webhook_secret: str = field(default="", repr=False)
    webhook_port: int = 8080
    webhook_state: str = ".dot-webhook.sqlite3"


class BridgeBot(discord.Client):
    def __init__(self, config, queue, features=None):
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=NO_MENTIONS)
        self.config = config
        self.queue = queue
        self.features = features or Features()
        self.hook_runner = None
        self.guild_target = discord.Object(id=config.guild)
        self.tree = app_commands.CommandTree(self)
        self.register_commands()

    async def setup_hook(self):
        await asyncio.to_thread(self.queue.verify_private)
        await self.tree.sync(guild=self.guild_target)
        if self.features.webhook_secret:
            self.hook_runner = await start_hook(
                self.queue, self.features.webhook_secret, self.features.webhook_port,
                self.features.webhook_state, self.notify_ready,
            )

    async def close(self):
        try:
            if self.hook_runner is not None:
                runner, self.hook_runner = self.hook_runner, None
                await runner.cleanup()
        finally:
            await super().close()

    async def notify_ready(self, requester, number):
        await asyncio.wait_for(self.wait_until_ready(), timeout=12)
        guild = self.get_guild(self.config.guild)
        if guild is None:
            return
        try:
            member = await guild.fetch_member(requester)
            if member.id != requester or member.bot or not any(r.id == self.config.role for r in member.roles):
                return
            await member.send(
                f"Request #{number} has a response. Use /dot-status in the original server channel to view it.",
                allowed_mentions=NO_MENTIONS,
            )
        except (discord.Forbidden, discord.NotFound):
            # Never post in a public channel when a DM is unavailable.
            return

    async def check_access(self, interaction):
        member = interaction.user
        roles = [role.id for role in member.roles] if isinstance(member, discord.Member) else []
        if not allowed(self.config, interaction.guild_id, interaction.channel_id, roles):
            await interaction.response.send_message("This command is not available here.", ephemeral=True,
                                                    allowed_mentions=NO_MENTIONS)
            return False
        return True

    async def run_private(self, interaction, operation, *args):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            response = await asyncio.to_thread(operation, *args)
        except BridgeError as error:
            response = str(error)
        await interaction.followup.send(response, ephemeral=True, allowed_mentions=NO_MENTIONS,
                                        suppress_embeds=True)

    async def submit_request(self, interaction, request):
        number = None

        def create():
            nonlocal number
            number = self.queue.submit(interaction.user.id, interaction.id, request)
            return f"Request #{number} queued. Use /dot-status here to check it. If this times out, ask the bridge owner before retrying."

        try:
            await self.run_private(interaction, create)
        finally:
            if number is not None and self.features.wake_pr is not None:
                try:
                    await asyncio.to_thread(signal_wake, self.queue, number, self.features.wake_pr)
                except BridgeError:
                    # An optional wake failure must not undo the existing ticket or receipt.
                    logging.warning("Wake signal failed for request #%d; manual and scheduled checks still work.", number)

    def register_commands(self):
        @self.tree.command(name="dot-task", description="Send a private request to the configured Dot.", guild=self.guild_target)
        @app_commands.describe(request="Requests go to a private GitHub queue. Do not send secrets.")
        @app_commands.checks.cooldown(2, 60, key=lambda i: (i.guild_id, i.user.id))
        async def submit(interaction: discord.Interaction, request: app_commands.Range[str, 1, 1500]):
            if not await self.check_access(interaction):
                return

            await self.submit_request(interaction, request)

        @self.tree.command(name="dot-status", description="Read the response to one of your requests.", guild=self.guild_target)
        @app_commands.checks.cooldown(4, 60, key=lambda i: (i.guild_id, i.user.id))
        async def status(interaction: discord.Interaction, number: app_commands.Range[int, 1, 2147483647]):
            if await self.check_access(interaction):
                await self.run_private(interaction, self.queue.status, number, interaction.user.id)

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


REQUIRED_SETTINGS = (
    "DISCORD_TOKEN", "DISCORD_GUILD_ID", "DISCORD_CHANNEL_ID", "DISCORD_ROLE_ID",
    "GITHUB_TOKEN", "GITHUB_QUEUE", "GITHUB_QUEUE_ID", "GITHUB_OWNER_ID",
)


def load_config(path=".env"):
    file_values = dotenv_values(path, interpolate=False)
    settings = {key: os.environ.get(key, file_values.get(key)) or "" for key in REQUIRED_SETTINGS}
    missing = [key for key, value in settings.items() if not value.strip()]
    if missing:
        raise ValueError("Missing settings: " + ", ".join(missing) + ". Copy .env.example to .env or set host variables.")
    return Config.from_env(settings)


def load_features(path=".env"):
    known = ("GITHUB_WAKE_PR", "GITHUB_WEBHOOK_SECRET", "PORT", "GITHUB_WEBHOOK_STATE")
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
    return Features(int(wake) if wake else None, secret, int(port) if secret else 8080, state)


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
    except discord.LoginFailure:
        raise SystemExit("Discord login failed. Check the configured bot token.") from None


if __name__ == "__main__":
    main()
