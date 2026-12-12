#!/usr/bin/env bash
# Fetch the pinned upstream validator dependencies listed in checksums.lock
# into $PEPPOL_VALIDATOR_DIR (default /tmp/peppol-validator) and verify SHA-256.
# Exit 0 = all present and verified, 2 = download or checksum failure.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCK="${CHECKSUMS_LOCK:-$HERE/../checksums.lock}"
DEST="${PEPPOL_VALIDATOR_DIR:-/tmp/peppol-validator}"
mkdir -p "$DEST" || exit 2
status=0
while read -r sha name url; do
  case "$sha" in ''|'#'*) continue;; esac
  f="$DEST/$name"
  if [ ! -f "$f" ] || [ "$(sha256sum "$f" | cut -d' ' -f1)" != "$sha" ]; then
    echo "fetch  $name"
    curl -fsSL --retry 3 --max-time 600 -o "$f.part" "$url" || { echo "ERROR download failed: $url" >&2; rm -f "$f.part"; status=2; continue; }
    mv "$f.part" "$f"
  fi
  got="$(sha256sum "$f" | cut -d' ' -f1)"
  if [ "$got" != "$sha" ]; then echo "ERROR checksum mismatch: $name expected $sha got $got" >&2; status=2; else echo "ok     $name"; fi
done < "$LOCK"
exit $status
