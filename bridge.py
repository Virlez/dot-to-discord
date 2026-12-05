"""Private queue protocol. No Discord API, model calls, or task execution here."""
import json
import re
from dataclasses import dataclass, field, replace
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

PREFIX = "DOT-TO-DISCORD TASK v1\n"
RESULT = "DOT-TO-DISCORD RESULT v1\n"
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\Z")
TASK_KEYS = {"guild", "channel", "requester", "interaction", "request"}
ISSUE_LIMIT = 2**31 - 1


class BridgeError(Exception):
    """A fixed, safe message for the Discord requester."""


def positive_id(value):
    return type(value) is int and 0 < value < 2**64


def env_id(env, key):
    value = env.get(key, "")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value) or not positive_id(int(value)):
        raise ValueError(f"{key} must be a positive numeric ID")
    return int(value)


def env_secret(env, key):
    value = env.get(key, "")
    if not value or any(char.isspace() for char in value):
        raise ValueError(f"{key} must be configured")
    return value


@dataclass(frozen=True)
class Config:
    guild: int
    channel: int
    role: int
    queue: str
    queue_id: int
    owner: int
    discord_token: str = field(repr=False)
    github_token: str = field(repr=False)
    mode: str = 'fixed'

    @classmethod
    def from_env(cls, env):
        repo = env.get("GITHUB_QUEUE", "")
        if not REPO.fullmatch(repo):
            raise ValueError("GITHUB_QUEUE must be owner/repository, without a URL")
        mode = env.get("DISCORD_MODE", "fixed") or "fixed"
        if mode not in {"fixed", "multi"}:
            raise ValueError("DISCORD_MODE must be fixed or multi.")
        if mode == "multi":
            guild, channel, role = 0, 0, 0  # No queue operations until a guild route is resolved.
        else:
            guild, channel, role = (env_id(env, k) for k in ("DISCORD_GUILD_ID", "DISCORD_CHANNEL_ID", "DISCORD_ROLE_ID"))
            if role == guild:
                raise ValueError("DISCORD_ROLE_ID cannot be the @everyone role")
        return cls(guild, channel, role, repo, env_id(env, "GITHUB_QUEUE_ID"), env_id(env, "GITHUB_OWNER_ID"),
                   env_secret(env, "DISCORD_TOKEN"), env_secret(env, "GITHUB_TOKEN"), mode)


def allowed(config, guild, channel, roles):
    return (guild, channel) == (config.guild, config.channel) and config.role in roles


def valid_text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and all(ord(c) >= 32 or c in "\n\t" for c in value) and "\x7f" not in value)


def task_body(config, requester, interaction, request):
    if not positive_id(config.guild) or not positive_id(config.channel):
        raise BridgeError("This server has not been configured.")
    if not positive_id(requester) or not positive_id(interaction) or not valid_text(request.strip(), 1500):
        raise BridgeError("Enter a non-empty request of at most 1,500 characters.")
    data = {"guild": config.guild, "channel": config.channel, "requester": requester,
            "interaction": interaction, "request": request.strip()}
    return PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def identity(record):
    user = record.get("user") if isinstance(record, dict) else None
    return user.get("id") if isinstance(user, dict) else None


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def ticket_fields(owner, issue):
    if not isinstance(issue, dict) or "pull_request" in issue or not positive_id(identity(issue)) or identity(issue) != owner:
        return None
    body = issue.get("body")
    if not isinstance(body, str) or not body.startswith(PREFIX) or len(body) > 10_000:
        return None
    try:
        data = json.loads(body[len(PREFIX):], object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.keys() != TASK_KEYS:
        return None
    if (not all(positive_id(data[key]) for key in ("guild", "channel", "requester", "interaction"))
            or not valid_text(data["request"], 1500)
            or issue.get("title") != f"Dot request {data['interaction']}"):
        return None
    return data


def parse_ticket(config, issue):
    data = ticket_fields(config.owner, issue)
    if data and (data["guild"], data["channel"]) == (config.guild, config.channel):
        return data
    return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Queue:
    def __init__(self, config):
        self.config = config
        self.opener = build_opener(NoRedirect)

    def for_route(self, route):
        if self.config.mode != "multi" and (route.guild, route.requests, route.role) != (
            self.config.guild, self.config.channel, self.config.role
        ):
            raise BridgeError("Unexpected server configuration.")
        return Queue(replace(self.config, guild=route.guild, channel=route.requests, role=route.role))

    def call(self, endpoint="", body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request("https://api.github.com/repos/" + self.config.queue + endpoint, data=data, headers={
            "Authorization": "Bearer " + self.config.github_token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "dot-to-discord",
        })
        try:
            with self.opener.open(request, timeout=7) as reply:
                return json.load(reply)
        except (URLError, OSError, ValueError):
            raise BridgeError("GitHub did not confirm the operation. Ask the bridge owner to check the private queue.") from None

    def verify_private(self):
        meta = self.call()
        if (not isinstance(meta, dict) or meta.get("id") != self.config.queue_id or meta.get("private") is not True
                or meta.get("visibility") != "private"
                or str(meta.get("full_name", "")).casefold() != self.config.queue.casefold()):
            raise BridgeError("The bridge is not configured for the expected private repository.")

    def submit(self, requester, interaction, request):
        body = task_body(self.config, requester, interaction, request)
        self.verify_private()
        issue = self.call("/issues", {"title": f"Dot request {interaction}", "body": body})
        ticket = parse_ticket(self.config, issue)
        number = issue.get("number") if ticket else None
        if not ticket or issue.get("body") != body or type(number) is not int or not 1 <= number <= ISSUE_LIMIT:
            raise BridgeError("The request could not be verified. Ask the bridge owner before retrying.")
        return number

    def status(self, number, requester):
        if not positive_id(self.config.guild) or not positive_id(self.config.channel):
            raise BridgeError("This server has not been configured.")
        if type(number) is not int or not 1 <= number <= ISSUE_LIMIT:
            raise BridgeError("Request not found for this account.")
        self.verify_private()
        issue = self.call(f"/issues/{number}")
        ticket = parse_ticket(self.config, issue)
        if not ticket or issue.get("number") != number or ticket["requester"] != requester:
            raise BridgeError("Request not found for this account.")
        latest = None
        for page in range(1, 6):
            comments = self.call(f"/issues/{number}/comments?per_page=100&page={page}")
            if not isinstance(comments, list):
                raise BridgeError("GitHub returned an unexpected response.")
            for entry in comments:
                body = entry.get("body") if identity(entry) == self.config.owner else None
                if isinstance(body, str) and body.startswith(RESULT) and valid_text(body[len(RESULT):], 1800):
                    latest = body[len(RESULT):]
            if len(comments) < 100:
                break
        else:
            raise BridgeError("This request has too many comments. Ask the bridge owner to review it.")
        if latest is not None:
            return latest
        return "This request was closed without a response." if issue.get("state") == "closed" else "No response yet."
