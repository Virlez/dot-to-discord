"""Optional, signed GitHub notifications. Never publishes request or result contents."""
import asyncio
from contextlib import closing, suppress
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import logging
import re
import sqlite3

from aiohttp import web

from bridge import ISSUE_LIMIT, RESULT, identity, parse_ticket, positive_id, ticket_fields, unique_object, valid_text

MAX_BODY = 1024 * 1024
MAX_PENDING = 32
SIGNATURE = re.compile(r"sha256=[0-9a-f]{64}\Z")
LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Notice:
    number: int
    comment_id: int
    requester: int
    interaction: int
    guild: int
    channel: int
    body: str = field(repr=False)


class Receipts:
    """Reserve each ticket before sending, never retry an ambiguous delivery."""
    def __init__(self, path, repository_id):
        # Decimal string avoids SQLite's signed 64-bit limit on IDs.
        self.path = path
        self.repository_id = str(repository_id)

    def initialize(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS notification_receipt ("
                       "repository_id TEXT NOT NULL, issue_number INTEGER NOT NULL, "
                       "PRIMARY KEY (repository_id, issue_number))")

    def contains(self, number):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM notification_receipt WHERE repository_id = ? AND issue_number = ?",
                              (self.repository_id, number)).fetchone() is not None

    def reserve(self, number):
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.execute(
                "INSERT OR IGNORE INTO notification_receipt(repository_id, issue_number) VALUES (?, ?)",
                (self.repository_id, number),
            )
            return result.rowcount == 1


def result_body(comment, owner):
    author = identity(comment)
    body = comment.get("body") if positive_id(author) and author == owner else None
    if isinstance(body, str) and body.startswith(RESULT) and valid_text(body[len(RESULT):], 1800):
        return body
    return None


def parse_notice(config, event, *, multi=False):
    if not isinstance(event, dict) or event.get("action") != "created":
        return None
    repo = event.get("repository")
    sender = event.get("sender")
    if (not isinstance(repo, dict) or not positive_id(repo.get("id")) or repo["id"] != config.queue_id
            or repo.get("private") is not True
            or not isinstance(repo.get("full_name"), str) or repo["full_name"].casefold() != config.queue.casefold()
            or not isinstance(sender, dict) or not positive_id(sender.get("id")) or sender["id"] != config.owner):
        return None
    issue = event.get("issue")
    ticket = ticket_fields(config.owner, issue) if multi else parse_ticket(config, issue)
    if ticket is None or not positive_id(identity(issue)):
        return None
    number = issue.get("number")
    comment = event.get("comment")
    body = result_body(comment, config.owner)
    if type(number) is not int or not 1 <= number <= ISSUE_LIMIT or body is None:
        return None
    comment_id = comment.get("id")
    if not positive_id(comment_id):
        return None
    return Notice(number, comment_id, ticket["requester"], ticket["interaction"], ticket["guild"], ticket["channel"], body)


def verify_notice(queue, notice):
    # Re-read trusted API records. Never make a request to a URL from a payload.
    queue.verify_private()
    issue = queue.call(f"/issues/{notice.number}")
    ticket = parse_ticket(queue.config, issue)
    if (ticket is None or not positive_id(identity(issue))
            or type(issue.get("number")) is not int or issue["number"] != notice.number
            or (ticket["guild"], ticket["channel"]) != (notice.guild, notice.channel)
            or ticket["requester"] != notice.requester or ticket["interaction"] != notice.interaction):
        return False
    comment = queue.call(f"/issues/comments/{notice.comment_id}")
    if not isinstance(comment, dict) or not positive_id(comment.get("id")) or comment["id"] != notice.comment_id:
        return False
    issue_url = comment.get("issue_url")
    expected = f"https://api.github.com/repos/{queue.config.queue}/issues/{notice.number}"
    return (isinstance(issue_url, str) and issue_url.casefold() == expected.casefold()
            and result_body(comment, queue.config.owner) == notice.body)


def make_app(queue, secret, state_path, notify, *, route_queue=None):
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("A webhook signing secret is required.")
    if not state_path or str(state_path) == ":memory:":
        raise ValueError("A SQLite state file is required for webhook receipts.")
    key = secret.encode()
    pending = asyncio.Queue(maxsize=MAX_PENDING)
    receipts = Receipts(state_path, queue.config.queue_id)

    async def consume():
        while True:
            notice = await pending.get()
            try:
                if await asyncio.to_thread(receipts.contains, notice.number):
                    continue
                scoped = queue if route_queue is None else await route_queue(notice.guild, notice.channel)
                if scoped is None or not await asyncio.to_thread(verify_notice, scoped, notice):
                    continue
                if await asyncio.to_thread(receipts.reserve, notice.number):
                    if route_queue is None:
                        await notify(notice.requester, notice.number)
                    else:
                        await notify(notice.requester, notice.number, notice.guild, notice.channel)
            except Exception:
                # Do not log request content, credentials, or external exception payloads.
                LOG.warning("GitHub notification did not complete; the requester can use /dot-status.")
            finally:
                pending.task_done()

    async def lifecycle(_app):
        await asyncio.to_thread(receipts.initialize)
        consumer = asyncio.create_task(consume())
        try:
            yield
        finally:
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer

    async def github_delivery(request):
        supplied = request.headers.get("X-Hub-Signature-256", "")
        if not SIGNATURE.fullmatch(supplied):
            return web.Response(status=401)
        body = await request.read()  # aiohttp enforces the application size limit.
        expected = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied, expected):
            return web.Response(status=401)
        if request.headers.get("X-GitHub-Event") != "issue_comment":
            return web.Response(status=204)
        try:
            event = json.loads(body, object_pairs_hook=unique_object)
        except (ValueError, RecursionError):
            return web.Response(status=400)
        notice = parse_notice(queue.config, event, multi=route_queue is not None)
        if notice is None:
            return web.Response(status=204)
        try:
            pending.put_nowait(notice)
        except asyncio.QueueFull:
            return web.Response(status=503)
        return web.Response(status=202)

    app = web.Application(client_max_size=MAX_BODY)
    app.cleanup_ctx.append(lifecycle)
    app.router.add_post("/webhooks/github", github_delivery)
    return app, pending


async def start_hook(queue, secret, port, state_path, notify, *, route_queue=None):
    """Start the HTTP listener, returning the runner for shutdown with cleanup()."""
    app, _pending = make_app(queue, secret, state_path, notify, route_queue=route_queue)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, host="0.0.0.0", port=port).start()
    except Exception:
        await runner.cleanup()
        raise
    return runner
