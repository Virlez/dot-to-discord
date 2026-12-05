"""Optional best-effort wake signal on a dedicated private draft PR."""
import logging

from bridge import BridgeError, ISSUE_LIMIT, Queue, identity, positive_id

LOG = logging.getLogger(__name__)


def _fail(stage):
    LOG.warning("GitHub wake signal not confirmed: stage=%s", stage)
    raise BridgeError("The optional GitHub wake signal was not confirmed.") from None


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
