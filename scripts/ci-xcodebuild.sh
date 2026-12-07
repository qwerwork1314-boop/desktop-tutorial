#!/usr/bin/env bash
# Runs xcodebuild, keeps the full log, and prints a compact error summary
# (with a few lines of context) when the build fails.
#   scripts/ci-xcodebuild.sh <log-name> <xcodebuild args...>
#
# A heartbeat line is printed every two minutes so a slow build can be told
# apart from a stuck one. If a build runs longer than XCODEBUILD_TIMEOUT
# seconds (default 900), it is stopped, the busy compiler processes and the
# end of the log are printed, and the build is tried once more.
set -uo pipefail
name="$1"; shift
log_dir="${RUNNER_TEMP:-/tmp}/xcodebuild-logs"
mkdir -p "$log_dir"
limit="${XCODEBUILD_TIMEOUT:-900}"
heartbeat="${XCODEBUILD_HEARTBEAT:-120}"

stop_tree() {
  local pid=$1 child
  for child in $(pgrep -P "$pid" 2>/dev/null); do stop_tree "$child"; done
  kill -TERM "$pid" 2>/dev/null || true
}

# run_build <log>: runs xcodebuild into <log>; returns its status, or 124 on timeout.
run_build() {
  local log="$1" pid elapsed=0 status
  xcodebuild "${build_args[@]}" > "$log" 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    sleep 5
    elapsed=$((elapsed + 5))
    if [ $((elapsed % heartbeat)) -eq 0 ]; then
      last=$(grep -v '^[[:space:]]*$' "$log" | tail -n 1 | cut -c1-160)
      echo "[$name] ${elapsed}s, $(wc -l < "$log" | tr -d ' ') log lines; last: $last"
    fi
    if [ "$elapsed" -ge "$limit" ]; then
      echo "::warning::xcodebuild ($name) still running after ${limit}s; stopping it"
      echo "::group::Busy build processes ($name)"
      ps -Ao pid,etime,pcpu,command | grep -E "swift-frontend|swift-driver|clang|ld |xcodebuild|SWBBuild|XCBBuild|actool|ibtool|appintents" \
        | grep -v grep | cut -c1-400 | head -n 40
      echo "::endgroup::"
      echo "::group::Log tail at timeout ($name)"
      tail -n 80 "$log"
      echo "::endgroup::"
      stop_tree "$pid"
      sleep 10
      kill -KILL "$pid" 2>/dev/null || true
      pkill -KILL -f swift-frontend 2>/dev/null || true
      wait "$pid" 2>/dev/null
      return 124
    fi
  done
  wait "$pid"
  status=$?
  return $status
}

build_args=("$@")
echo "xcodebuild $*"
log="$log_dir/$name.log"
run_build "$log"
status=$?
if [ $status -eq 124 ]; then
  echo "Retrying $name once after the timeout."
  log="$log_dir/$name-retry.log"
  run_build "$log"
  status=$?
  [ $status -eq 124 ] && echo "::error::xcodebuild ($name) did not finish within ${limit}s, twice"
fi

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
