#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

ROOT="$(cd .. && pwd)"
NG="$ROOT/nginx"

echo "WebSpeak domain: ${WEBSPEAK_DOMAIN}"

# 1. Register this service with the shared nginx (server blocks).
mkdir -p "$NG/conf.d" "$NG/certs.d"
envsubst '$WEBSPEAK_DOMAIN' < nginx.conf.template > "$NG/conf.d/webspeak.conf"

# 2. Register the cert request: a separate certificate for WebSpeak.
printf 'CERT_NAME=webspeak\nDOMAINS="%s"\n' "$WEBSPEAK_DOMAIN" > "$NG/certs.d/webspeak.env"

# 3. Shared nginx up + issue/renew certs (webroot through nginx).
"$NG/nginx.sh"
"$NG/cert.sh"

# 4. Bring up WebSpeak.
docker compose up -d

echo
echo "WebSpeak: https://${WEBSPEAK_DOMAIN}/admin  (default admin/admin — change it!)"
