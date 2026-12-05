# Quickstart: connect your Dot to Discord

The bot puts Discord requests in a **private** GitHub issue queue for your own Dot. It does not create another assistant.

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create a bot and install it with the `bot` and `applications.commands` scopes. Create a dedicated text channel and role. Grant the bot access to the channel, but do not grant Administrator or enable the Message Content intent. Ensure members with the role can use application commands in the channel.
2. Create a **separate private GitHub repository**, enable Issues, and create a [fine-grained token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) scoped to that repository only. Grant Issues read/write and leave Metadata read enabled. Connect the same GitHub account to your Dot, and verify it can see the queue.
3. Copy `.env.example` to `.env`. Follow the [configuration table](../README.md#3-run-the-bridge). Discord Developer Mode exposes **Copy ID** for servers, channels and roles. Use authenticated [GitHub CLI](https://cli.github.com/) to get your numeric IDs:
   ```sh
   gh api repos/OWNER/PRIVATE-QUEUE --jq .id
   gh api user --jq .id
   ```
   Keep your tokens in `.env` locally or in your host's secret manager. Never commit them or paste them in chat.
4. Start the bridge with either [Docker Compose or Python](../README.md#3-run-the-bridge):
   ```sh
   docker compose up --build -d
   docker compose logs -f bridge
   ```
   With Python, `python bot.py --check` validates settings offline. `python bot.py --check-github` only reads repository metadata; it does not test Discord access or GitHub write permissions.
5. Give your Dot the [setup prompt](dot-setup.md), with your own IDs and no tokens. Submit a harmless `/dot-task` in the request channel, ask your Dot to check its queue, and approve a reply. Run `/dot-status number:<issue number>` in the reply channel using the same Discord account. Confirm that another user cannot read that result.

For more than one server, use the [multi-server setup](multi-server.md). After the manual test works, you can optionally enable [private notifications](webhook.md), [event-based pickup](wake.md), [MCP task reading](mcp-tasks.md), or [MCP publishing](mcp-discord.md).

**Commands missing?** Verify the bot is online, installed on the intended server, and can access the channel. **GitHub check failed?** Check the exact repository name, numeric ID, visibility, token scope, and expiration. **No result?** Check that your Dot has processed the issue and written the approved response with the required result marker.
