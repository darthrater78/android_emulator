#!/bin/bash
# android-emu for macOS (Apple silicon): installs or repairs it for the current user.
# No admin rights: everything goes in ~/Library. Run it in Terminal as yourself:
#   bash setup-android-emu-macos.sh [--web-ui-ip IP] [--web-ui-port PORT]
# Built by tools/build.sh; the app files ride below the __AEMU_PAYLOAD__ line.
# Written for macOS's own bash 3.2 and BSD tools.
set -euo pipefail

VERSION="@@VERSION@@"
PY_BUILD="3.13.18+20261215"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SHA256="d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"
BASE="$HOME/Library/Application Support/android-emu"

die() { echo "Error: $*" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || die "This installer is for Macs with Apple silicon."
[ "$(id -u)" -ne 0 ] || die "Run it as yourself, not with sudo: everything goes in your own Library."
case "$HOME" in *\"*|*\$*|*\`*|*\\*) die "Your home folder path has characters this installer can't quote safely.";; esac
umask 077
mkdir -p "$BASE"
tmp="$(mktemp -d "$BASE/.install.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

echo "android-emu $VERSION for macOS: installing for $(id -un) in $BASE"

# 1. A private, current Python (python-build-standalone), checked against its pinned SHA-256.
PY="$BASE/python/bin/python3"
new_py=0
if [ "$(cat "$BASE/python/.aemu-build" 2>/dev/null || true)" != "$PY_BUILD" ] || [ ! -x "$PY" ]; then
  echo "Downloading Python $PY_BUILD..."
  curl -fsSL --proto '=https' --tlsv1.2 --max-time 600 -o "$tmp/python.tar.gz" "$PY_URL" \
    || die "Couldn't download Python."
  got="$(shasum -a 256 "$tmp/python.tar.gz" | awk '{print $1}')"
  [ "$got" = "$PY_SHA256" ] || die "Python checksum mismatch (expected $PY_SHA256, got $got); nothing was installed."
  tar -xzf "$tmp/python.tar.gz" -C "$tmp"
  [ -x "$tmp/python/bin/python3" ] || die "Unexpected Python archive layout."
  printf '%s\n' "$PY_BUILD" > "$tmp/python/.aemu-build"
  PY="$tmp/python/bin/python3"
  new_py=1
fi

# 2. The app files, unpacked by Python's tarfile with the 'data' filter (no links out, no odd modes).
sed -n '/^__AEMU_PAYLOAD__$/,$p' "$0" | sed '1d' | "$PY" -I -c '
import base64, io, sys, tarfile
data = base64.b64decode(sys.stdin.buffer.read(), validate=False)
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
    t.extractall(sys.argv[1], filter="data")
' "$tmp/app" || die "Couldn't unpack the app files."
[ -f "$tmp/app/aemu.py" ] && [ -f "$tmp/app/server.py" ] || die "The installer is incomplete."

# Hold the install-wide lock on fd 9 before replacing anything, and hand it to `aemu --install` across exec.
mkdir -p "$BASE/state"
exec 9>>"$BASE/state/lock"
"$PY" -I -c '
import errno, fcntl, sys, time
end, told = time.monotonic() + 3600, False
while True:
    try:
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except OSError as e:
        if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
            raise
        if not told:
            print("Waiting for another change to finish...", flush=True)
            told = True
        if time.monotonic() >= end:
            sys.exit("Error: another change is still running after an hour; nothing was replaced.")
        time.sleep(1)
'

# 3. The manager's one dependency, exact wheels only. Before anything is replaced: without it, the version you have stays.
echo "Installing the web manager's dependency (cryptography)..."
"$PY" -I -m pip install --quiet --disable-pip-version-check --no-input --require-hashes --only-binary=:all: \
  --no-deps -r "$tmp/app/requirements.txt" || die "Couldn't install cryptography (needs access to pypi.org)."

if [ "$new_py" = 1 ]; then
  rm -rf "$BASE/python.old"
  [ ! -d "$BASE/python" ] || mv "$BASE/python" "$BASE/python.old"
  mv "$tmp/python" "$BASE/python" || { [ ! -d "$BASE/python.old" ] || mv "$BASE/python.old" "$BASE/python"; die "Couldn't replace Python."; }
  rm -rf "$BASE/python.old"
  PY="$BASE/python/bin/python3"
fi

rm -rf "$BASE/app.old"
# Keeps the video helper, so the page works even if it can't be downloaded again now (its checksum is checked below).
[ ! -f "$BASE/app/web-ui/scrcpy-server" ] || cp "$BASE/app/web-ui/scrcpy-server" "$tmp/app/web-ui/"
[ ! -d "$BASE/app" ] || mv "$BASE/app" "$BASE/app.old"
mv "$tmp/app" "$BASE/app" || { [ ! -d "$BASE/app.old" ] || mv "$BASE/app.old" "$BASE/app"; die "Couldn't replace the app's files."; }
rm -rf "$BASE/app.old"

# 4. The command the manager runs, then the real install.
mkdir -p "$BASE/bin"
{
  printf '#!/bin/sh\n# android-emu for macOS: runs the backend with the private Python.\n'
  printf 'exec "%s" -I "%s" "$@"\n' "$PY" "$BASE/app/aemu.py"
} > "$tmp/aemu"
chmod 700 "$tmp/aemu"
mv "$tmp/aemu" "$BASE/bin/aemu"
rm -rf "$tmp"   # the exec below replaces this shell, so the EXIT trap never runs
# shellcheck disable=SC2093  # exec on purpose: the Python install takes over this process
AEMU_LOCK_FD=9 exec "$BASE/bin/aemu" --install "$@"
exit 0
# shellcheck disable=SC2317  # not a command: the payload marker (bash never reads past exit)
__AEMU_PAYLOAD__
