#!/usr/bin/env bash
# All automated tests, side by side. Run tools/build.sh first (the network filter test uses its output).
set -euo pipefail
cd "$(dirname "$0")/.."
log="$(mktemp -d)"; trap 'rm -rf "$log"' EXIT
export PYTHONDONTWRITEBYTECODE=1
# On a Mac, the app's own Python: Apple's is too old for the web manager.
py="$HOME/Library/Application Support/android-emu/python/bin/python3"; [ -x "$py" ] || py=python3

pids=()
start() { local name="$1"; shift; "$@" > "$log/$name" 2>&1 & pids+=("$name:$!"); }
start web "$py" tests/test_web.py
start macos "$py" tests/test_macos.py
start input node tests/input.test.mjs
start chromebook node tests/chromebook.test.mjs
start notes node tests/notes.test.mjs
start ci bash tests/ci.test.sh
start mac-ci "$py" tests/test_mac_ci.py
start apk node tests/apk.test.mjs

failed=0
for t in "${pids[@]}"; do
  name="${t%%:*}"
  if wait "${t##*:}"; then echo "ok    $name: $(grep -E '^(Ran|all passed)|skipped' "$log/$name" | tr '\n' ' ')"
  else failed=1; echo "FAIL  $name"; cat "$log/$name"; fi
done
exit "$failed"
