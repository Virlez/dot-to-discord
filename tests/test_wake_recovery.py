from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
from threading import Barrier, Lock
import unittest
from unittest.mock import Mock, patch

from bridge import BridgeError, RESULT, task_body
from routing import Route
from test_bridge import C
from wake import Outbox


class WakeRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "wake.sqlite3")
        self.now = 1800000000
        self.queue = Mock()
        self.queue.config = C
        self.route = Route(C.guild, C.channel, C.channel, C.role)
        self.anchor = {"number": 25, "state": "open", "draft": True, "user": {"id": C.owner},
                       "base": {"repo": {"id": C.queue_id, "private": True}}}
        self.issue = {"number": 21, "state": "open", "user": {"id": C.owner},
                      "title": "Dot request 107", "body": task_body(C, 106, 107, "a request")}
        self.signal = {"id": 29, "user": {"id": C.owner}, "body": "DOT-WAKE/1 issue=21",
                       "issue_url": f"https://api.github.com/repos/{C.queue}/issues/25"}
        self.comments = []
        self.signals = []
        self.issues = [self.issue]
        self.posts = 0
        self.queue.call.side_effect = self.api
        self.outbox = self.reopen()

    def reopen(self):
        instance = Outbox(self.queue, 25, self.path,
                          lambda guild: self.route if self.route and guild == self.route.guild else None,
                          lambda: self.now)
        instance.initialize()
        return instance

    def api(self, endpoint, payload=None):
        if endpoint.startswith("/issues?"):
            return self.issues
        if endpoint == "/issues/21":
            return self.issue
        if endpoint.startswith("/issues/21/comments?"):
            return self.comments
        if endpoint == "/pulls/25":
            return self.anchor
        if endpoint.startswith("/issues/25/comments?"):
            return self.signals
        if endpoint == "/issues/25/comments":
            self.posts += 1
            self.assertEqual(payload, {"body": "DOT-WAKE/1 issue=21"})
            self.signals.append(self.signal)
            return self.signal
        raise AssertionError(endpoint)

    def state(self):
        with self.outbox.connect() as db:
            return db.execute("SELECT state FROM wake_job").fetchone()[0]

    def test_restart_recovers_crash_after_issue_creation_before_bind(self):
        self.outbox.reserve(C, 106, 107)
        restart = self.reopen()
        self.now += 31
        restart.run_pending()
        self.assertEqual(self.state(), "queued")
        restart.run_pending()
        self.assertEqual((self.state(), self.posts), ("sent", 1))
        self.now += 300
        restart.run_pending()
        self.assertEqual((self.state(), self.posts), ("sent", 1))
        self.comments = [{"id": 30, "user": {"id": C.owner}, "body": RESULT + "approved"}]
        self.now += 300
        restart.run_pending()
        self.assertEqual((self.state(), self.posts), ("result", 1))

    def test_reconciling_another_guild_is_refused(self):
        cross = replace(C, guild=C.guild + 1)
        self.issues = [self.issue | {"body": task_body(cross, 106, 107, "other server")}]
        self.outbox.reserve(C, 106, 107)
        self.now += 31
        self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("intent", 0))
        self.route = None
        self.now += 60
        self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("route-invalid", 0))

    def test_other_current_channel_prevents_claim(self):
        self.outbox.reserve(C, 106, 107)
        self.outbox.bind(107, 21)
        self.route = Route(C.guild, C.channel + 10, C.channel, C.role)
        self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("route-invalid", 0))

    def test_ambiguous_post_is_reconciled_without_sending_twice(self):
        self.outbox.reserve(C, 106, 107)
        self.outbox.bind(107, 21)

        def lost_reply(endpoint, payload=None):
            value = self.api(endpoint, payload)
            if endpoint == "/issues/25/comments":
                raise BridgeError("connection lost after post")
            return value

        self.queue.call.side_effect = lost_reply
        self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("ambiguous", 1))
        self.now += 61
        self.queue.call.side_effect = self.api
        self.reopen().run_pending()
        self.assertEqual((self.state(), self.posts), ("sent", 1))

    def test_crash_after_claim_with_no_signal_still_never_reposts(self):
        self.outbox.reserve(C, 106, 107)
        self.outbox.bind(107, 21)
        with patch("wake.post_signal", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("sending", 0))
        self.now += 121
        self.reopen().run_pending()
        self.assertEqual((self.state(), self.posts), ("ambiguous", 0))

    def test_duplicate_interaction_and_concurrent_workers_send_at_most_once(self):
        self.outbox.reserve(C, 106, 107)
        with self.assertRaises(BridgeError):
            self.reopen().reserve(C, 106, 107)
        self.outbox.bind(107, 21)
        second = self.reopen()
        barrier = Barrier(2, timeout=5)
        lock = Lock()

        def coordinated(endpoint, payload=None):
            if endpoint == "/pulls/25":
                barrier.wait()
            with lock:
                return self.api(endpoint, payload)

        self.queue.call.side_effect = coordinated
        with ThreadPoolExecutor(2) as workers:
            a = workers.submit(self.outbox.run_pending)
            b = workers.submit(second.run_pending)
            a.result(timeout=7)
            b.result(timeout=7)
        self.assertEqual((self.state(), self.posts), ("sent", 1))

    def test_duplicate_reconciled_issues_are_not_sent(self):
        self.issues.append(self.issue | {"number": 22})
        self.outbox.reserve(C, 106, 107)
        self.now += 31
        self.outbox.run_pending()
        self.assertEqual((self.state(), self.posts), ("ambiguous-issue", 0))
