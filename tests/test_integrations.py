import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from bot import BridgeBot, Features, load_features
from bridge import BridgeError
from test_bridge import C


class FeatureTests(unittest.TestCase):
    def test_features_are_off_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(load_features(Path("absent.env")), Features())

    def test_config_uses_explicit_flags_and_rejects_bad_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("GITHUB_WAKE_PR=12\nGITHUB_WEBHOOK_SECRET=" + "a" * 32 + "\nPORT=8080\n")
            with patch.dict(os.environ, {"PORT": "8081"}, clear=True):
                features = load_features(path)
        self.assertEqual((features.wake_pr, features.webhook_port), (12, 8081))
        self.assertNotIn("a" * 32, repr(features))
        for env in ({"GITHUB_WAKE_PR": "no"}, {"GITHUB_WEBHOOK_SECRET": "weak"},
                    {"GITHUB_WEBHOOK_SECRET": "a" * 32, "PORT": "65536"},
                    {"GITHUB_WEBHOOK_SECRET": "a" * 32, "GITHUB_WEBHOOK_STATE": ":memory:"}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ValueError):
                    load_features(Path("absent.env"))


class BotIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.queue = Mock()
        self.bot = BridgeBot(C, self.queue, Features(wake_pr=13))
        self.interaction = Mock(id=106, user=Mock(id=107), response=Mock(defer=AsyncMock()),
                                followup=Mock(send=AsyncMock()))

    async def test_wake_runs_after_receipt_and_does_not_replace_it_on_failure(self):
        calls = []
        self.queue.submit.return_value = 22
        self.interaction.followup.send.side_effect = lambda *a, **k: calls.append("receipt")

        def failed_wake(queue, number, anchor):
            calls.append((number, anchor))
            raise BridgeError("sensitive details must not reach logs or chat")

        with patch("bot.signal_wake", side_effect=failed_wake), self.assertLogs(level="WARNING") as logs:
            await self.bot.submit_request(self.interaction, "a task")
        self.assertEqual(calls, ["receipt", (22, 13)])
        self.assertNotIn("sensitive details", "\n".join(logs.output))
        self.assertEqual(self.interaction.followup.send.await_count, 1)

    async def test_no_wake_when_issue_not_confirmed(self):
        self.queue.submit.side_effect = BridgeError("not confirmed")
        with patch("bot.signal_wake") as wake:
            await self.bot.submit_request(self.interaction, "a task")
        wake.assert_not_called()

    async def test_listener_only_starts_when_enabled_and_is_cleaned_up(self):
        normal = BridgeBot(C, self.queue)
        enabled = BridgeBot(C, self.queue, Features(webhook_secret="a" * 32))
        runner = Mock(cleanup=AsyncMock())
        with (patch("bot.start_hook", new=AsyncMock(return_value=runner)) as hook,
              patch.object(normal.tree, "sync", new=AsyncMock()),
              patch.object(enabled.tree, "sync", new=AsyncMock()),
              patch("discord.Client.close", new=AsyncMock())):
            await normal.setup_hook()
            hook.assert_not_called()
            await enabled.setup_hook()
            hook.assert_awaited_once_with(self.queue, "a" * 32, 8080, ".dot-webhook.sqlite3", enabled.notify_ready)
            await enabled.close()
        runner.cleanup.assert_awaited_once_with()
        self.assertIsNone(enabled.hook_runner)

    async def test_generic_dm_only_for_a_current_authorized_member(self):
        member = Mock(id=107, bot=False, roles=[Mock(id=C.role)], send=AsyncMock())
        guild = Mock(id=C.guild, fetch_member=AsyncMock(return_value=member))
        with patch.object(self.bot, "get_guild", return_value=guild), patch.object(self.bot, "wait_until_ready", new=AsyncMock()):
            await self.bot.notify_ready(107, 22)
            member.roles = []
            await self.bot.notify_ready(107, 23)
        self.assertEqual(member.send.await_count, 1)
        self.assertIn("/dot-status", member.send.await_args.args[0])
        self.assertIn("#22", member.send.await_args.args[0])
        self.assertEqual(member.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})
