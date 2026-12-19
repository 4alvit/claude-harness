#!/usr/bin/env bash
# User-level install helper for the Harness Device Agent on Linux.
# Usage: bash agent/linux/install.sh [--enable]
# Creates a systemd user unit and a desktop launcher entry; does not use sudo.
# The agent runs in the current graphical session and needs Python 3.9+.
set -eu

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
agent="$repo_root/bin/harness-agent"
if [[ ! -f "$agent" ]]; then
  echo "bin/harness-agent was not found under $repo_root" >&2
  exit 1
fi

python="${PYTHON:-python3}"
if ! command -v "$python" >/dev/null 2>&1; then
  echo "Python 3.9+ is required (python3 was not found)." >&2
  exit 1
fi
version="$("$python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
major="${version%%.*}"
minor="${version#*.}"
if [[ "$major" -lt 3 ]] || { [[ "$major" -eq 3 ]] && [[ "$minor" -lt 9 ]]; }; then
  echo "Python 3.9+ is required; found $version" >&2
  exit 1
fi

if [[ "${XDG_SESSION_TYPE:-}" = "wayland" ]] && [[ -z "${DISPLAY:-}" ]]; then
  echo "Warning: a Wayland session without DISPLAY is not supported; enable XWayland or log into an X11 session." >&2
fi

unit_dir="$HOME/.config/systemd/user"
app_dir="$HOME/.local/share/applications"
mkdir -p "$unit_dir" "$app_dir"

unit_file="$unit_dir/harness-device-agent.service"
{
  echo "[Unit]"
  echo "Description=Harness Device Agent"
  echo "After=graphical-session.target"
  echo ""
  echo "[Service]"
  echo "Type=simple"
  echo "WorkingDirectory=\"$repo_root\""
  echo "Environment=PYTHONUNBUFFERED=1"
  echo "ExecStart=\"$python\" \"$agent\" run"
  echo "Restart=on-failure"
  echo "RestartSec=5"
  echo ""
  echo "[Install]"
  echo "WantedBy=default.target"
} > "$unit_file"

desktop_file="$app_dir/harness-device-agent.desktop"
{
  echo "[Desktop Entry]"
  echo "Type=Application"
  echo "Name=Harness Device Agent"
  echo "Comment=Act on behalf of the Harness on this desktop"
  echo "Exec=\"$python\" \"$agent\" status"
  echo "Terminal=true"
  echo "Categories=Utility;"
} > "$desktop_file"
chmod 644 "$unit_file" "$desktop_file"

echo "systemd user unit: $unit_file"
echo "desktop entry:     $desktop_file"
echo "Pair this device:  $python $agent register --hub https://your-hub.example"
echo "Start after pairing: $python $agent run"
if [[ "${1:-}" = "--enable" ]]; then
  systemctl --user daemon-reload
  systemctl --user enable --now harness-device-agent.service
  echo "Service enabled and started: systemctl --user status harness-device-agent"
else
  echo "To start at login: systemctl --user daemon-reload && systemctl --user enable --now harness-device-agent.service"
fi
echo "Requirements: X11 or XWayland session (DISPLAY set), libX11; virtual cursor needs libXext SHAPE."
