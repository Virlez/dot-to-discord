# Configure multiple Discord servers

Multi-server mode is opt-in. The default `fixed` mode still uses one server, channel, and role from `.env`.

1. Set `DISCORD_MODE=multi` and keep the usual bot token and private GitHub queue settings. The fixed-mode Discord server, channel, and role variables are not needed.
2. Install the same application on each trusted server with the `bot` and `applications.commands` scopes. Keep the bot's permissions limited to the channels it needs. It does not need Administrator.
3. On each server, an administrator runs:
   ```text
   /dot-config requests:#requests team:@BridgeTeam replies:#replies
   ```
   The `replies` option defaults to the request channel if omitted. The command can configure only channels and roles in the current server. The team role cannot be `@everyone`. Run the same command again to update that server's settings.
4. Give your Dot the [setup prompt](dot-setup.md) with an allowlist of exact server and **request channel** ID pairs approved by the queue operator. Treat new installations and changes of request channel as updates to that list, not as permission for the Dot to act on a new server automatically.
5. Test each server before enabling optional automation. Verify both cross-server and cross-user status requests are refused, even for the same requester who participates in both servers.

## Storage and privacy

- The bot stores each server's channel and role IDs in SQLite at `DISCORD_GUILD_STATE`. It defaults to `.dot-guilds.sqlite3` locally and to `/var/lib/dot-bridge/guilds.sqlite3` in Docker. Docker Compose mounts a persistent volume. On Railway or another host, mount a writable persistent volume at `/var/lib/dot-bridge` (or configure an equivalent writable persistent path). Keep a single worker per Discord application.
- Team members run `/dot-task` in their request channel and `/dot-status` in their reply channel. Responses are ephemeral and only the original requester can retrieve a result. Optional completion DMs contain no request or response text and require matching active server settings and current role membership.
- Changing the request channel prevents old results from being retrieved through Discord under the new configuration. They remain in the private GitHub queue; use that queue for manual handling or restore the original settings if appropriate.
- All configured servers share **one private GitHub queue**. Its owner and collaborators can see all requests and results. Install only on servers whose administrators you trust and tell members who can see their submissions. Use a separate bot deployment and private queue when operator or collaborator access must be isolated.

- An optional [MCP task reader](mcp-tasks.md) is pinned to one approved server and request channel per instance. It is an operator tool, not a way to grant Discord members access to the private queue.
