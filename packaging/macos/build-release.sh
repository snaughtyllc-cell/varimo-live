#!/bin/bash
# Build a distributable Varimo.app that renews against the hosted licence
# service instead of a local key.
#
#   VARIMO_LICENCE_SERVER=https://licence.example \
#   VARIMO_LICENCE_KEY_PEM=/secure/path/lease-key.pem \
#   OUT_APP=~/Desktop/Varimo.app ./packaging/macos/build-release.sh
#
# The public half is baked in; the private key is NOT shipped.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

: "${VARIMO_LICENCE_SERVER:?set the hosted licence service URL}"
: "${VARIMO_LICENCE_KEY_PEM:?point at the service lease key PEM}"
: "${VARIMO_BUNDLE:?set VARIMO_BUNDLE to the frozen app tree}"

test -f "$VARIMO_LICENCE_KEY_PEM" || { echo "no key at $VARIMO_LICENCE_KEY_PEM" >&2; exit 1; }
case "$VARIMO_LICENCE_SERVER" in
  https://*) ;;
  *) echo "warning: $VARIMO_LICENCE_SERVER is not https" >&2 ;;
esac

keyfile="$(mktemp)"
pubfile="$(mktemp)"
trap 'rm -f "$keyfile" "$pubfile"' EXIT
cp "$VARIMO_LICENCE_KEY_PEM" "$keyfile"
# The build embeds the public half only; strip the private key from the tree.
python3 - "$keyfile" >"$pubfile" <<'PYPUB'
import base64, sys
from cryptography.hazmat.primitives import serialization
key = serialization.load_pem_private_key(open(sys.argv[1], "rb").read(), password=None)
raw = key.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)
print('{"k1": "' + base64.urlsafe_b64encode(raw).decode().rstrip("=") + '"}')
PYPUB
pub="$(cat "$pubfile")"

VARIMO_BUNDLE="$VARIMO_BUNDLE" VARIMO_LICENCE_SERVER="$VARIMO_LICENCE_SERVER" \
  VARIMO_LEASE_KEYS="$pub" \
  OUT_APP="${OUT_APP:-$here/Varimo.app}" bash "$here/build-bundle.sh" >/dev/null

python3 - "$pub" "${OUT_APP:-$here/Varimo.app}/Contents/Info.plist" <<'PYSUB'
import sys
keys, path = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
start = text.index("<key>VarimoLeaseKeys</key><string>") + len("<key>VarimoLeaseKeys</key><string>")
end = text.index("</string>", start)
open(path, "w", encoding="utf-8").write(text[:start] + keys + text[end:])
PYSUB
rm -f "${OUT_APP:-$here/Varimo.app}/Contents/Resources/app/lease-key.pem"
echo "built ${OUT_APP:-$here/Varimo.app} -> $VARIMO_LICENCE_SERVER"
