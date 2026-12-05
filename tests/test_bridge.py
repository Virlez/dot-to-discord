import json
import unittest
from unittest.mock import patch

from bridge import Config, Queue, BridgeError, PREFIX, RESULT, allowed, parse_ticket, task_body

CONFIG = dict(DISCORD_TOKEN="test-discord", DISCORD_GUILD_ID="101", DISCORD_CHANNEL_ID="102",
              DISCORD_ROLE_ID="103", GITHUB_TOKEN="test-github", GITHUB_QUEUE="example/private-queue",
              GITHUB_QUEUE_ID="104", GITHUB_OWNER_ID="105")
C = Config.from_env(CONFIG)
META = dict(id=104, full_name="example/private-queue", private=True, visibility="private")
BODY = task_body(C, 106, 107, "Summarize the public notes")
ISSUE = dict(body=BODY, title="Dot request 107", number=12, state="open", user={"id": 105})


def comment(text, owner=105, **extra):
    return dict(body=RESULT + text, user={"id": owner}, **extra)


class ProtocolTests(unittest.TestCase):
    def test_exact_guild_channel_and_role(self):
        self.assertTrue(allowed(C, 101, 102, [103]))
        for context in [(10, 102, [103]), (101, 10, [103]), (101, 102, []), (None, None, [103])]:
            self.assertFalse(allowed(C, *context))

    def test_ticket_rejects_malformed_and_other_identity(self):
        self.assertEqual(parse_ticket(C, ISSUE)["requester"], 106)
        for override in [
            {"user": {"id": 999}}, {"body": "not a ticket"}, {"title": "wrong"},
            {"pull_request": {}}, {"body": PREFIX + "[]"}, {"body": PREFIX + '{"guild":101,"guild":999}'},
            {"body": PREFIX + json.dumps({**json.loads(BODY[len(PREFIX):]), "channel": 9})},
        ]:
            with self.subTest(override=override):
                self.assertIsNone(parse_ticket(C, ISSUE | override))

    def test_rejects_overlong_or_unsafe_request(self):
        for request in ("", "x" * 1501, "x\x00y"):
            with self.assertRaises(BridgeError):
                task_body(C, 106, 107, request)

    def test_configuration_rejects_unscoped_repo(self):
        for value in ["https://github.com/x/y", "x/../y", "x/y?public=true", "x/.."]:
            with self.assertRaises(ValueError):
                Config.from_env(CONFIG | {"GITHUB_QUEUE": value})


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.queue = Queue(C)

    def test_refuses_public_renamed_or_wrong_queue_before_any_write(self):
        for override in ({"private": False}, {"id": 0}, {"full_name": "example/elsewhere"},
                         {"visibility": "internal"}):
            with self.subTest(override=override), patch.object(self.queue, "call", return_value=META | override) as api:
                with self.assertRaises(BridgeError):
                    self.queue.submit(106, 107, "Summarize the public notes")
                self.assertEqual(api.call_count, 1)

    def test_submit_checks_response_matches_exact_request(self):
        with patch.object(self.queue, "call", side_effect=[META, ISSUE]) as api:
            self.assertEqual(self.queue.submit(106, 107, "Summarize the public notes"), 12)
            self.assertEqual(api.call_args.args[1], {"title": "Dot request 107", "body": BODY})
        with patch.object(self.queue, "call", side_effect=[META, ISSUE | {"body": ""}]):
            with self.assertRaises(BridgeError):
                self.queue.submit(106, 107, "Summarize the public notes")

    def test_requester_must_match_before_comments_are_fetched(self):
        with patch.object(self.queue, "call", side_effect=[META, ISSUE]) as api:
            with self.assertRaises(BridgeError):
                self.queue.status(12, 999)
            self.assertEqual(api.call_count, 2)

    def test_only_exact_author_and_valid_result_are_returned(self):
        comments = [comment("valid"), comment("x" * 1801), comment("spoof", 999), dict(body="quoted " + RESULT + "not a result", user={"id": 105})]
        with patch.object(self.queue, "call", side_effect=[META, ISSUE, comments]):
            self.assertEqual(self.queue.status(12, 106), "valid")

    def test_paginates_without_using_external_link_headers(self):
        replies = [comment("ignored", 999)] * 100
        with patch.object(self.queue, "call", side_effect=[META, ISSUE, replies, [comment("on second page")]]) as api:
            self.assertEqual(self.queue.status(12, 106), "on second page")
            self.assertTrue(api.call_args.args[0].endswith("page=2"))

    def test_generic_pending_and_closed_states(self):
        for issue, expected in [(ISSUE, "No response yet."), (ISSUE | {"state": "closed"}, "This request was closed without a response.")]:
            with patch.object(self.queue, "call", side_effect=[META, issue, []]):
                self.assertEqual(self.queue.status(12, 106), expected)


if __name__ == "__main__":
    unittest.main()
