"""Optional best-effort wake signal on a dedicated private draft PR."""
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urlencode
import logging
import sqlite3
import time

from bridge import BridgeError, ISSUE_LIMIT, Queue, RESULT, identity, parse_ticket, positive_id, valid_text

LOG = logging.getLogger(__name__)


class WakeError(BridgeError):
    def __init__(self, stage):
        super().__init__("The optional GitHub wake signal was not confirmed.")
        self.write_possible = stage in {"comment-post", "comment-validation"}


def _fail(stage):
    LOG.warning("GitHub wake signal not confirmed: stage=%s", stage)
    raise WakeError(stage) from None


def _object_field(record, field):
    value = record.get(field) if isinstance(record, dict) else None
    return value if isinstance(value, dict) else {}


def _trusted_author(record, owner):
    author = identity(record)
    return positive_id(author) and author == owner


def _issue_number(value):
    return type(value) is int and 1 <= value <= ISSUE_LIMIT


def signal_wake(queue: Queue, number: int, signal_pr: int) -> None:
    """Post the issue number after durable submission; never retry the write."""
    if not _issue_number(number) or not _issue_number(signal_pr) or number == signal_pr:
        raise BridgeError("Invalid issue or wake PR number.")
    try:
        queue.verify_private()
    except BridgeError:
        _fail("privacy")

    verify_anchor(queue, signal_pr)
    post_signal(queue, number, signal_pr)


def verify_anchor(queue, signal_pr):
    try:
        anchor = queue.call(f"/pulls/{signal_pr}")
    except BridgeError:
        _fail("anchor-get")
    destination = _object_field(_object_field(anchor, "base"), "repo")
    queue_id = destination.get("id")
    if (not isinstance(anchor, dict) or not _issue_number(anchor.get("number"))
            or anchor["number"] != signal_pr or anchor.get("state") != "open"
            or anchor.get("draft") is not True or anchor.get("locked") is True
            or not _trusted_author(anchor, queue.config.owner)
            or not positive_id(queue_id) or queue_id != queue.config.queue_id
            or destination.get("private") is not True):
        _fail("anchor-validation")



def post_signal(queue, number, signal_pr):
    body = f"DOT-WAKE/1 issue={number}"
    try:
        comment = queue.call(f"/issues/{signal_pr}/comments", {"body": body})
    except BridgeError:
        _fail("comment-post")
    issue_url = f"https://api.github.com/repos/{queue.config.queue}/issues/{signal_pr}"
    if (not isinstance(comment, dict) or not positive_id(comment.get("id"))
            or not _trusted_author(comment, queue.config.owner) or comment.get("body") != body
            or not isinstance(comment.get("issue_url"), str)
            or comment["issue_url"].casefold() != issue_url.casefold()):
        _fail("comment-validation")


def _result(comment, config):
    body = comment.get("body") if _trusted_author(comment, config.owner) else None
    return (isinstance(body, str) and positive_id(comment.get("id")) and body.startswith(RESULT)
            and valid_text(body[len(RESULT):], 1800))


