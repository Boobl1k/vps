#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

ROOT="$(cd .. && pwd)"
NG="$ROOT/nginx"

echo "TSMusicBot domain: ${TSMB_DOMAIN}"

# 1. Register this service with the shared nginx (server blocks).
mkdir -p "$NG/conf.d" "$NG/certs.d"
envsubst '$TSMB_DOMAIN' < nginx.conf.template > "$NG/conf.d/tsmb.conf"

# 2. Register the cert request: a separate certificate for TSMusicBot.
printf 'CERT_NAME=tsmb\nDOMAINS="%s"\n' "$TSMB_DOMAIN" > "$NG/certs.d/tsmb.env"

# 3. Shared nginx up + issue/renew certs (webroot through nginx).
"$NG/nginx.sh"
"$NG/cert.sh"

# 4. Bring up TSMusicBot.
docker compose up -d

echo
echo "TSMusicBot WebUI: https://${TSMB_DOMAIN}/  (first run: create the admin account)"
echo "Then set trustProxy=true — see readme.txt step 5."