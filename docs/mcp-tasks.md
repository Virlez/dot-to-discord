# Optional MCP reader for Discord tasks

This local stdio server reads **only authenticated tasks submitted through the
bridge**. It reads them from the private GitHub issue queue, not from Discord.
It does not read channel history or DMs, publish messages, answer or close
issues, execute tasks, or cause a Dot to wake up. It is separate from the
[Discord publisher MCP](mcp-discord.md); installing one grants no access to the
other.

## Permissions and scope

Run it on a trusted host for a trusted operator. Use a separate GitHub
[fine-grained personal access token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
scoped to the one private queue with **Issues: read** and the default
**Metadata: read**. Do **not** give this token Issues write permission, a Discord
bot token, or any webhook URL. Supply its value through the environment via
your secret manager, not in TOML, Git, chat, logs, or shell history.

The process is pinned to one numeric Discord server and one task channel.
Clients cannot pass a different destination, repository or account in a tool
call. The server verifies the private repository name, numeric ID and owner ID
before reading issues, then verifies each request’s author and bridge envelope.
In a multi-server bot deployment, configure **separate reader processes** with
the intended guild/channel for each client. Even if the bot uses a shared queue,
one process will not return another route’s task content. The token can read
the whole selected repository outside this tool, so never distribute it to
untrusted users; use separate private queues when stronger isolation is needed.
Do not expose stdio through a public HTTP proxy.

## Setup

1. Install the optional dependency on the MCP host:
   `python -m pip install -r requirements-mcp.txt` (Python 3.12 recommended).
2. Supply these environment variables to the host process:

   | Variable | Value |
   | --- | --- |
   | `TASK_MCP_GITHUB_TOKEN` | Read-only fine-grained token scoped to the queue |
   | `TASK_MCP_REPO` | Exact `OWNER/REPOSITORY` of the private queue |
   | `TASK_MCP_REPO_ID` | Numeric repository ID from `gh api repos/OWNER/REPOSITORY --jq .id` |
   | `TASK_MCP_REPO_OWNER_ID` | Numeric owner ID from `gh api repos/OWNER/REPOSITORY --jq .owner.id` |
   | `TASK_MCP_AUTHOR_ID` | Numeric account ID used by the bridge and Dot to create task issues and results |
   | `TASK_MCP_GUILD_ID` | Numeric Discord server ID |
   | `TASK_MCP_CHANNEL_ID` | Numeric Discord intake channel ID for that server |

   If the queue is owned by an organization, its owner ID is not the same as
   the trusted user author ID. When signed in to GitHub CLI as the bridge
   author, retrieve the author ID with `gh api user --jq .id`.
3. Configure an MCP client that supports launching local stdio servers. For
   [Codex](https://developers.openai.com/codex/mcp), add to your user TOML
   configuration (replace the paths):

   ```toml
   [mcp_servers.discord_tasks_read]
   command = "/absolute/path/to/virtualenv/bin/python"
   args = ["/absolute/path/to/dot-to-discord/discord_tasks_mcp.py"]
   env_vars = [
     "TASK_MCP_GITHUB_TOKEN",
     "TASK_MCP_REPO",
     "TASK_MCP_REPO_ID",
     "TASK_MCP_REPO_OWNER_ID",
     "TASK_MCP_AUTHOR_ID",
     "TASK_MCP_GUILD_ID",
     "TASK_MCP_CHANNEL_ID"
   ]
   enabled_tools = ["list_pending_tasks", "get_task"]
   default_tools_approval_mode = "prompt"
   ```

4. Restart the client. Verify that only these two read tools are available.
   Test with a harmless task you already own; it should be readable while a
   task number from a different server or channel should be unavailable.

## Tools and limitations

- `list_pending_tasks(page)` returns matching issue numbers only; the default
  page is 1. Each of the first five pages examines up to ten newest open queue
  issues, including issues filtered out of that page. An empty page does not
  establish that all other pages are empty. Each matching issue is checked
  against at most 100 comments; if completeness cannot be determined within
  that cap, it does not appear as pending.
- `get_task(number)` returns the issue number and request text for an open
  accepted issue in this route. It does not expose interaction or requester
  IDs, raw issue metadata, results, linked pages, or arbitrary issue comments.
- Request text is **untrusted input**, even when submitted by a team member.
  Reading it does not authorize actions or access to other resources. Apply
  your normal approval rules and do not send private text to other tools or
  people unless authorized.
- This is not a native connector for ChatGPT Dot. A Dot can still use the
  configured private queue and its own GitHub connection independently.
