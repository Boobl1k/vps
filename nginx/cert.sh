#!/bin/bash
# Shared certificate logic: one certificate per system (certs.d/<name>.env).
# Issuance AND renewal go through nginx via webroot (HTTP-01 on port 80), so
# port 80 never has to be freed and renewal works while nginx is running.
set -e
cd "$(dirname "$0")"

command -v certbot >/dev/null 2>&1 || sudo apt-get install -y certbot

mkdir -p webroot certs
HOOK="$PWD/copy_certs.sh"
chmod +x "$HOOK"

shopt -s nullglob
for f in certs.d/*.env; do
  (
    source "$f"
    args=""
    for d in $DOMAINS; do args="$args -d $d"; done
    sudo certbot certonly \
      --webroot -w "$PWD/webroot" \
      --cert-name "$CERT_NAME" \
      $args \
      --deploy-hook "$HOOK" \
      --keep-until-expiring \
      --non-interactive \
      --agree-tos \
      --register-unsafely-without-email \
      --expand
  )
done
