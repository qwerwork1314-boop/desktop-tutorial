#!/usr/bin/env bash
# Packages a built Omni.app into an .ipa for sideloading.
#   scripts/package-ipa.sh <path/to/Omni.app> <app.entitlements> <output.ipa>
#
# The bundle is ad-hoc signed ("-") with its entitlements embedded so that
# re-signing tools (Sideloadly, SideStore, AltStore) can read which
# capabilities the app needs. They replace this signature with one from your
# Apple ID when they install the app.
set -euo pipefail
app="$1"; entitlements="$2"; out="$3"
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
mkdir -p "$work/Payload"
cp -R "$app" "$work/Payload/"
bundle="$work/Payload/$(basename "$app")"
if [ -d "$bundle/PlugIns" ]; then
  for appex in "$bundle"/PlugIns/*.appex; do
    codesign --force --sign - --timestamp=none \
      --entitlements "$root/Config/OmniWidgets.entitlements" "$appex"
  done
fi
codesign --force --sign - --timestamp=none --entitlements "$entitlements" "$bundle"
codesign --verify --deep --strict "$bundle" || true
echo "Embedded entitlements:"
codesign -d --entitlements - --xml "$bundle" 2>/dev/null | plutil -p - || true
mkdir -p "$(dirname "$out")"
out_abs="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"
rm -f "$out_abs"
(cd "$work" && zip -qry "$out_abs" Payload)
rm -rf "$work"
ls -lh "$out_abs"
