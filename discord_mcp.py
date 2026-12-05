"""Optional stdio MCP server that posts via a single Discord incoming webhook."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

WEBHOOK_PATH = re.compile(r"/api/(?:v10/)?webhooks/[0-9]{16,22}/[A-Za-z0-9_-]{20,200}\Z")
MESSAGE_ID = re.compile(r"[0-9]{16,22}\Z")


class DeliveryError(Exception):
    """Fixed text safe to return to the MCP client."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def webhook_opener():
    return build_opener(NoRedirect)


def validate_url(url):
    if isinstance(url, str) and url.isascii() and all(32 < ord(c) < 127 for c in url):
        try:
            target = urlsplit(url)
        except ValueError:
            pass
        else:
            if (target.scheme == "https" and target.netloc == "discord.com"
                    and WEBHOOK_PATH.fullmatch(target.path)
                    and url == "https://discord.com" + target.path):
                return url
    raise DeliveryError("Set DISCORD_POST_WEBHOOK_URL to a dedicated discord.com incoming webhook URL.")


def send_message(url, content):
    url = validate_url(url)
    if not isinstance(content, str) or not content.strip():
        raise DeliveryError("Message must contain text.")
    content = content.strip()
    try:
        # Count UTF-16 code units conservatively for Discord's character limit.
        size = len(content.encode("utf-16-le")) // 2
    except UnicodeError:
        raise DeliveryError("Message contains invalid text.") from None
    if size > 1800 or any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in content):
        raise DeliveryError("Message must be at most 1,800 characters and contain no control characters.")
    body = {"content": content, "allowed_mentions": {"parse": []}, "flags": 4}
    request = Request(url + "?wait=true", method="POST", data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json",
        "User-Agent": "dot-to-discord-mcp",
    })
    try:
        with webhook_opener().open(request, timeout=8) as response:
            payload = response.read(64 * 1024 + 1)
        if len(payload) > 64 * 1024:
            raise ValueError("unexpected response size")
        result = json.loads(payload)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        raise DeliveryError(f"Discord returned HTTP {status}. Check the target channel before retrying.") from None
    except (URLError, OSError, ValueError, RecursionError):
        raise DeliveryError("Discord delivery was not confirmed. Check the target channel before retrying.") from None
    message_id = result.get("id") if isinstance(result, dict) else None
    if not isinstance(message_id, str) or not MESSAGE_ID.fullmatch(message_id):
        raise DeliveryError("Discord delivery was not confirmed. Check the target channel before retrying.")
    return message_id


def main():
    try:
        url = validate_url(os.environ.get("DISCORD_POST_WEBHOOK_URL"))
    except DeliveryError as exc:
        raise SystemExit(str(exc)) from None
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    server = FastMCP("Dot to Discord")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                            idempotentHint=False, openWorldHint=True))
    def send_discord_message(content: str) -> str:
        """Publish the explicitly approved text to the one preconfigured Discord channel.

        Show the exact text to the user and obtain approval before calling.
        No mentions or previews are enabled. Do not retry an uncertain send.
        """
        try:
            message_id = send_message(url, content)
        except DeliveryError as exc:
            raise ValueError(str(exc)) from None
        return f"Discord confirmed message {message_id}."

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
