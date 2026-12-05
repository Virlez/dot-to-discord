from importlib.util import find_spec
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from discord_mcp import DeliveryError, send_message, validate_url, webhook_opener

WEBHOOK = "https://discord.com" + "/api/webhooks/" + ("1" * 17) + "/synthetic_webhook_token_here"
MESSAGE_ID = "2" * 17


class DiscordMcpTests(unittest.TestCase):
    def test_strict_destination_and_no_secret_in_validation_error(self):
        for invalid in (
            WEBHOOK.replace("discord.com", "discord.com.example"),
            WEBHOOK.replace("https:", "http:"),
            WEBHOOK.replace("discord.com", "discord.com:443"),
            WEBHOOK.replace("discord.com", "discord.com" + "@" + "other.example"),
            WEBHOOK + "/messages", WEBHOOK + "?thread_id=1", WEBHOOK + "#x",
            WEBHOOK.replace("/api/", "/api/%2e%2e/"), WEBHOOK + "\n",
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(DeliveryError) as error:
                    validate_url(invalid)
                self.assertNotIn("synthetic_webhook", str(error.exception))

    def test_invalid_content_never_connects(self):
        for invalid in ("   ", "a" * 1801, "\x01", "😀" * 901):
            with patch("discord_mcp.webhook_opener") as opener:
                with self.assertRaises(DeliveryError):
                    send_message(WEBHOOK, invalid)
                opener.assert_not_called()

    def test_posts_only_fixed_endpoint_and_suppresses_ping_and_previews(self):
        with patch("discord_mcp.webhook_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps({'id': MESSAGE_ID}).encode())
            self.assertEqual(send_message(WEBHOOK, " @everyone "), MESSAGE_ID)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, WEBHOOK + "?wait=true")
        self.assertEqual(json.loads(request.data),
                         {"content": "@everyone", "allowed_mentions":{"parse":[]}, "flags":4})

    def test_errors_are_sanitized_and_no_retry_occurs(self):
        with patch("discord_mcp.webhook_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(WEBHOOK, 429, WEBHOOK, {}, io.BytesIO())
            with self.assertRaises(DeliveryError) as error:
                send_message(WEBHOOK, "test")
            self.assertIn("429", str(error.exception))
            self.assertNotIn(WEBHOOK, str(error.exception))
            opener.return_value.open.assert_called_once()

    def test_does_not_follow_redirects(self):
        handler = next(h for h in webhook_opener().handlers if hasattr(h, "redirect_request"))
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://example.com"))

    def test_invalid_success_response_is_not_reported_as_delivered(self):
        with patch("discord_mcp.webhook_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"id":"invalid"}')
            with self.assertRaises(DeliveryError):
                send_message(WEBHOOK, "test")
            opener.return_value.open.assert_called_once()


@unittest.skipUnless(find_spec("mcp"), "optional MCP SDK not installed")
class DiscordMcpStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_exposes_only_send_and_never_delivers_invalid_text(self):
        import sys
        from pathlib import Path
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        server = Path(__file__).resolve().parents[1] / "discord_mcp.py"
        parameters = StdioServerParameters(command=sys.executable, args=[str(server)],
                                           env={"DISCORD_POST_WEBHOOK_URL": WEBHOOK})
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                self.assertEqual([tool.name for tool in result.tools], ["send_discord_message"])
                self.assertFalse(result.tools[0].annotations.readOnlyHint)
                invalid = await session.call_tool("send_discord_message", {"content": "   "})
                self.assertTrue(invalid.isError)
