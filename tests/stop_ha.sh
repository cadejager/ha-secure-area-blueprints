#!/bin/sh
# Stop and remove the test Home Assistant. Pass --clean to also delete its
# state (users, auth token, database) so the next start is fresh.
ENGINE="$(command -v podman || command -v docker)"
"$ENGINE" rm -f ha-sa-test >/dev/null 2>&1 || true
if [ "$1" = "--clean" ]; then
  cd "$(dirname "$0")"
  rm -rf ha-config/.storage ha-config/blueprints ha-config/home-assistant* \
    ha-config/.HA_VERSION ha-config/.ha_run.lock ha-config/deps ha-config/tts _auth.json
fi
