#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
exec .venv/bin/uvicorn server:app \
  --host 127.0.0.1 \
  --port 4321 \
  --proxy-headers \
  --forwarded-allow-ips '*'
