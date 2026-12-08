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
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/Payload"
cp -R "$app" "$work/Payload/"
bundle="$work/Payload/$(basename "$app")"
if [ -d "$bundle/PlugIns" ]; then
  for appex in "$bundle"/PlugIns/*.appex; do
    codesign --force --sign - --timestamp=none \
      --entitlements "$root/Config/OmniWidgets.entitlements" "$appex"
  done
fi
# Sanity checks: the widget extension carries the Live Activity / Dynamic
# Island UI, and the string catalogs must have produced both localizations.
echo "Bundle contents:"
for key in CFBundleIdentifier CFBundleShortVersionString MinimumOSVersion NSSupportsLiveActivities; do
  printf '  %s = %s\n' "$key" "$(/usr/libexec/PlistBuddy -c "Print :$key" "$bundle/Info.plist" 2>/dev/null)"
done
printf '  UIBackgroundModes = %s\n' "$(/usr/libexec/PlistBuddy -c "Print :UIBackgroundModes" "$bundle/Info.plist" 2>/dev/null | tr -d '\n ' )"
{ ls -d "$bundle"/PlugIns/*.appex "$bundle"/*.lproj "$bundle"/Metadata.appintents 2>/dev/null || true; } | sed "s#$bundle/#  #"
appex="$bundle/PlugIns/OmniWidgets.appex"
[ -d "$appex" ] || { echo "error: OmniWidgets.appex is missing from the app bundle"; exit 1; }
printf '  OmniWidgets extension point = %s\n' "$(/usr/libexec/PlistBuddy -c "Print :NSExtension:NSExtensionPointIdentifier" "$appex/Info.plist" 2>/dev/null)"
[ -d "$bundle/zh-Hant.lproj" ] || { echo "error: zh-Hant.lproj (Traditional Chinese) is missing from the app bundle"; exit 1; }
[ -d "$bundle/Metadata.appintents" ] && [ -n "$(ls -A "$bundle/Metadata.appintents")" ] || {
  echo "error: compiled App Intents metadata is missing"; exit 1;
}
python3 "$root/scripts/check-entitlements.py" "$(basename "$out")" "$entitlements" "$root/Config/OmniWidgets.entitlements"
codesign --force --sign - --timestamp=none --entitlements "$entitlements" "$bundle"
codesign --verify --deep --strict "$bundle"
echo "Embedded entitlements:"
codesign -d --entitlements - --xml "$bundle" 2>/dev/null | plutil -p - || true
mkdir -p "$(dirname "$out")"
out_abs="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"
rm -f "$out_abs"
(cd "$work" && zip -qry "$out_abs" Payload)
ls -lh "$out_abs"
