#!/usr/bin/env bash
# Patch the app so it trusts user CAs (mitmproxy), then re-sign every split with one key.
#   scripts/patch_apk.sh apk/original apk/patched
set -euo pipefail

src=${1:?original apk dir}
out=${2:?output dir}
root=$(cd "$(dirname "$0")/.." && pwd)
apktool="$root/tools/apktool"
keystore="$root/apk/debug.keystore"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

[[ -x $apktool ]] || { echo "apktool missing; run make packages" >&2; exit 1; }
base="$src/base.apk"
[[ -f $base ]] || base=$(ls "$src"/*.apk | head -1)

if [[ ! -f $keystore ]]; then
  keytool -genkeypair -keystore "$keystore" -storepass android -keypass android \
    -alias rawrshak -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=rawrshak" >/dev/null
fi

echo "Decoding $(basename "$base")"
"$apktool" d -f -s -o "$work/base" "$base" >/dev/null   # -s: keep classes.dex untouched
mkdir -p "$work/base/res/xml"
cp "$root/scripts/network_security_config.xml" "$work/base/res/xml/network_security_config.xml"
manifest="$work/base/AndroidManifest.xml"
if grep -q 'android:networkSecurityConfig=' "$manifest"; then
  sed -i -E 's#android:networkSecurityConfig="[^"]*"#android:networkSecurityConfig="@xml/network_security_config"#' "$manifest"
else
  sed -i -E '0,/<application /s#<application #<application android:networkSecurityConfig="@xml/network_security_config" #' "$manifest"
fi
# Debuggable makes later poking (run-as, Frida) easier.
grep -q 'android:debuggable=' "$manifest" || \
  sed -i -E '0,/<application /s#<application #<application android:debuggable="true" #' "$manifest"

echo "Rebuilding"
"$apktool" b -o "$work/base-unsigned.apk" "$work/base" >/dev/null

rm -rf "$out"; mkdir -p "$out"
sign() {  # in out
  zipalign -f -p 4 "$1" "$work/aligned.apk"
  apksigner sign --ks "$keystore" --ks-pass pass:android --key-pass pass:android \
    --out "$2" "$work/aligned.apk"
}
sign "$work/base-unsigned.apk" "$out/$(basename "$base")"
for split in "$src"/*.apk; do
  [[ $split == "$base" ]] && continue
  echo "Re-signing $(basename "$split")"
  sign "$split" "$out/$(basename "$split")"
done
rm -f "$out"/*.idsig
echo "Patched APKs in $out"
