#!/usr/bin/env bash
# Idempotent installer for appletv-alexa on Raspberry Pi.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/appletv-alexa}"
cd "$APP_DIR"

echo "=== Creating Python virtualenv & installing dependencies ==="
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" -q

if [[ ! -f "$APP_DIR/skill_config.json" ]]; then
  cp "$APP_DIR/config.examples/skill_config.json.example" "$APP_DIR/skill_config.json"
  echo "Created default skill_config.json (fill in your Alexa Skill ID)."
fi

if [[ ! -f "$APP_DIR/favorites.json" ]]; then
  cp "$APP_DIR/config.examples/favorites.json.example" "$APP_DIR/favorites.json"
fi

echo "=== Installing systemd service ==="
sudo cp "$APP_DIR/deploy/appletv-alexa.service" /etc/systemd/system/appletv-alexa.service
sudo systemctl daemon-reload
sudo systemctl enable --now appletv-alexa.service
sudo systemctl restart appletv-alexa.service
sleep 2

sudo systemctl is-active appletv-alexa.service
curl -fsS http://127.0.0.1:8080/health && echo ""
echo "=== Install complete ==="
