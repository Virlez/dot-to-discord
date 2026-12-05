# Dot to Discord

A small, self-hosted bridge between Discord and your own ChatGPT Dot. The public code is a template. **Create a separate private GitHub repository for requests.** Do not use this repository as a queue.

```text
Discord /dot-task → bridge → private GitHub issue
                              ↓
Your Dot reads the issue and adds a reviewed response
                              ↓
Discord /dot-status ← bridge ← private issue comment
```

The bridge does not create a second assistant, send anything to an OpenAI API, or read ordinary Discord messages or DMs. A request does not wake a Dot directly. The baseline works by asking your Dot to check its queue; you can add a periodic check if your Dot supports scheduled GitHub tasks. This is a community project, not an official Discord or OpenAI integration.

**Quick start:** set up the accounts below, copy `.env.example` to `.env`,
then run `docker compose up --build -d`. Or use Python and the configuration
checks in Step 3. [Step-by-step quickstart](docs/quickstart.md).

## 1. Set up Discord

1. Create your own bot in the [Discord Developer Portal](https://discord.com/developers/applications). Keep the bot token in your host's secret manager.
2. Install it to your intended server with the `bot` and `applications.commands` scopes. Create dedicated text channels and a role for people allowed to use the bridge. Grant the bot access to those channels but not Administrator. Leave privileged intents, including Message Content, disabled. Make sure the authorized role can use application commands in the configured channels.
3. Choose a mode:
   - **Fixed (default):** one server, one channel, one role. Enable Discord Developer Mode to copy their IDs.
   - **[Multi-server](docs/multi-server.md):** one bot for multiple trusted servers. Set `DISCORD_MODE=multi`. Each server's administrator configures its own channels and role with `/dot-config`.

## 2. Create the private queue

1. Create a new GitHub repository set to **Private**, with Issues enabled. Limit its collaborators to people allowed to read submissions and answers. Do not convert it to public, even after turning off the bridge.
2. Create a [fine-grained token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) under the account you intend the Dot to use. Scope it to the private queue only, with **Issues: read and write** and the default **Metadata: read**. Do not grant the bot access to other repositories. Avoid classic tokens.
3. Connect GitHub to your Dot and check it can see the exact private queue. This template expects the GitHub identity that creates issues via the token and the one that posts Dot responses to be the **same** account.
4. Find the numeric IDs using authenticated GitHub API calls `gh api repos/OWNER/PRIVATE-QUEUE --jq .id` and `gh api user --jq .id`. Check that the CLI account is the expected one.

## 3. Run the bridge

Copy [`.env.example`](.env.example) to `.env` in the project directory and fill it in locally. Or copy the same keys into your host's secret manager (for example, in a dedicated Railway service). Host environment variables take precedence. Never commit `.env` or put tokens in Discord, an issue, a log, or a Dot prompt.

| Name | What to set |
|---|---|
| `DISCORD_TOKEN` | Token of your dedicated bot |
| `DISCORD_MODE` | `fixed` (default) or `multi` |
| `DISCORD_GUILD_STATE` | In multi mode, SQLite path for per-server settings; use a persistent volume on a host |
| `DISCORD_GUILD_ID` | Fixed mode only: numeric Discord server ID |
| `DISCORD_CHANNEL_ID` | Fixed mode only: numeric ID of the dedicated text channel |
| `DISCORD_ROLE_ID` | Fixed mode only: numeric ID of the allowed Discord role, not @everyone |
| `GITHUB_TOKEN` | Fine-grained token limited to the private queue |
| `GITHUB_QUEUE` | Private queue as `OWNER/REPOSITORY`, not a URL |
| `GITHUB_QUEUE_ID` | Numeric ID of the private queue |
| `GITHUB_OWNER_ID` | Numeric GitHub user ID expected on requests and replies |
| `GITHUB_WAKE_STATE` | Optional wake delivery database path; use writable persistent storage |

**Option A: Docker Compose.** From the directory containing `.env`:

```sh
docker compose up --build -d
docker compose logs -f bridge
```

**Option B: Python 3.12.**

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python bot.py --check
python bot.py --check-github
python bot.py
```

On PowerShell, activate with `.\.venv\Scripts\Activate.ps1`, or run `.\.venv\Scripts\python.exe` directly. `--check` validates the local settings without making any network calls. `--check-github` also verifies the expected private repository via a read-only request; it does not test issue write permissions or connect to Discord.

On a host such as Railway, deploy the included Dockerfile as a single background worker and set the variables in the host dashboard. No inbound port or public domain is needed unless you enable the optional GitHub webhook. The bot checks queue visibility before registering commands and before each queue operation. Do not run multiple instances against the same Discord app.

## 4. Connect your own Dot

Start with the [installation prompt and protocol](docs/dot-setup.md). Test with a harmless request in your dedicated channel, then ask your Dot to check the private queue. After the Dot writes the response, the requester can use `/dot-status number:<issue number>` in the configured reply channel (the request channel by default).

The default uses no Discord webhooks, public posts, automatic task execution, or unpublished platform APIs. Confirm your GitHub connection and the manual round trip before trying the optional scheduled check. Availability and timing of scheduled checks depend on your account.

## Optional integrations

These integrations are opt-in. The manual queue works without them.

| Option | What it does |
|---|---|
| [Signed GitHub webhook](docs/webhook.md) | Sends a generic private Discord notification when an approved result is ready. |
| [Automatic pickup](docs/wake.md) | Persists pending notifications and posts only the ticket number to a dedicated private draft PR. A compatible GitHub event can wake your Dot. Keep the scheduled/manual fallback. |
| [Task reader MCP](docs/mcp-tasks.md) | Lets an authorized MCP client read tasks for one configured server and request channel. It does not wake the client, execute tasks, or publish replies. |
| [Discord publishing MCP](docs/mcp-discord.md) | Gives a compatible MCP client one tool to post an approved message to a dedicated Discord channel. It is not a native ChatGPT Dot connector or a replacement for the queue. |

Wake signals, task reads, and publishing are separate. A signal does not include request text or approve execution. A successful signal write does not prove that the Dot ran; only a verified result on the private issue proves a reply was recorded. No generic inbound webhook for a ChatGPT Dot is assumed; use [supported app events](https://learn.chatgpt.com/docs/automations) or scheduled/manual pickup.

## Privacy and troubleshooting

- The bot only accepts task and status commands from members with the configured role in their own server and the relevant configured channel. The request and numeric Discord identifiers are stored in the private queue; tell users this before giving them access. Do not accept secrets, private chat transcripts or data you cannot share with queue collaborators.
- Replies are visible only to the same requester through Discord's ephemeral response. The repository owner and queue collaborators can still see all issues and comments in GitHub, across all configured servers. Use separate deployments and private queues if those operators or collaborators must not share access. Set a retention policy for these records and account logs.
- If a submission times out, check the queue before resubmitting. GitHub may have created the issue before the response failed. If the role, token or queue configuration changes, recheck with a harmless request.
- To disconnect, stop the worker, remove the Discord app or its channel access, revoke the token and disable any scheduled checks. If a token leaks, revoke it immediately. Deleting a secret from a commit does not undo exposure.

## Tests

```sh
python -m unittest discover -s tests -v
```

The tests use fake GitHub responses and Discord interactions. They do not require credentials, submit real requests, or validate live hosting. To test the optional MCP integration as well, install `requirements-mcp.txt` in the test environment.
