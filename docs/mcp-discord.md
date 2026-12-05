# Optional Discord publishing through MCP

This local MCP server exposes one action: publish approved text to the channel bound to a dedicated incoming Discord webhook. It runs in a client that supports `stdio` MCP servers, such as Codex. It does not connect a ChatGPT Dot to Discord, wake a Dot, read messages, send DMs, or manage servers. It is not a replacement for the private queue. For scoped reads, use the separate [MCP task reader](mcp-tasks.md).

## Setup

1. Create a dedicated [incoming webhook](https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks) in the intended Discord text channel. Start with a private test channel. Anyone with the URL can publish there; keep it secret.
2. On the machine running your MCP client, install the optional dependencies with `python -m pip install -r requirements-mcp.txt`. A separate Python 3.12 virtual environment is recommended. The bridge bot does not need these packages.
3. Pass the secret to the client process as `DISCORD_POST_WEBHOOK_URL` using a secret manager. Do not paste it in chat, add it to Git or TOML, or place it in command arguments.
4. Restart the client and confirm it exposes only `send_discord_message`.

For [Codex](https://developers.openai.com/codex/mcp), add this to your user `~/.codex/config.toml`, using absolute paths on the machine that runs the server:

```toml
[mcp_servers.discord_publish]
command = "/absolute/path/to/virtualenv/bin/python"
args = ["/absolute/path/to/dot-to-discord/discord_mcp.py"]
env_vars = ["DISCORD_POST_WEBHOOK_URL"]
enabled_tools = ["send_discord_message"]
default_tools_approval_mode = "prompt"
```

On Windows, the virtual environment Python ends in `Scripts/python.exe`. If your client does not support tool approval, do not enable autonomous posting. Review and explicitly approve the exact text and verify the destination before invoking the tool.

## Limits

- The webhook sets the destination. The tool does not expose a server, channel, thread or mention parameter. It disables mentions and link previews.
- Input is limited to 1,800 UTF-16 code units. The server requires Discord to return a message ID to report success. Check the target channel before retrying an ambiguous send.
- The server does not follow redirects, disclose the secret URL or HTTP error bodies, or open a local port.
- Use a harmless test message and verify it appears only once in the intended channel. To disconnect, remove the MCP configuration and revoke the webhook. Revoke the webhook promptly if its URL is exposed.
