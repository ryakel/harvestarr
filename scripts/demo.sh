#!/bin/sh
# Run Harvestarr against synthetic Sonarr and Radarr servers. Ctrl+C stops both.
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH=backend HARVESTARR_DEMO=true HARVESTARR_CONFIG_DIR="$PWD/.demo" HARVESTARR_STAGING_DIR="$PWD/.demo/staging"
mkdir -p "$HARVESTARR_STAGING_DIR"
.venv/bin/python -m devarr &
upstreams=$!
trap 'kill "$upstreams" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM
echo "Harvestarr demo: http://127.0.0.1:${HARVESTARR_PORT:-8790}${HARVESTARR_URL_BASE:-}"
.venv/bin/python -m harvestarr &
wait $!
