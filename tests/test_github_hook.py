import asyncio
from dataclasses import replace
import hashlib
import hmac
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from aiohttp.test_utils import TestClient, TestServer

from bridge import BridgeError, Config, Queue, RESULT, task_body
from github_hook import make_app


class HookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = str(Path(self.temp.name) / "notices.db")
        self.config = Config.from_env(dict(DISCORD_TOKEN="unused", DISCORD_GUILD_ID="101", DISCORD_CHANNEL_ID="102",
                                          DISCORD_ROLE_ID="103", GITHUB_TOKEN="unused", GITHUB_QUEUE="example/private-queue",
                                          GITHUB_QUEUE_ID="104", GITHUB_OWNER_ID="105"))
        self.queue = Mock(spec=Queue, config=self.config)
        self.notify = AsyncMock()
        self.secret = "unit-test-secret"
        self.issue = {"number": 12, "title": "Dot request 107", "user": {"id": 105},
                      "body": task_body(self.config, 106, 107, "What time is the meeting?")}
        self.comment = {"id": 56, "user": {"id": 105}, "body": RESULT + "Reviewed response",
                        "issue_url": "https://api.github.com/repos/example/private-queue/issues/12"}
        self.queue.call.side_effect = lambda path: {"/issues/12": self.issue, "/issues/comments/56": self.comment}[path]
        self.event = {"action": "created", "repository": {"id": 104, "full_name": "example/private-queue", "private": True},
                      "sender": {"id": 105}, "issue": self.issue, "comment": self.comment}
        self.client, self.pending = await self.open_client()

    async def open_client(self, queue=None, route_queue=None):
        app, pending = make_app(queue or self.queue, self.secret, self.state, self.notify, route_queue=route_queue)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client, pending

    async def send(self, payload=None, *, valid=True, event="issue_comment", client=None):
        data = payload if isinstance(payload, bytes) else json.dumps(payload if payload is not None else self.event).encode()
        digest = hmac.new(self.secret.encode(), data, hashlib.sha256).hexdigest() if valid else "0" * 64
        response = await (client or self.client).post("/webhooks/github", data=BytesIO(data),
                                                    headers={"X-Hub-Signature-256": f"sha256={digest}", "X-GitHub-Event": event})
        return response.status

    async def drain(self, pending=None):
        await asyncio.wait_for((pending or self.pending).join(), timeout=2)

    async def test_invalid_signature_is_rejected_before_parsing(self):
        self.assertEqual(await self.send(b"not json", valid=False), 401)
        self.assertEqual(await self.send(b"not json"), 400)
        self.queue.verify_private.assert_not_called()
        self.notify.assert_not_called()

    async def test_disallowed_repository_author_pr_and_events_are_ignored(self):
        cases = [
            self.event | {"action": "edited"},
            self.event | {"repository": {"id": 999, "full_name": "example/private-queue", "private": True}},
            self.event | {"repository": {"id": 104, "full_name": "example/private-queue", "private": False}},
            self.event | {"sender": {"id": 999}},
            self.event | {"issue": self.issue | {"pull_request": {}}},
            self.event | {"comment": self.comment | {"user": {"id": 999}}},
        ]
        for event in cases:
            self.assertEqual(await self.send(event), 204)
        self.assertEqual(await self.send(event="issues"), 204)
        self.queue.verify_private.assert_not_called()

    async def test_checks_authoritative_issue_and_comment_then_notifies_exact_requester(self):
        self.assertEqual(await self.send(), 202)
        await self.drain()
        self.queue.verify_private.assert_called_once_with()
        self.assertEqual([x.args[0] for x in self.queue.call.call_args_list], ["/issues/12", "/issues/comments/56"])
        self.notify.assert_awaited_once_with(106, 12)

    async def test_stale_signed_body_and_wrong_real_issue_do_not_notify(self):
        original = self.event.copy()
        changed = self.comment | {"body": RESULT + "Changed"}
        self.queue.call.side_effect = [self.issue, changed, self.issue | {"number": 13}]
        self.assertEqual(await self.send(original), 202)
        self.assertEqual(await self.send(original), 202)
        await self.drain()
        self.notify.assert_not_called()

    async def test_result_comment_must_belong_to_exact_issue(self):
        changed = self.comment | {"issue_url": "https://api.github.com/repos/example/private-queue/issues/13"}
        self.queue.call.side_effect = [self.issue, changed]
        self.assertEqual(await self.send(), 202)
        await self.drain()
        self.notify.assert_not_called()

    async def test_private_repository_must_still_match_at_delivery(self):
        self.queue.verify_private.side_effect = BridgeError("repo visibility failed")
        with self.assertLogs("github_hook", level="WARNING") as logs:
            self.assertEqual(await self.send(), 202)
            await self.drain()
        self.assertNotIn("repo visibility failed", " ".join(logs.output))
        self.queue.call.assert_not_called()
        self.notify.assert_not_called()

    async def test_deduplicates_an_issue_across_restarts(self):
        self.assertEqual(await self.send(), 202)
        await self.drain()
        await self.client.close()
        client, pending = await self.open_client()
        self.assertEqual(await self.send(client=client), 202)
        await self.drain(pending)
        self.notify.assert_awaited_once_with(106, 12)

    async def test_ambiguous_dm_is_not_retried(self):
        self.notify.side_effect = RuntimeError("private transport details")
        with self.assertLogs("github_hook", level="WARNING") as logs:
            self.assertEqual(await self.send(), 202)
            await self.drain()
        self.assertNotIn("private transport details", " ".join(logs.output))
        self.assertEqual(await self.send(), 202)
        await self.drain()
        self.notify.assert_awaited_once_with(106, 12)

    async def test_multi_notification_carries_verified_origin_and_skips_unconfigured_guild(self):
        root = Mock(spec=Queue, config=replace(self.config, mode="multi", guild=0, channel=0, role=0))
        resolve = AsyncMock(side_effect=lambda guild, channel: self.queue if (guild, channel) == (101, 102) else None)
        client, pending = await self.open_client(root, resolve)
        other = self.issue | {"body": task_body(replace(self.config, guild=201, channel=202), 106, 107, "wrong origin")}
        self.assertEqual(await self.send(self.event | {"issue": other}, client=client), 202)
        await self.drain(pending)
        self.notify.assert_not_called()
        self.queue.call.assert_not_called()
        self.assertEqual(await self.send(client=client), 202)
        await self.drain(pending)
        self.notify.assert_awaited_once_with(106, 12, 101, 102)
        root.call.assert_not_called()

    async def test_multi_hook_refuses_if_api_issue_is_bound_to_another_guild(self):
        root = Mock(spec=Queue, config=replace(self.config, mode="multi", guild=0, channel=0, role=0))
        resolve = AsyncMock(return_value=self.queue)
        client, pending = await self.open_client(root, resolve)
        other = self.issue | {"body": task_body(replace(self.config, guild=201, channel=202), 106, 107, "wrong origin")}
        self.queue.call.side_effect = [other]
        self.assertEqual(await self.send(client=client), 202)
        await self.drain(pending)
        self.notify.assert_not_called()
        self.queue.call.assert_called_once_with("/issues/12")

    async def test_payload_size_limit(self):
        self.assertEqual(await self.send(b"x" * (1024 * 1024 + 1)), 413)
        self.queue.verify_private.assert_not_called()
