#!/bin/bash
# Build Varimo.app beside the source. Ad-hoc signed: runs locally without a
# Gatekeeper prompt. Public distribution still needs a Developer ID + notarisation.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/Varimo.app"
contents="$out/Contents"

rm -rf "$out"
mkdir -p "$contents/MacOS" "$contents/Resources"

cat > "$contents/Info.plist" <<'PLIST'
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
</dict>
</plist>
PLIST

swiftc -O -o "$contents/MacOS/Varimo" "$here/Varimo/main.swift"
codesign --force --sign - --timestamp=none "$out"
echo "built $out"
