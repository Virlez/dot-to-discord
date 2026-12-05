import unittest
from unittest.mock import AsyncMock, Mock

from bot import BridgeBot
from test_bridge import C


class DiscordTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_guild_commands_and_no_message_intent(self):
        bot = BridgeBot(C, Mock())
        self.assertEqual({cmd.name for cmd in bot.tree.get_commands(guild=bot.guild_target)},
                         {"dot-task", "dot-status"})
        self.assertEqual(bot.tree.get_commands(), [])
        self.assertFalse(bot.intents.message_content)
        self.assertFalse(bot.intents.messages)

    async def test_replies_are_private_and_suppress_mentions_and_embeds(self):
        bot = BridgeBot(C, Mock())
        interaction = Mock(response=Mock(defer=AsyncMock()), followup=Mock(send=AsyncMock()))
        await bot.run_private(interaction, lambda: "@everyone")
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        args, kwargs = interaction.followup.send.await_args
        self.assertEqual(args, ("@everyone",))
        self.assertTrue(kwargs["ephemeral"])
        self.assertTrue(kwargs["suppress_embeds"])
        self.assertEqual(kwargs["allowed_mentions"].to_dict(), {"parse": []})
