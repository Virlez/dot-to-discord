FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge.py bot.py github_hook.py wake.py routing.py ./
RUN mkdir -p /var/lib/dot-bridge && chown 65534:65534 /var/lib/dot-bridge
ENV GITHUB_WEBHOOK_STATE=/var/lib/dot-bridge/webhook.sqlite3
ENV GITHUB_WAKE_STATE=/var/lib/dot-bridge/wake.sqlite3
ENV DISCORD_GUILD_STATE=/var/lib/dot-bridge/guilds.sqlite3
USER 65534:65534
CMD ["python", "-u", "bot.py"]
