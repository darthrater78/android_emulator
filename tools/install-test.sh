#!/usr/bin/env bash
# Installs the built installer on a Mac that has never had it, uses it the way a new user would, and uninstalls it.
# Only for CI's throwaway Macs, because it ends with --uninstall: it stops unless GitHub Actions runs it, and also
# where the app is already installed.
#   bash tools/install-test.sh dist/setup-android-emu-macos.sh
set -euo pipefail
installer="${1:?usage: install-test.sh INSTALLER}"
base="$HOME/Library/Application Support/android-emu"
aemu="$base/bin/aemu"
agents="$HOME/Library/LaunchAgents"
url="https://127.0.0.1:8443"
if [ "${GITHUB_ACTIONS:-}" != true ] || { [ "${RUNNER_ENVIRONMENT:-}" != github-hosted ] && [ ! -e /opt/ci/throwaway ]; }; then
  echo "This test uninstalls android-emu at the end, so it only runs on GitHub's own machines and in tools/mac-ci.py's VMs." >&2
  exit 1
fi
if [ -e "$base" ] || launchctl print "gui/$(id -u)/local.android-emu.manager" >/dev/null 2>&1; then
  echo "android-emu is already installed here, so this test stops." >&2
  exit 1
fi
work="$(mktemp -d)"
finish() {
  code=$?
  if [ "$code" -ne 0 ]; then
    echo "--- FAILED. manager.log and update.log:"
    tail -n 40 "$HOME/Library/Logs/android-emu/manager.log" "$HOME/Library/Logs/android-emu/update.log" 2>/dev/null || true
  fi
  rm -rf "$work"
  exit "$code"
}
trap finish EXIT
ok() { echo "ok    $1"; }
fail() { echo "FAIL  $1"; exit 1; }
expect() {   # expect STATUS WHAT CURL-ARGUMENTS...
  local want="$1" what="$2" got
  shift 2
  got="$(curl -sk -m 10 -o "$work/body" -w '%{http_code}' "$@")" || true
  [ "$got" = "$want" ] || { cat "$work/body" 2>/dev/null || true; fail "$what: got $got, expected $want"; }
  ok "$what"
}
answers() {
  for _ in $(seq 60); do
    if [ "$(curl -sk -m 2 "$url/healthz" || true)" = ok ]; then return; fi
    sleep 0.5
  done
  fail "the manager doesn't answer"
}

# The system image (2 GB) is left out: hosted Macs are virtual machines, which can't run the emulator anyway.
bash "$installer" --accept-licenses --no-image < /dev/null
answers
ok "installed, and the manager answers"
[ -x "$base/sdk/emulator/emulator" ] && [ -x "$base/sdk/platform-tools/adb" ] || fail "the Android SDK is missing"
ok "Google's emulator and adb are in place"

# The network filter as shipped, in every profile. Needs the app's own Python, so it can't run before an install.
mkdir -p build
cp "$base/app/netfilter.dylib" build/
AEMU_REQUIRE_FILTER_TEST=1 "$base/python/bin/python3" tests/test_macos.py NetFilter
ok "the network filter blocks what each profile says"

password="$(openssl rand -hex 12)"
expect 200 "the page asks for a first password" "$url/login"
grep -q 'id="confirm"' "$work/body" || fail "no first-password form"
expect 401 "nothing works before signing in" "$url/api/status"
expect 303 "first password" -c "$work/jar" -H "Origin: $url" --data-urlencode "password=$password" --data-urlencode "confirm=$password" "$url/setup"
expect 200 "signed in" -b "$work/jar" "$url/api/status"
expect 200 "this Mac's own page, without a sign-in" "$url/local/api/status"
expect 403 "that page is refused under another name" -H "Host: evil.example:8443" "$url/local/api/status"
expect 307 "http is sent to https" "http://127.0.0.1:8443/"
for file in app.css art.svg font.woff2 common.js local.js lock.js; do expect 200 "$file" "$url/$file"; done

"$aemu" --list
"$aemu" --android-versions > "$work/versions"
grep -q 'phone, tablet' "$work/versions" || fail "no Android versions offered"
ok "Google's list of Android versions"
"$aemu" --restart-manager
answers
ok "the manager restarts"
"$aemu" --break-glass > "$work/glass.txt"
token="$(sed -n 's/.*token=\([A-Za-z0-9_-]*\).*/\1/p' "$work/glass.txt" | head -1)"
expect 303 "break-glass link" -c "$work/glass" -H "Origin: $url" -d op=open --data-urlencode "token=$token" "$url/rescue"
expect 200 "break-glass sets a new password" -b "$work/glass" -H "Origin: $url" -d op=password --data-urlencode "password=x$password" --data-urlencode "confirm=x$password" "$url/rescue"
grep -q 'Password changed' "$work/body" || fail "the password wasn't changed"
expect 303 "signing in with it" -H "Origin: $url" --data-urlencode "password=x$password" "$url/login"

bash "$installer" --accept-licenses --no-image < /dev/null
answers
expect 303 "installing over it keeps the password" -H "Origin: $url" --data-urlencode "password=x$password" "$url/login"

[ -d "$HOME/Applications/Android emulator manager.app" ] || fail "no app to double-click"
ok "the app to double-click"
"$aemu" --login off
[ ! -e "$agents/local.android-emu.manager.plist" ] || fail "it would still start at login"
launchctl bootout "gui/$(id -u)/local.android-emu.manager"
for _ in $(seq 60); do curl -sk -m 2 -o /dev/null "$url/healthz" || break; sleep 0.5; done
expect 000 "the manager is stopped" "$url/healthz"
open -W "$HOME/Applications/Android emulator manager.app" || true   # a hosted Mac may have no browser to open the page in
answers
ok "the app starts the manager"
"$aemu" --login on
[ -e "$agents/local.android-emu.manager.plist" ] || fail "it doesn't start at login"
ok "starting at login can be turned off and on"
"$aemu" --uninstall --yes
for left in "$HOME/Applications/Android emulator manager.app" "$base" "$HOME/Library/Logs/android-emu" "$agents/local.android-emu.manager.plist" "$agents/local.android-emu.adb.plist"; do
  [ ! -e "$left" ] || fail "left behind: $left"
done
if security find-generic-password -s android-emu-web-ui-key >/dev/null 2>&1; then fail "the key is still in the keychain"; fi
ok "uninstalled, nothing left behind"
