#!/bin/sh
set -eu

PROJECT_DIR="${TELESCOPE_OPTICAL_TRACKING_CONTROL_DIR:-${TELESCOPE_CONTROL_DIR:-$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)}}"
VENV_DIR="${TELESCOPE_OPTICAL_TRACKING_CONTROL_VENV:-${TELESCOPE_CONTROL_VENV:-$PROJECT_DIR/.venv}}"
TELESCOPE_HOST="${CELESTRON_TELESCOPE_HOST:-192.168.1.231}"
BRIDGE_DIR="${CELESTRON_PROJECT_DIR:-$HOME/celestron-telescope-network-control}"
if [ -f "$BRIDGE_DIR/connection_profiles.py" ]; then
    PROFILE_ROUTE=$("$VENV_DIR/bin/python" "$BRIDGE_DIR/connection_profiles.py" route)
    read -r CELESTRON_PROFILE_ID TELESCOPE_HOST SCOPE_PORT SCOPE_TRANSPORT <<EOF
$PROFILE_ROUTE
EOF
    export CELESTRON_PROFILE_ID
fi
CAMERA_SOURCE="${TELESCOPE_CAMERA_SOURCE:-auto}"
CAMERA_DEVICE="${TELESCOPE_CAMERA_DEVICE:-auto}"
CAMERA_WIDTH="${TELESCOPE_CAMERA_WIDTH:-640}"
CAMERA_HEIGHT="${TELESCOPE_CAMERA_HEIGHT:-480}"
CAMERA_FPS="${TELESCOPE_CAMERA_FPS:-20}"
LOCAL_IP=$(/usr/bin/ip -4 route get "$TELESCOPE_HOST" 2>/dev/null | /usr/bin/awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}' || true)
if [ -z "$LOCAL_IP" ]; then
    # HTTP must still start when Wi-Fi/DHCP or the telescope route is late.
    # The dashboard's route monitor replaces this fallback automatically.
    LOCAL_IP="127.0.0.1"
    echo "Telescope route is not ready; starting the dashboard with a loopback motor placeholder." >&2
fi

cd "$PROJECT_DIR"
export PYTHONPATH="$PROJECT_DIR"
mkdir -p "$PROJECT_DIR/logs"
if ! "$VENV_DIR/bin/python" "$PROJECT_DIR/tools/runtime_preflight.py" --json \
        --output "$PROJECT_DIR/logs/runtime-preflight.json"; then
    echo "Runtime preflight reported blocked requirements; attempting dashboard startup so its recovery UI remains available." >&2
fi
exec "$VENV_DIR/bin/python" "$PROJECT_DIR/tools/vision_dashboard.py" \
    --mode live-run --source "$CAMERA_SOURCE" --device "$CAMERA_DEVICE" \
    --width "$CAMERA_WIDTH" --height "$CAMERA_HEIGHT" --fps "$CAMERA_FPS" \
    --hil-host "$LOCAL_IP" --hil-port 2000 --hil-route-target "$TELESCOPE_HOST" \
    --hil-envelope-degrees 0 --hil-display-span-degrees 5 \
    --hil-dispatch-rate-hz 4 --host 0.0.0.0 --allow-lan --port 8000 \
    --log-directory "$PROJECT_DIR/logs/live-optical"

