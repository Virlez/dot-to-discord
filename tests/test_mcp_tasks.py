from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

from bridge import BridgeError, RESULT, task_body
from discord_tasks_mcp import ReadConfig, TaskReader

SETTINGS = {
    "TASK_MCP_GITHUB_TOKEN": "synthetic-read-token",
    "TASK_MCP_REPO": "example/queue",
    "TASK_MCP_REPO_ID": "10",
    "TASK_MCP_REPO_OWNER_ID": "11",
    "TASK_MCP_AUTHOR_ID": "12",
    "TASK_MCP_GUILD_ID": "20",
    "TASK_MCP_CHANNEL_ID": "21",
}
CONFIG = ReadConfig.from_env(SETTINGS)
META = {"id": 10, "full_name": "example/queue", "private": True, "visibility": "private",
        "owner": {"id": 11}}


def issue(number=7, config=CONFIG, **changes):
    interaction = number + 20
    return {"number": number, "state": "open", "user": {"id": 12},
            "body": task_body(config, 402, interaction, "Check the public notes"),
            "title": f"Dot request {interaction}", **changes}


class ReadTests(unittest.TestCase):
    def reader(self, *responses, config=CONFIG):
        client = Mock(side_effect=responses)
        return TaskReader(config, client), client

    def test_exact_repository_identity_required_before_issue_reads(self):
        for changed in ({"private": False}, {"visibility": "internal"}, {"id": 30},
                        {"full_name": "example/other"}, {"owner": {"id": 33}}):
            reader, client = self.reader(META | changed, issue())
            with self.assertRaises(BridgeError):
                reader.get_task(7)
            client.assert_called_once_with("")

    def test_get_returns_only_number_and_request(self):
        reader, client = self.reader(META, issue())
        self.assertEqual(reader.get_task(7), {"number": 7, "request": "Check the public notes"})
        self.assertEqual(client.call_args_list, [call(""), call("/issues/7")])

    def test_rejects_issue_author_forgery_and_other_guild_or_channel(self):
        for record in (issue(user={"id": 99}), issue(config=replace(CONFIG, guild=40)),
                       issue(config=replace(CONFIG, channel=44)), issue(number=9),
                       issue(pull_request={}), issue(state="closed"), issue(title="edited")):
            reader, _ = self.reader(META, record)
            with self.assertRaisesRegex(BridgeError, "Task unavailable"):
                reader.get_task(7)

    def test_missing_and_out_of_scope_have_same_error(self):
        reader, _ = self.reader(META, BridgeError("sensitive underlying detail"))
        with self.assertRaisesRegex(BridgeError, "^Task unavailable for this scope[.]$"):
            reader.get_task(7)

    def test_independent_guild_configurations_can_read_only_their_own_tasks(self):
        second = replace(CONFIG, guild=40, channel=44)
        same_issue = issue(config=second)
        reader, _ = self.reader(META, same_issue)
        with self.assertRaises(BridgeError):
            reader.get_task(7)
        reader, _ = self.reader(META, same_issue, config=second)
        self.assertEqual(reader.get_task(7)["number"], 7)

    def test_pending_filters_scope_and_only_counts_valid_owner_results(self):
        other = issue(number=9, config=replace(CONFIG, guild=40))
        complete = {"body": RESULT + "done", "user": {"id": 12}}
        spoof = {"body": RESULT + "fake", "user": {"id": 99}}
        reader, client = self.reader(META, [issue(), issue(number=8), other], [spoof], [complete])
        self.assertEqual(reader.list_pending_tasks(), {"numbers": [7]})
        self.assertEqual(client.call_count, 4)
        self.assertNotIn("/issues/9/", str(client.call_args_list))

    def test_pending_scan_excludes_unknown_when_comment_cap_reached(self):
        reader, client = self.reader(META, [issue()], [{}] * 50, [{}] * 50)
        self.assertEqual(reader.list_pending_tasks(), {"numbers": []})
        self.assertEqual(client.call_count, 4)

    def test_scan_time_budget_fails_closed_before_fetching_comments(self):
        reader, client = self.reader(META, [issue()])
        with patch("discord_tasks_mcp.monotonic", side_effect=[0, 21]):
            with self.assertRaisesRegex(BridgeError, "timed out"):
                reader.list_pending_tasks()
        self.assertEqual(client.call_count, 2)

    def test_page_and_number_bounds(self):
        reader, client = self.reader()
        for value in (0, 6, True, "1"):
            with self.assertRaises(BridgeError):
                reader.list_pending_tasks(value)
        for value in (0, True, "7", 2**31):
            with self.assertRaises(BridgeError):
                reader.get_task(value)
        client.assert_not_called()


@unittest.skipUnless(find_spec("mcp"), "optional MCP SDK not installed")
class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_exposes_only_read_tools_and_rejects_invalid_id_offline(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        file = Path(__file__).resolve().parents[1] / "discord_tasks_mcp.py"
        params = StdioServerParameters(command=sys.executable, args=[str(file)], env=SETTINGS)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                self.assertEqual({tool.name for tool in result.tools}, {"get_task", "list_pending_tasks"})
                self.assertTrue(all(tool.annotations.readOnlyHint for tool in result.tools))
                for tool, field, invalid in (("get_task", "number", 0), ("get_task", "number", True),
                                             ("get_task", "number", "7"), ("list_pending_tasks", "page", "1")):
                    denied = await session.call_tool(tool, {field: invalid})
                    self.assertTrue(denied.isError)
                    self.assertIn("validation error", denied.content[0].text)
                    self.assertNotIn("GitHub", denied.content[0].text)
