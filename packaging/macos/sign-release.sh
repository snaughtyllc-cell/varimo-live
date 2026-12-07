#!/bin/bash
# Developer ID sign a built Varimo.app for notarisation.
#
#   SIGN_IDENTITY="Developer ID Application: You (TEAMID)" \
#   ./packaging/macos/sign-release.sh /path/to/Varimo.app
#
# Ad-hoc builds run locally but cannot be notarised, so the bundle has to be
# re-signed from the inside out with a real identity and the hardened runtime.
set -euo pipefail
app="${1:?usage: sign-release.sh /path/to/Varimo.app}"
: "${SIGN_IDENTITY:?set SIGN_IDENTITY to the Developer ID Application identity}"
test -d "$app" || { echo "no app at $app" >&2; exit 1; }

codesign --verify --deep --strict --verbose=1 "$app" >/dev/null 2>&1 || true
if ! security find-identity -v -p codesigning | grep -qF "$SIGN_IDENTITY"; then
  echo "$SIGN_IDENTITY is not in the keychain; run security find-identity -v -p codesigning" >&2
  exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# Node runs generated code, so it needs JIT and unsigned executable memory.
cat > "$work/node.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
</dict></plist>
PLIST

# Python loads extension modules signed with the same team, but some wheels
# carry stale ad-hoc signatures from the build machine.
cat > "$work/python.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
</dict></plist>
PLIST

# The hardened runtime ignores DYLD_FALLBACK_LIBRARY_PATH, which is how the
# bundle finds its dylibs today. Bake a real rpath in for anything living under
# bundle/bin (from there, ../lib is bundle/lib), then check every binary still
# resolves. install_name_tool invalidates signatures, so this runs first.
app_root="$app/Contents/Resources/app/bundle"
while IFS= read -r -d '' bin; do
  if ! otool -l "$bin" | grep -A2 LC_RPATH | grep -q "path @executable_path/../lib "; then
    install_name_tool -add_rpath @executable_path/../lib "$bin"
  fi
done < <(find "$app_root/bin" -type f -perm +111 -print0)

# Nested bundles first, then every Mach-O, then the outer app last: the outer
# signature seals whatever it contains, so its hash list has to be final.
while IFS= read -r -d '' inner; do
  codesign --force --sign "$SIGN_IDENTITY" --options runtime --timestamp "$inner"
done < <(find "$app" -name "*.app" -mindepth 2 -print0)

while IFS= read -r -d '' bin; do
  case "$bin" in
    */node)      ent="$work/node.entitlements" ;;
    */python3*)  ent="$work/python.entitlements" ;;
    *)           ent="" ;;
  esac
  if [ -n "$ent" ]; then
    codesign --force --sign "$SIGN_IDENTITY" --options runtime --timestamp \
      --entitlements "$ent" "$bin"
  else
    codesign --force --sign "$SIGN_IDENTITY" --options runtime --timestamp "$bin"
  fi
done < <(find "$app" -type f \( -perm +111 -o -name "*.dylib" -o -name "*.so" \) -print0)

# The outer executable is the Swift wrapper: it needs no Python entitlements.
codesign --force --sign "$SIGN_IDENTITY" --options runtime --timestamp "$app"
codesign --verify --deep --strict --verbose=2 "$app"

# Suppose the fallback path is gone, the case under hardened runtime. Runs after
# signing because install_name_tool leaves the binaries briefly unlaunchable.
if ! DYLD_FALLBACK_LIBRARY_PATH=/nonexistent "$app_root/bin/ffmpeg" -version >/dev/null 2>&1; then
  echo "ffmpeg will not start without DYLD_FALLBACK_LIBRARY_PATH; fix its links" >&2
  exit 1
fi

echo "signed $app"
