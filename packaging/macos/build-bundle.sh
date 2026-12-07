#!/bin/bash
# Assemble Varimo.app around an already-built frozen tree.
#
# Input: VARIMO_BUNDLE (default ~/varimo-diagnosis-20261114/bundle/app) - must
# already contain bundle/, web/, variant_maker/ and variant_mcp/.
# Ad-hoc signed; public distribution still needs Developer ID + notarisation.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
src="${VARIMO_BUNDLE:-$HOME/varimo-diagnosis-20261114/bundle/app}"
out="${OUT_APP:-$here/Varimo.app}"
contents="$out/Contents"

test -x "$src/bundle/python/bin/python3" || { echo "no frozen tree at $src" >&2; exit 1; }
test -f "$src/web/server.js" || { echo "no built UI at $src/web" >&2; exit 1; }

rm -rf "$out"
mkdir -p "$contents/MacOS" "$contents/Resources"

cat > "$contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Varimo</string>
  <key>CFBundleDisplayName</key><string>Varimo</string>
  <key>CFBundleIdentifier</key><string>io.varimo.local</string>
  <key>CFBundleExecutable</key><string>Varimo</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>VarimoLeaseKeys</key><string>${VARIMO_LEASE_KEYS:-VARIMO_KEYS_PLACEHOLDER}</string>
</dict>
</plist>
PLIST

keys="${VARIMO_LEASE_KEYS:-}"
if [ -z "$keys" ] && [ -f "$src/lease-keys.json" ]; then
  keys="$(cat "$src/lease-keys.json")"
fi
if [ -n "$keys" ]; then
  python3 -c 'import sys; p=sys.argv[1]; t=open(p,encoding="utf-8").read(); open(p,"w",encoding="utf-8").write(t.replace("VARIMO_KEYS_PLACEHOLDER", sys.argv[2]))' "$contents/Info.plist" "$keys"
fi
swiftc -O -o "$contents/MacOS/Varimo" "$here/Varimo/main.swift"

# ditto preserves the executable bits the dylibs and runtimes need.
ditto "$src" "$contents/Resources/app"
rm -rf "$contents/Resources/app/.vmdata" "$contents/Resources/app/macos"

codesign --force --deep --sign - --timestamp=none "$out"
echo "built $out"