class Outbox:
    """One wake attempt per verified issue. No request or response text is stored."""

    def __init__(self, queue, signal_pr, path, route_for, clock=time.time):
        self.queue = queue
        self.signal_pr = signal_pr
        self.path = path
        self.route_for = route_for  # Synchronous resolver of the current configured guild route.
        self.clock = clock
        config = queue.config
        self.scope = f"{config.queue.casefold()}:{config.queue_id}:{config.owner}:{signal_pr}"

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def initialize(self):
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS wake_job (
                    scope TEXT NOT NULL, interaction TEXT NOT NULL, guild TEXT NOT NULL,
                    channel TEXT NOT NULL, requester TEXT NOT NULL, issue INTEGER,
                    state TEXT NOT NULL, created REAL NOT NULL, due REAL NOT NULL,
                    PRIMARY KEY (scope, interaction), UNIQUE (scope, issue)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS wake_due ON wake_job (scope, state, due)")
            db.execute("CREATE INDEX IF NOT EXISTS wake_retention ON wake_job (created)")

    def reserve(self, config, requester, interaction):
        if not all(positive_id(i) for i in (config.guild, config.channel, requester, interaction)):
            raise BridgeError("The wake queue cannot accept this request.")
        own = self.queue.config
        if (config.queue.casefold(), config.queue_id, config.owner) != (own.queue.casefold(), own.queue_id, own.owner):
            raise BridgeError("The wake queue cannot accept this request.")
        now = self.clock()
        with closing(self.connect()) as db, db:
            added = db.execute(
                "INSERT OR IGNORE INTO wake_job VALUES (?, ?, ?, ?, ?, NULL, 'intent', ?, ?)",
                (self.scope, str(interaction), str(config.guild), str(config.channel), str(requester), now, now + 30),
            ).rowcount
        if not added:
            raise BridgeError("That interaction was already recorded. Check the existing private queue before retrying.")

    def bind(self, interaction, number):
        if not _issue_number(number) or number == self.signal_pr:
            raise BridgeError("The wake queue cannot verify the issue number.")
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE wake_job SET issue=?, state='queued', due=? WHERE scope=? AND interaction=? AND state='intent'",
                (number, self.clock(), self.scope, str(interaction)),
            )

    def update(self, job, state, delay=0, issue=None):
        with closing(self.connect()) as db, db:
            return db.execute(
                "UPDATE wake_job SET state=?, due=?, issue=COALESCE(?,issue) "
                "WHERE scope=? AND interaction=? AND state=? AND due=?",
                (state, self.clock() + delay, issue, self.scope, job["interaction"], job["state"], job["due"]),
            ).rowcount == 1

    def run_pending(self):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM wake_job WHERE rowid IN (SELECT rowid FROM wake_job WHERE created<? LIMIT 100)",
                       (self.clock() - 7 * 86400,))
            jobs = db.execute(
                "SELECT * FROM wake_job WHERE scope=? AND state IN ('intent','queued','sending','ambiguous','sent') "
                "AND due<=? ORDER BY due LIMIT 20", (self.scope, self.clock()),
            ).fetchall()
        for job in jobs:
            try:
                self.process(job)
            except (BridgeError, sqlite3.Error):
                # No payloads, comments, tokens or exception details in diagnostics.
                LOG.warning("GitHub wake outbox cannot verify a pending job.")
                self.update(job, job["state"], 60)

    def scoped_queue(self, job):
        route = self.route_for(int(job["guild"]))
        if route is None or (route.guild, route.requests) != (int(job["guild"]), int(job["channel"])):
            return None
        return self.queue if self.queue.config.mode == "fixed" else self.queue.for_route(route)

    def matches(self, scoped, job, issue):
        data = parse_ticket(scoped.config, issue)
        number = issue.get("number") if data else None
        return (data and _issue_number(number) and number != self.signal_pr
                and (job["issue"] is None or number == job["issue"])
                and str(data["interaction"]) == job["interaction"]
                and str(data["requester"]) == job["requester"])

    @staticmethod
    def paged(queue, path, query):
        for page in range(1, 6):
            args = urlencode(query | {"per_page": 100, "page": page})
            items = queue.call(f"{path}?{args}")
            if not isinstance(items, list):
                raise BridgeError("Unexpected GitHub outbox read.")
            yield from items
            if len(items) < 100:
                return
        raise BridgeError("GitHub outbox read exceeded its safety bound.")

    def process(self, job):
        # Old intent/dispatch state is no longer acted on. The issue remains in GitHub.
        if self.clock() - job["created"] >= 86400:
            self.update(job, "expired")
            return
        scoped = self.scoped_queue(job)
        if scoped is None:
            self.update(job, "route-invalid")
            return
        scoped.verify_private()
        if job["state"] == "intent":
            since = datetime.fromtimestamp(job["created"] - 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            candidates = [i["number"] for i in self.paged(scoped, "/issues", {"state": "open", "since": since})
                          if self.matches(scoped, job, i)]
            if len(candidates) == 1:
                self.update(job, "queued", issue=candidates[0])
            elif len(candidates) > 1:
                self.update(job, "ambiguous-issue")
            else:
                self.update(job, "intent", 60)
            return

        issue = scoped.call(f"/issues/{job['issue']}")
        if not self.matches(scoped, job, issue):
            self.update(job, "invalid-issue")
            return
        comments = self.paged(scoped, f"/issues/{job['issue']}/comments", {})
        if any(_result(c, scoped.config) for c in comments):
            self.update(job, "result")
            return
        if issue.get("state") != "open":
            self.update(job, "closed")
            return

        if job["state"] in {"sending", "ambiguous"}:
            body = f"DOT-WAKE/1 issue={job['issue']}"
            for comment in self.paged(scoped, f"/issues/{self.signal_pr}/comments", {}):
                if (_trusted_author(comment, scoped.config.owner) and positive_id(comment.get("id"))
                        and comment.get("body") == body):
                    self.update(job, "sent", 300)
                    return
            # A timeout/absence cannot prove the POST did not take place.
            self.update(job, "ambiguous", 300)
            return
        if job["state"] == "sent":
            self.update(job, "sent", 300)
            return

        # Pure network reads happen before the durable claim; only the POST is ambiguous.
        verify_anchor(scoped, self.signal_pr)
        if self.scoped_queue(job) is None:
            self.update(job, "route-invalid")
            return
        # A crash after the claim but before POST cannot be distinguished from an accepted POST.
        # Recovery checks the PR comments without issuing a second POST.
        if not self.update(job, "sending", 120):
            return
        with closing(self.connect()) as db:
            claimed = db.execute(
                "SELECT * FROM wake_job WHERE scope=? AND interaction=? AND state='sending'",
                (self.scope, job["interaction"]),
            ).fetchone()
        if claimed is None:
            return
        try:
            post_signal(scoped, job["issue"], self.signal_pr)
        except WakeError as error:
            self.update(claimed, "ambiguous" if error.write_possible else "queued", 60)
        except BridgeError:
            self.update(claimed, "ambiguous", 60)
        else:
            self.update(claimed, "sent", 300)
