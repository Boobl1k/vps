#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

if [ -z "$BOT_TOKEN" ]; then
  echo "BOT_TOKEN is empty: cp .env.example .env and fill it in (token from @BotFather)" >&2
  exit 1
fi

# ./data holds the optional cookies.txt for YouTube.
mkdir -p data

# No nginx/domain registration: the bot only needs outbound access.
docker compose up -d --build

echo
echo "ytdlp-bot is up. Open your bot in Telegram, /start, send a video link."
echo "Logs: docker compose logs -f"
