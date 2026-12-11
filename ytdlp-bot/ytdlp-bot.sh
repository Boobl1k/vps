#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

if [ -z "$BOT_TOKEN" ]; then
  echo "BOT_TOKEN is empty: cp .env.example .env and fill it in (token from @BotFather)" >&2
  exit 1
fi

ROOT="$(cd .. && pwd)"
NG="$ROOT/nginx"

# ./data holds the optional cookies.txt for YouTube and the /dlf link storage.
mkdir -p data/downloads

if [ -n "$BOT_DOMAIN" ]; then
  # 1. Register this service with the shared nginx (server block for /dl/ links).
  echo "ytdlp-bot links domain: $BOT_DOMAIN"
  mkdir -p "$NG/conf.d" "$NG/certs.d"
  envsubst '$BOT_DOMAIN' < nginx.conf.template > "$NG/conf.d/ytdlp-bot.conf"

  # 2. Register the cert request: a separate certificate for the bot links.
  printf 'CERT_NAME=ytdlp-bot\nDOMAINS="%s"\n' "$BOT_DOMAIN" > "$NG/certs.d/ytdlp-bot.env"

  # 3. Shared nginx up + issue/renew certs (webroot through nginx).
  "$NG/nginx.sh"
  "$NG/cert.sh"
else
  echo "BOT_DOMAIN is empty in .env: /dlf download links stay disabled."
fi

# 4. Bring up the bot (PUBLIC_BASE_URL is derived from BOT_DOMAIN in bot.py).
docker compose up -d --build

echo
echo "ytdlp-bot is up. Open your bot in Telegram, /start, send a video link."
if [ -n "$BOT_DOMAIN" ]; then
  echo "/dlf links: https://$BOT_DOMAIN/dl/..."
fi
echo "Logs: docker compose logs -f"
