#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -f ".env.deploy" ]; then
  echo "ERROR: .env.deploy not found. Copy .env.deploy.example to .env.deploy and fill in secrets." >&2
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
else
  echo "ERROR: Neither 'docker compose' nor 'docker-compose' is available." >&2
  exit 1
fi

mkdir -p deploy/data

WEB_PORT="$(grep -E '^WEB_PORT=' .env.deploy | tail -n 1 | cut -d '=' -f 2- | tr -d '\r"' | xargs || true)"
WEB_PORT="${WEB_PORT:-80}"

echo ">>> Building and starting TripAgent services..."
"${COMPOSE_CMD[@]}" --env-file .env.deploy up -d --build

HEALTH_URL="http://127.0.0.1:${WEB_PORT}/api/v1/health"
echo ">>> Waiting for health check at ${HEALTH_URL}..."

for i in $(seq 1 30); do
  if command -v curl >/dev/null 2>&1; then
    if HEALTH_JSON="$(curl -fsS --max-time 3 "$HEALTH_URL" 2>/dev/null)"; then
      echo ">>> Health check passed:"
      echo "$HEALTH_JSON"
      "${COMPOSE_CMD[@]}" --env-file .env.deploy ps
      exit 0
    fi
  elif command -v wget >/dev/null 2>&1; then
    if HEALTH_JSON="$(wget -qO- --timeout=3 "$HEALTH_URL" 2>/dev/null)"; then
      echo ">>> Health check passed:"
      echo "$HEALTH_JSON"
      "${COMPOSE_CMD[@]}" --env-file .env.deploy ps
      exit 0
    fi
  fi
  sleep 2
done

echo "ERROR: Health check timed out at ${HEALTH_URL}" >&2
"${COMPOSE_CMD[@]}" --env-file .env.deploy logs --tail=60
exit 1
