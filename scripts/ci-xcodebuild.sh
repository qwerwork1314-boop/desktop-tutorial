#!/usr/bin/env bash
# Runs xcodebuild, keeps the full log, and prints a compact error summary
# (with a few lines of context) when the build fails.
#   scripts/ci-xcodebuild.sh <log-name> <xcodebuild args...>
set -uo pipefail
name="$1"; shift
log_dir="${RUNNER_TEMP:-/tmp}/xcodebuild-logs"
mkdir -p "$log_dir"
log="$log_dir/$name.log"
echo "xcodebuild $*"
xcodebuild "$@" > "$log" 2>&1
status=$?
grep -E "^\*\* .* (SUCCEEDED|FAILED) \*\*" "$log" || true
# Warnings in this repository's sources (not SDKs or packages from elsewhere).
root="${GITHUB_WORKSPACE:-$(pwd)}"
echo "::group::Warnings in project sources ($name)"
grep -E "^/.*\.swift:[0-9]+:[0-9]+: warning:" "$log" | grep -F "$root/" | sed "s#$root/##" | sort -u | head -n 150 || true
echo "::endgroup::"
if [ $status -ne 0 ]; then
  echo "::group::Errors ($name)"
  grep -n -E "(error|fatal error):" "$log" | sed -E 's/^([0-9]+):/\1 /' | head -n 150
  echo "::endgroup::"
  echo "::group::Error context ($name)"
  grep -n -B2 -A6 -E "^/.*: error:" "$log" | head -n 400
  echo "::endgroup::"
  echo "::group::Log tail ($name)"
  tail -n 60 "$log"
  echo "::endgroup::"
  # Surface each compiler error as an annotation.
  grep -E "^/.*:[0-9]+:[0-9]+: error:" "$log" | sort -u | head -n 50 | while IFS= read -r line; do
    file=$(echo "$line" | cut -d: -f1); ln=$(echo "$line" | cut -d: -f2); msg=$(echo "$line" | cut -d: -f5-)
    echo "::error file=${file#$GITHUB_WORKSPACE/},line=$ln::$msg"
  done
fi
exit $status
