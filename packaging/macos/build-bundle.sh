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
  <key>LSMultipleInstancesProhibited</key><true/>
  <key>VarimoLeaseKeys</key><string>${VARIMO_LEASE_KEYS:-VARIMO_KEYS_PLACEHOLDER}</string>
  <key>VarimoLicenceServer</key><string>${VARIMO_LICENCE_SERVER:-}</string>
</dict>
</plist>
PLIST

# The signing key must ship with the app: lease verification uses its public
# half, and the embedded map has to match it or every lease reads as forged.
# A production build takes VARIMO_LEASE_KEY_PEM from outside the bundle.
keys="${VARIMO_LEASE_KEYS:-}"
if [ -z "$keys" ]; then
  if [ -n "${VARIMO_LEASE_KEY_PEM:-}" ] && [ ! -f "$src/lease-key.pem" ]; then
    cp "$VARIMO_LEASE_KEY_PEM" "$src/lease-key.pem"
  fi
  if [ -f "$src/lease-key.pem" ]; then
    keys="$(python3 - "$src/lease-key.pem" <<'PYPUB'
import base64, sys
from cryptography.hazmat.primitives import serialization
key = serialization.load_pem_private_key(open(sys.argv[1], "rb").read(), password=None)
raw = key.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)
print('{"k1": "' + base64.urlsafe_b64encode(raw).decode().rstrip("=") + '"}')
PYPUB
)"
  fi
fi
if [ -n "$keys" ]; then
  python3 -c 'import sys; p=sys.argv[1]; t=open(p,encoding="utf-8").read(); open(p,"w",encoding="utf-8").write(t.replace("VARIMO_KEYS_PLACEHOLDER", sys.argv[2]))' "$contents/Info.plist" "$keys"
fi
swiftc -O -o "$contents/MacOS/Varimo" "$here/Varimo/main.swift"

# Stale .pyc from the dev tree can shadow edited .py inside the app; drop them.
find "$src/variant_maker" "$src/variant_mcp" -name __pycache__ -type d -prune -exec rm -rf {} +

# ditto preserves the executable bits the dylibs and runtimes need.
ditto "$src" "$contents/Resources/app"
rm -rf "$contents/Resources/app/.vmdata" "$contents/Resources/app/macos"

codesign --force --deep --sign - --timestamp=none "$out"
echo "built $out"
