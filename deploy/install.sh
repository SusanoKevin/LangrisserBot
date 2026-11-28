#!/bin/bash
# Install the auto-update timer on the VM. Run from the repo root: sudo bash deploy/install.sh
set -euo pipefail
dir=$(dirname "$0")
install -m 755 "$dir/langrisser-update.sh" /usr/local/bin/langrisser-update.sh
install -m 644 "$dir/langrisser-update.service" "$dir/langrisser-update.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now langrisser-update.timer
