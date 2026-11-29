#!/bin/bash
cd "$(dirname "$0")"
[ -f .env ] && { set -a; source .env; set +a; }
if [ "${MODE:-direct}" = "xui" ]; then
  docker compose down
else
  docker compose -f docker-compose.yml -f docker-compose.direct.yml down
fi
