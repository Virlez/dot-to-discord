import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import discord

from bot import BridgeBot, Features, load_config
from bridge import Config, Queue, BridgeError, task_body, parse_ticket
from routing import Route, Routes, authorized_admin
from test_bridge import CONFIG, META

A = Route(201, 202, 212, 203)
B = Route(301, 302, 312, 303)
MULTI = {key: val for key, val in CONFIG.items() if not key.startswith("DISCORD_") or key == "DISCORD_TOKEN"} | {"DISCORD_MODE": "multi"}


class RoutingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "routes.sqlite3"

    def test_multi_configuration_requires_no_guild_env_and_fixed_mode_is_retained(self):
        with patch.dict(os.environ, MULTI, clear=True):
            c = load_config(self.path.parent / "nothing.env")
        self.assertEqual(c.mode, "multi")
        self.assertEqual(Config.from_env(CONFIG).mode, "fixed")

    def test_persistent_configuration_is_per_guild(self):
        routes = Routes(Config.from_env(MULTI), self.path)
        routes.initialize()
        self.assertIsNone(routes.get(A.guild))
        routes.save(A)
        routes.save(B)
        routes.save(Route(A.guild, 205, A.replies, A.role))
        second = Routes(Config.from_env(MULTI), self.path)
        self.assertEqual(second.get(A.guild), Route(A.guild, 205, A.replies, A.role))
        self.assertEqual(second.get(B.guild), B)

    def test_admin_check_requires_real_admin_in_same_guild(self):
        good = Mock(spec=discord.Member, guild=Mock(id=A.guild), guild_permissions=discord.Permissions(administrator=True))
        self.assertTrue(authorized_admin(good, A.guild))
        self.assertFalse(authorized_admin(good, B.guild))
        self.assertFalse(authorized_admin(good, None))
        good.guild_permissions = discord.Permissions(manage_guild=True)
        self.assertFalse(authorized_admin(good, A.guild))
        self.assertFalse(authorized_admin(Mock(spec=discord.User), A.guild))

    def test_same_user_cannot_read_other_guild_ticket_or_use_unbound_queue(self):
        root = Queue(Config.from_env(MULTI))
        qa, qb = root.for_route(A), root.for_route(B)
        tickets = [
            {"body":task_body(q.config, 110, 108, "example"), "title":"Dot request 108",
             "number":12, "state":"open", "user":{"id":105}}
            for q in (qa, qb)
        ]
        self.assertIsNotNone(parse_ticket(qa.config, tickets[0]))
        self.assertIsNone(parse_ticket(qa.config, tickets[1]))
        self.assertIsNone(parse_ticket(root.config, tickets[0]))
        with patch.object(qa, "call", side_effect=[META, tickets[1]]) as api:
            with self.assertRaises(BridgeError):
                qa.status(12, 110)
        self.assertEqual(api.call_count, 2)
        with patch.object(root, "call") as api:
            with self.assertRaises(BridgeError):
                root.submit(110, 108, "example")
        api.assert_not_called()


class MultiBotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = Config.from_env(MULTI)
        self.bot = BridgeBot(config, Queue(config), Features(guild_state=str(Path(directory.name) / "guilds.sqlite3")))
        self.bot.routes.initialize()
        self.bot.routes.save(A)
        self.bot.routes.save(B)

    async def test_guild_only_global_commands_including_admin_setup(self):
        commands = {c.name: c for c in self.bot.tree.get_commands()}
        self.assertEqual(set(commands), {"dot-task", "dot-status", "dot-config"})
        self.assertTrue(commands["dot-config"].default_permissions.administrator)
        for command in commands.values():
            payload = command.to_dict(self.bot.tree)
            self.assertEqual(payload["contexts"], [0])
            self.assertEqual(payload["integration_types"], [0])
        fixed = BridgeBot(Config.from_env(CONFIG), Mock())
        for command in fixed.tree.get_commands(guild=fixed.guild_target):
            payload = command.to_dict(fixed.tree)
            self.assertIsNone(payload["contexts"])
            self.assertIsNone(payload["integration_types"])

    def interaction(self, guild, channel, roles, permissions=None):
        member = Mock(spec=discord.Member, id=107, guild=Mock(id=guild), roles=roles,
                      guild_permissions=permissions or discord.Permissions.none())
        return Mock(guild_id=guild, channel_id=channel, user=member, response=Mock(send_message=AsyncMock()))

    async def test_task_and_status_use_separate_channels_and_guild_roles(self):
        role = Mock(id=A.role)
        self.assertEqual(await self.bot.route_for(self.interaction(A.guild, A.requests, [role])), A)
        self.assertEqual(await self.bot.route_for(self.interaction(A.guild, A.replies, [role]), status=True), A)
        for interaction, status in (
            (self.interaction(A.guild, A.replies, [role]), False),
            (self.interaction(A.guild, A.requests, [role]), True),
            (self.interaction(B.guild, B.requests, [role]), False),
            (self.interaction(None, A.requests, [role]), False),
        ):
            with self.subTest(guild=interaction.guild_id, status=status):
                self.assertIsNone(await self.bot.route_for(interaction, status=status))
                self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])

    async def test_webhook_queue_is_bound_to_matching_guild_and_original_channel(self):
        self.assertIsNone(await self.bot.queue_for_ticket(A.guild, B.requests))
        self.assertIsNone(await self.bot.queue_for_ticket(999, A.requests))
        q = await self.bot.queue_for_ticket(B.guild, B.requests)
        self.assertEqual((q.config.guild, q.config.channel), (B.guild, B.requests))

    async def test_notification_fetches_member_only_from_origin_guild(self):
        a_member = Mock(id=107, roles=[Mock(id=A.role)], bot=False, send=AsyncMock())
        b_member = Mock(id=107, roles=[Mock(id=B.role)], bot=False, send=AsyncMock())
        a_guild = Mock(id=A.guild, fetch_member=AsyncMock(return_value=a_member))
        b_guild = Mock(id=B.guild, fetch_member=AsyncMock(return_value=b_member))
        with (patch.object(self.bot, "get_guild", side_effect={A.guild: a_guild, B.guild: b_guild}.get) as resolve,
              patch.object(self.bot, "wait_until_ready", new=AsyncMock())):
            await self.bot.notify_ready(107, 12, B.guild, A.requests)  # Crossed origin, no lookup.
            await self.bot.notify_ready(107, 12, B.guild, B.requests)
        resolve.assert_called_once_with(B.guild)
        a_guild.fetch_member.assert_not_called()
        b_guild.fetch_member.assert_awaited_once_with(107)
        a_member.send.assert_not_called()
        b_member.send.assert_awaited_once()

    async def test_admin_command_cannot_save_cross_guild_channel(self):
        admin = self.interaction(A.guild, A.requests, [], discord.Permissions(administrator=True))
        req = Mock(spec=discord.TextChannel, id=205, guild=Mock(id=B.guild))
        team = Mock(spec=discord.Role, id=A.role, guild=Mock(id=A.guild))
        await self.bot.configure_guild(admin, req, team, None)
        self.assertEqual(self.bot.routes.get(A.guild), A)
        req.guild.id = A.guild
        non_admin = self.interaction(A.guild, A.requests, [team])
        await self.bot.configure_guild(non_admin, req, team, None)
        self.assertEqual(self.bot.routes.get(A.guild), A)
        await self.bot.configure_guild(admin, req, team, None)
        self.assertEqual(self.bot.routes.get(A.guild), Route(A.guild, 205, 205, A.role))
        self.assertEqual(self.bot.routes.get(B.guild), B)
