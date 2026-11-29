#!/bin/bash
# certbot deploy-hook: runs after every issuance/renewal.
# $RENEWED_LINEAGE = /etc/letsencrypt/live/<cert-name>  (cert-name == system name)
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
NAME="$(basename "$RENEWED_LINEAGE")"
CERT_DIR="$DIR/certs/$NAME"

mkdir -p "$CERT_DIR"
cp "$RENEWED_LINEAGE/fullchain.pem" "$CERT_DIR/cert.crt"
cp "$RENEWED_LINEAGE/privkey.pem" "$CERT_DIR/key.key"
chmod 600 "$CERT_DIR/key.key"

# pick up the renewed cert without dropping active connections
docker exec shared_nginx nginx -s reload || true

# xray keeps the cert in memory, so inbound protocols that terminate TLS inside
# 3x-ui (Trojan / VLESS-TLS, /app/cert) need a restart to load the renewed cert.
if [ "$NAME" = "xui" ]; then
  docker restart 3xui_app || true
fi
