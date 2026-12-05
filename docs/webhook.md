# Private completion notifications through a GitHub webhook

This optional integration sends the requester a generic Discord DM when the Dot writes an approved result to the private issue. The DM contains neither the request nor the response. The requester uses `/dot-status` in the configured reply channel to see the response. Notification requires the request to match the server's active route and the requester to retain the allowed role. If Discord DMs are unavailable, nothing is posted to a channel.

1. Generate a random secret, for example with `openssl rand -hex 32`. Put the same value in the host's `GITHUB_WEBHOOK_SECRET` and the GitHub webhook's **Secret** field. Do not save it in source control or chat.
2. Expose the worker behind a GitHub-reachable **HTTPS** URL. The internal port is `PORT` (defaults to `8080`). Set `GITHUB_WEBHOOK_STATE` to an SQLite file on a writable persistent volume. Run one worker per bot.
3. In the **private queue repository** settings, add a webhook ending in `/webhooks/github`. Use `application/json`, select only **Issue comments**, and keep TLS verification enabled.
4. Test with an approved result for a harmless request. Check that the right requester gets one generic DM and can read the reply through `/dot-status`. Resend that delivery and verify no duplicate DM appears.

The Docker Compose override binds only to localhost. You must provide an HTTPS proxy if you use it to receive GitHub deliveries. On a hosting platform, configure its variables and persistent volume instead.

```sh
docker compose -f compose.yaml -f compose.webhook.yaml up --build -d
```

The worker checks the HMAC signature, repository and numeric author, then re-reads the exact issue and comment through GitHub. It reserves at most **one DM per issue** in SQLite before sending. HTTP `202` means acceptance, not delivery. After a restart before reservation, redelivery is possible through GitHub. A delivery that became ambiguous after reservation is not retried automatically; use `/dot-status`. Keep the persistent volume to preserve this behavior across restarts.

See [GitHub's webhook validation documentation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries). This is a **GitHub-to-bot** webhook, not a Dot trigger or a public publishing webhook.
