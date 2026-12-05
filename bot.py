"""Discord slash commands for a single guild, channel, and role."""
import argparse
import asyncio
import logging
import os

import discord
from discord import app_commands
from dotenv import dotenv_values

from bridge import Config, Queue, BridgeError, allowed

NO_MENTIONS = discord.AllowedMentions.none()


class BridgeBot(discord.Client):
    def __init__(self, config, queue):
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=NO_MENTIONS)
        self.config = config
        self.queue = queue
        self.guild_target = discord.Object(id=config.guild)
        self.tree = app_commands.CommandTree(self)
        self.register_commands()

    async def setup_hook(self):
        await asyncio.to_thread(self.queue.verify_private)
        await self.tree.sync(guild=self.guild_target)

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

    def register_commands(self):
        @self.tree.command(name="dot-task", description="Send a private request to the configured Dot.", guild=self.guild_target)
        @app_commands.describe(request="Requests go to a private GitHub queue. Do not send secrets.")
        @app_commands.checks.cooldown(2, 60, key=lambda i: (i.guild_id, i.user.id))
        async def submit(interaction: discord.Interaction, request: app_commands.Range[str, 1, 1500]):
            if not await self.check_access(interaction):
                return

            def create():
                number = self.queue.submit(interaction.user.id, interaction.id, request)
                return f"Request #{number} queued. Use /dot-status here to check it. If this times out, ask the bridge owner before retrying."

            await self.run_private(interaction, create)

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


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Dot-to-Discord bridge or check its configuration.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Validate local settings without connecting anywhere.")
    mode.add_argument("--check-github", action="store_true", help="Read the configured private GitHub repository metadata only.")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        if args.check:
            print("Local configuration is valid. No network checks were run.")
            return
        queue = Queue(config)
        if args.check_github:
            queue.verify_private()
            print("GitHub can read the expected private repository. No issues were written and Discord was not contacted.")
            return
        BridgeBot(config, queue).run(config.discord_token)
    except (ValueError, BridgeError) as error:
        raise SystemExit(str(error)) from None
    except discord.LoginFailure:
        raise SystemExit("Discord login failed. Check the configured bot token.") from None


if __name__ == "__main__":
    main()
