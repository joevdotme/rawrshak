#!/usr/bin/env bash
# Grab the Bluetooth HCI snoop log from the phone via `adb bugreport`.
#   scripts/snoop_pull.sh captures/<ts>
set -euo pipefail

out=${1:?output dir}
ADB=${ADB:-adb.exe}
mkdir -p "$out"

topath() { if [[ $ADB == *.exe ]]; then wslpath -w "$1"; else echo "$1"; fi; }

echo "Collecting bugreport (takes a minute or two)..."
"$ADB" bugreport "$(topath "$out/bugreport.zip")"

log=$(unzip -Z1 "$out/bugreport.zip" | grep -E 'btsnoop_hci\.log(\.last)?$' | grep -v '\.last$' | head -1 || true)
if [[ -z $log ]]; then
  log=$(unzip -Z1 "$out/bugreport.zip" | grep -iE 'btsnoop' | head -1 || true)
fi
if [[ -z $log ]]; then
  echo "No btsnoop log in the bugreport. Is 'Enable Bluetooth HCI snoop log' on (set to Enabled, not Filtered)," >&2
  echo "and did you toggle Bluetooth off/on after enabling it?" >&2
  exit 1
fi
unzip -o -j -q "$out/bugreport.zip" "$log" -d "$out"
[[ $(basename "$log") == btsnoop_hci.log ]] || mv -f "$out/$(basename "$log")" "$out/btsnoop_hci.log"
rm -f "$out/bugreport.zip"
echo "Saved $out/btsnoop_hci.log"
