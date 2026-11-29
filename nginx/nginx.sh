#!/bin/bash
# Bring up the single shared nginx. Idempotent — safe to re-run after adding a
# service (it reloads to pick up new conf.d snippets and certs).
set -e
cd "$(dirname "$0")"

[ -f .env ] && { set -a; source .env; set +a; }
MODE="${MODE:-direct}"

# shared docker network for nginx <-> backends (no published backend ports)
docker network inspect proxy-net >/dev/null 2>&1 || docker network create proxy-net

mkdir -p conf.d certs.d certs webroot html

# Bootstrap placeholder certs so nginx can start its TLS listeners before the
# real certificates are issued via webroot. cert.sh replaces them afterwards.
shopt -s nullglob
for f in certs.d/*.env; do
  (
    source "$f"
    if [ ! -f "certs/$CERT_NAME/cert.crt" ]; then
      mkdir -p "certs/$CERT_NAME"
      first="$(echo $DOMAINS | awk '{print $1}')"
      openssl req -x509 -nodes -newkey rsa:2048 -days 1 \
        -keyout "certs/$CERT_NAME/key.key" \
        -out "certs/$CERT_NAME/cert.crt" \
        -subj "/CN=$first" 2>/dev/null
      chmod 600 "certs/$CERT_NAME/key.key"
    fi
  )
done

if [ "$MODE" = "xui" ]; then
  # 3x-ui owns host 443; nginx only publishes 80 and receives xray fallback on 8443.
  docker compose up -d
else
  # No 3x-ui here: nginx owns host 80 + 443.
  docker compose -f docker-compose.yml -f docker-compose.direct.yml up -d
fi

docker exec shared_nginx nginx -s reload || true
