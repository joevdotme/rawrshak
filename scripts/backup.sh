#!/usr/bin/env bash
# Guided backup of the DIY images currently on the mask.
# The mask can't send images back, so we capture them as the app re-sends them over Bluetooth.
set -euo pipefail
cd "$(dirname "$0")/.."

ts=$(date +%Y%m%d-%H%M%S)
cap="captures/$ts"
dest="backups/$ts"

echo "== Step 1/3: count DIY images on the mask (phone app must be disconnected / closed)"
if scripts/win.sh run python -m mask check; then :; else
  echo "(couldn't check; continuing - the snoop capture is what matters)"
fi

cat <<'EOF'

== Step 2/3: on the phone
  1. Developer options -> "Enable Bluetooth HCI snoop log" -> Enabled (not Filtered)
  2. Turn Bluetooth off and on again (starts a fresh log)
  3. Open Shining Mask, connect to the mask, go to the DIY section and send
     EVERY saved DIY image to the mask, one at a time, in the order you want them back.
  4. Close the app.
EOF
read -r -p "Press Enter when done... "

echo "== Step 3/3: pull + decode the log"
scripts/snoop_pull.sh "$cap"
ln -sfn "$ts" captures/latest
uv run python -m mask.snoop "$cap/btsnoop_hci.log" --quiet --out "$dest"
ln -sfn "$ts" backups/latest
echo
echo "Backup saved to $dest (backups/latest). Roll back any time with: make restore"
