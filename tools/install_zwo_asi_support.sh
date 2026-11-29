#!/bin/sh
set -eu

PROJECT_DIR=${TELESCOPE_OPTICAL_PROJECT_DIR:-$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)}
VENV=${TELESCOPE_OPTICAL_VENV:-$PROJECT_DIR/.venv}
SDK_SOURCE=${ZWO_ASI_SDK_SOURCE:-}

if [ -z "$SDK_SOURCE" ]; then
    case "$(uname -m)" in
        aarch64|arm64) sdk_arch=armv8 ;;
        armv7*) sdk_arch=armv7 ;;
        armv6*) sdk_arch=armv6 ;;
        x86_64|amd64) sdk_arch=x64 ;;
        i?86) sdk_arch=x86 ;;
        *) echo "Unsupported SDK architecture: $(uname -m)" >&2; exit 1 ;;
    esac
    SDK_SOURCE=$(find "$HOME/src" -path "*/indi-3rdparty/libasi/$sdk_arch/libASICamera2.bin" \
        -type f -print -quit 2>/dev/null || true)
fi

if [ ! -x "$VENV/bin/python" ] || [ ! -f "$SDK_SOURCE" ]; then
    echo "The project venv or matching ASI SDK library was not found." >&2
    echo "Set TELESCOPE_OPTICAL_VENV and ZWO_ASI_SDK_SOURCE if needed." >&2
    exit 1
fi

"$VENV/bin/python" -m pip install 'zwoasi==0.2.0'

sudo install -m 0644 "$SDK_SOURCE" /usr/local/lib/libASICamera2.so
sudo install -m 0644 "$PROJECT_DIR/deploy/99-zwo-asi.rules" \
    /etc/udev/rules.d/99-zwo-asi.rules
sudo ldconfig
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=03c3

echo "ZWO ASI support installed. Reconnect the camera or refresh the dashboard camera list."
