#!/bin/bash
# Pull new commits for LangrisserBot; restart only when code or deps change.
# Image-only changes need no restart: /build lists builds/ on every call.
set -euo pipefail
cd /home/susanokevin29/LangrisserBot
git fetch -q origin main
if [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ]; then
  exit 0
fi
changed=$(git diff --name-only HEAD origin/main)
git pull --ff-only -q origin main
echo "Updated to $(git log --oneline -1)"
if echo "$changed" | grep -qx 'requirements.txt'; then
  venv/bin/pip install -q -r requirements.txt
fi
if echo "$changed" | grep -qE '\.py$|^requirements\.txt$'; then
  # Same user as the bot; Restart=always brings it back on the new code (no sudo needed).
  kill "$(systemctl show -p MainPID --value langrisser-bot)"
  echo "Restarted langrisser-bot"
fi
