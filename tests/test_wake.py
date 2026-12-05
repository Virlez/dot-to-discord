import unittest
from unittest.mock import Mock, call

from bridge import BridgeError, Config
from test_bridge import CONFIG
from wake import signal_wake


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.queue = Mock()
        self.queue.config = Config.from_env(CONFIG)
        self.issue_url = f"https://api.github.com/repos/{self.queue.config.queue}/issues/25"
        self.anchor = {"number": 25, "state": "open", "draft": True, "locked": False,
                       "user": {"id": self.queue.config.owner},
                       "base": {"repo": {"id": self.queue.config.queue_id, "private": True}}}
        self.comment = {"id": 29, "user": {"id": self.queue.config.owner},
                        "issue_url": self.issue_url, "body": "DOT-WAKE/1 issue=21"}

    def test_sends_only_issue_number_to_exact_anchor_after_privacy_check(self):
        self.queue.call.side_effect = [self.anchor, self.comment]
        signal_wake(self.queue, 21, 25)
        self.assertEqual(self.queue.mock_calls, [
            call.verify_private(), call.call("/pulls/25"),
            call.call("/issues/25/comments", {"body": "DOT-WAKE/1 issue=21"}),
        ])

    def test_rejects_bad_ids_before_request(self):
        for number, anchor in [(False, 25), (21, "25"), (25, 25), (0, 25), (21, 2**31)]:
            with self.subTest(number=number, anchor=anchor), self.assertRaises(BridgeError):
                signal_wake(self.queue, number, anchor)
        self.assertEqual(self.queue.mock_calls, [])

    def test_refuses_untrusted_anchors(self):
        for replacement in [
            {"number": 26}, {"draft": False}, {"state": "closed"},
            {"locked": True}, {"user": {"id": 1}}, {"user": "not an author"},
            {"base": {"repo": {"id": 1, "private": True}}},
            {"base": {"repo": {"id": self.queue.config.queue_id, "private": False}}},
        ]:
            with self.subTest(replacement=replacement):
                self.queue.reset_mock()
                self.queue.call.return_value = self.anchor | replacement
                with self.assertLogs("wake") as logs, self.assertRaises(BridgeError):
                    signal_wake(self.queue, 21, 25)
                self.assertIn("stage=anchor-validation", logs.output[0])
                self.queue.call.assert_called_once_with("/pulls/25")

    def test_privacy_failure_is_sanitized_and_prevents_anchor_lookup(self):
        self.queue.verify_private.side_effect = BridgeError("sensitive exception text")
        with self.assertLogs("wake") as logs, self.assertRaises(BridgeError) as error:
            signal_wake(self.queue, 21, 25)
        self.assertIn("stage=privacy", logs.output[0])
        self.assertNotIn("sensitive", str(error.exception) + "\n".join(logs.output))
        self.queue.call.assert_not_called()

    def test_read_and_ambiguous_write_failures_are_distinct_and_not_retried(self):
        for responses, expected, count in [
            ([BridgeError("private response")], "anchor-get", 1),
            ([self.anchor, BridgeError("private response")], "comment-post", 2),
        ]:
            with self.subTest(stage=expected):
                self.queue.reset_mock()
                self.queue.call.side_effect = responses
                with self.assertLogs("wake") as logs, self.assertRaises(BridgeError) as error:
                    signal_wake(self.queue, 21, 25)
                self.assertIn(f"stage={expected}", logs.output[0])
                self.assertNotIn("private response", str(error.exception) + "\n".join(logs.output))
                self.assertEqual(self.queue.call.call_count, count)

    def test_does_not_confirm_wrong_comment_author_body_or_association(self):
        for replacement in [
            {"user": {"id": 1}}, {"body": "DOT-WAKE/1 issue=99"},
            {"issue_url": self.issue_url + "0"}, {"id": False},
        ]:
            with self.subTest(replacement=replacement):
                self.queue.reset_mock()
                self.queue.call.side_effect = [self.anchor, self.comment | replacement]
                with self.assertLogs("wake") as logs, self.assertRaises(BridgeError):
                    signal_wake(self.queue, 21, 25)
                self.assertIn("stage=comment-validation", logs.output[0])
                self.assertEqual(self.queue.call.call_count, 2)
