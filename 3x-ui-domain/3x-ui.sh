#!/bin/bash
set -e
cd "$(dirname "$0")"
set -a; source .env; set +a

ROOT="$(cd .. && pwd)"
NG="$ROOT/nginx"

echo "Server domain: ${SERVER_DOMAIN}"
echo "Admin domain: ${ADMIN_DOMAIN}"
echo "Subscription domain: ${SUBSCRIPTION_DOMAIN}"

# 1. Register this service with the shared nginx (server blocks + static page).
mkdir -p "$NG/conf.d" "$NG/certs.d" "$NG/html"
envsubst '$ADMIN_DOMAIN $SUBSCRIPTION_DOMAIN' < nginx.conf.template > "$NG/conf.d/xui.conf"
cp borscht.html "$NG/html/borscht.html"

# 2. Register the cert request: one certificate for the whole 3x-ui system.
DOMAINS="$(printf '%s\n' "$SERVER_DOMAIN" "$ADMIN_DOMAIN" "$SUBSCRIPTION_DOMAIN" | awk 'NF && !seen[$0]++' | tr '\n' ' ')"
printf 'CERT_NAME=xui\nDOMAINS="%s"\n' "$DOMAINS" > "$NG/certs.d/xui.env"

# 3. Shared nginx up + issue/renew certs (webroot through nginx).
"$NG/nginx.sh"
"$NG/cert.sh"

# 4. Bring up 3x-ui and seed settings.
docker compose up -d
sleep 5
docker compose down
sudo apt install sqlite3 -y
envsubst < ./settings.sql | sudo sqlite3 ./3x_db/x-ui.db
docker compose up -d

echo
echo "Panel: https://${ADMIN_DOMAIN}  (default admin/admin — change it!)"
echo "Inbound VLESS/Reality on 443: set fallback dest = shared_nginx:8443, xver = 1"
