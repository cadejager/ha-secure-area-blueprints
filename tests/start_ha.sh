#!/bin/sh
# Start a throwaway Home Assistant for the scenario tests, with this repo's
# blueprints mounted read-only. Works with podman or docker.
set -e
cd "$(dirname "$0")/.."
REPO="$(pwd)"
ENGINE="$(command -v podman || command -v docker)"
IMAGE="${HA_IMAGE:-ghcr.io/home-assistant/home-assistant:stable}"

"$ENGINE" rm -f ha-sa-test >/dev/null 2>&1 || true
"$ENGINE" run -d --name ha-sa-test \
  -p 127.0.0.1:18123:8123 \
  -v "$REPO/tests/ha-config:/config" \
  -v "$REPO/blueprints/automation/secure_areas:/config/blueprints/automation/secure_areas:ro" \
  "$IMAGE" >/dev/null

printf 'Waiting for Home Assistant'
for _ in $(seq 1 100); do
  if curl -fs -o /dev/null http://127.0.0.1:18123/manifest.json; then
    echo ' ready on http://127.0.0.1:18123'
    exit 0
  fi
  printf '.'
  sleep 3
done
echo ' timed out' >&2
exit 1
