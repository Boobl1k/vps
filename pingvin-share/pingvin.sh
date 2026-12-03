#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

ROOT="$(cd .. && pwd)"
NG="$ROOT/nginx"

MAX_UPLOAD_SIZE="${MAX_UPLOAD_SIZE:-0}"

echo "Pingvin Share domain: ${PINGVIN_DOMAIN}"

# 1. Register this service with the shared nginx (server block).
mkdir -p "$NG/conf.d" "$NG/certs.d"
envsubst '$PINGVIN_DOMAIN $MAX_UPLOAD_SIZE' < nginx.conf.template > "$NG/conf.d/pingvin.conf"

# 2. Register the cert request: a separate certificate for Pingvin Share.
printf 'CERT_NAME=pingvin\nDOMAINS="%s"\n' "$PINGVIN_DOMAIN" > "$NG/certs.d/pingvin.env"

# 3. Shared nginx up + issue/renew certs (webroot through nginx).
"$NG/nginx.sh"
"$NG/cert.sh"

# 4. Bring up Pingvin Share.
docker compose up -d

echo
echo "Pingvin Share: https://${PINGVIN_DOMAIN}/  (first visit — create the admin account)"