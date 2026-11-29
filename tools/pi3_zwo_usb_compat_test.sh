#!/bin/sh
set -eu

MODE="${1:-apply}"
CMDLINE=/boot/firmware/cmdline.txt
BACKUP=/boot/firmware/cmdline.txt.before-zwo-fiq-test
SETTING=dwc_otg.fiq_fsm_enable=0

test "$(id -u)" -eq 0 || {
    echo "This test must run through sudo." >&2
    exit 1
}
test -f "$CMDLINE" || {
    echo "Missing $CMDLINE" >&2
    exit 1
}

case "$MODE" in
    apply)
        if ! test -f "$BACKUP"; then
            cp -p "$CMDLINE" "$BACKUP"
            echo "Saved boot-command backup: $BACKUP"
        fi
        if grep -qw "$SETTING" "$CMDLINE"; then
            echo "Pi 3 USB compatibility setting is already present."
        else
            temporary=$(mktemp)
            trap 'rm -f "$temporary"' EXIT
            awk -v setting="$SETTING" '{printf "%s %s\n", $0, setting}' \
                "$CMDLINE" >"$temporary"
            cat "$temporary" >"$CMDLINE"
            echo "Applied reversible Pi 3 USB compatibility setting: $SETTING"
        fi
        ;;
    rollback)
        test -f "$BACKUP" || {
            echo "Rollback backup does not exist: $BACKUP" >&2
            exit 1
        }
        cp -p "$BACKUP" "$CMDLINE"
        echo "Restored original boot command from $BACKUP"
        ;;
    *)
        echo "Usage: $0 apply|rollback" >&2
        exit 2
        ;;
esac

echo "Resulting boot command contains:"
grep -o 'dwc_otg\.fiq_fsm_enable=[^ ]*' "$CMDLINE" || echo "default FIQ FSM setting"
sync
echo "Rebooting Raspberry Pi to apply the USB-controller setting."
systemctl reboot
