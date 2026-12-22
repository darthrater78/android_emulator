#!/usr/bin/env bash
# Makes the clean macOS VMs that CI jobs get a copy of (tools/mac-ci.py), in ~/ci-macs. Needs an Apple silicon Mac, about
# 30 GB of disk and a download of 17 to 26 GB from Apple for each version.
#   bash tools/mac-ci-setup.sh 26 27        makes them, in place of earlier ones
#   bash tools/mac-ci-setup.sh --tools 26   only renews GitHub's runner and command line tool in an existing one
# Nothing of this Mac is shared with a VM; its user is called "ci", because its name ends up in public logs.
set -euo pipefail
LIMA_VER=2.3.1 LIMA_SHA256=79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1
RUNNER_VER=2.339.1 RUNNER_SHA256=7858ee3f0b31047857e4d2a5ab1858ac57dc585152033cc3c806434376826962
GH_VER=2.108.0 GH_SHA256=1d64e18a3b08c9c22109179b4c7e71efee59851afdcf36a67f0dbedbb77dc509
home="$HOME/ci-macs"
lima="$home/lima/bin/limactl"
export LIMA_HOME="$home/vm"
name=""
in_vm() { "$lima" shell --workdir / "$name" bash -s; }

install_lima() {
  mkdir -p "$LIMA_HOME" "$home/lima"; chmod 700 "$home" "$LIMA_HOME"
  [ "$("$lima" --version 2>/dev/null)" != "limactl version $LIMA_VER" ] || return 0
  curl -fsSL -o "$home/lima.tgz" "https://github.com/lima-vm/lima/releases/download/v$LIMA_VER/lima-$LIMA_VER-Darwin-arm64.tar.gz"
  echo "$LIMA_SHA256  $home/lima.tgz" | shasum -a 256 -c -
  tar xzf "$home/lima.tgz" -C "$home/lima"; rm "$home/lima.tgz"
}

create_vm() {
  local yaml="$home/$name.yaml" url
  cat > "$yaml" <<Y
minimumLimaVersion: 2.1.0
base: ["template:_images/macos-${name#mac}"]
user: {name: ci, comment: ci, home: /Users/ci}
cpus: 4   # two run at a time, and the owner works on this Mac
memory: 6GiB
disk: 80GiB
mounts: []
ssh: {loadDotSSHPubKeys: false, forwardAgent: false}
portForwards: [{guestIP: "0.0.0.0", guestPortRange: [1, 65535], proto: any, ignore: true}]
video: {display: default}
Y
  url="$(sed -nE 's/.*location: "?([^" ]*\.ipsw)"?.*/\1/p' "$home/lima/share/lima/templates/_images/macos-${name#mac}.yaml" | head -1)"
  [ -n "$url" ] || { echo "ERROR: Lima $LIMA_VER names no macOS ${name#mac} to download" >&2; exit 1; }
  for try in 1 2 3 4 5 6; do
    curl -fsSI --max-time 10 -o /dev/null "$url" && break
    echo "ERROR: Apple's download server can't be reached (try $try of 6)" >&2; [ "$try" != 6 ] || exit 1; sleep 20
  done
  "$lima" --tty=false delete -f "$name" >/dev/null 2>&1 || true
  "$lima" --tty=false start --name="$name" --timeout=30m "$yaml"
}

prepare_vm() {
echo "== automatic login, no sleep, sudo for the job (as on GitHub's Macs)"
in_vm <<'V'
set -e
pw="$(cat ~/password)"; s() { printf '%s\n' "$pw" | sudo -S -p '' "$@"; }
echo "$(id -un) ALL=(ALL) NOPASSWD: ALL" > /tmp/ci-sudo; s install -m 440 -o root -g wheel /tmp/ci-sudo /etc/sudoers.d/ci; rm /tmp/ci-sudo
sudo pmset -a sleep 0 displaysleep 0 disksleep 0 >/dev/null; sudo defaults write /Library/Preferences/com.apple.SetupAssistant DidSeeCloudSetup -bool true
sudo softwareupdate --schedule off >/dev/null 2>&1 || true
V
echo "== Apple's command line tools"
in_vm <<'V'
set -eo pipefail
touch /tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress
for try in 1 2 3 4 5 6; do
  label="$(softwareupdate -l 2>/tmp/su.err | sed -n 's/^\* Label: \(Command Line Tools.*\)/\1/p' | sort -V | tail -1 || true)"
  [ -z "$label" ] || break
  echo "ERROR: Apple's update server gave no developer tools (try $try of 6): $(grep -v '^$' /tmp/su.err | head -1)"; sleep 15
done
[ -n "$label" ] || exit 1
echo "installing: $label"; sudo softwareupdate -i "$label" 2>&1 | tail -2
rm -f /tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress; xcode-select -p; clang --version | head -1
V
echo "== a current Python, as on GitHub's Macs: the app's own, checked the same way"
in_vm <<'V'
set -e; cd /tmp
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SHA256="d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"
curl -fsSL -o py.tgz "$PY_URL"; echo "$PY_SHA256  py.tgz" | shasum -a 256 -c -
sudo mkdir -p /usr/local/bin /opt/ci; sudo tar xzf py.tgz -C /opt/ci; sudo ln -sf /opt/ci/python/bin/python3 /usr/local/bin/python3; rm py.tgz; /usr/local/bin/python3 --version
V
echo "== automatic login: sysadminctl fails over SSH (error 22), so this writes what it would have written"
in_vm <<'V'
set -e
sudo python3 -I - "$(id -un)" "/Users/$(id -un)/password" <<'P'
import os, subprocess, sys
user, file = sys.argv[1:]
key = bytes([0x7D, 0x89, 0x52, 0x23, 0xD2, 0xBC, 0xDD, 0xEA, 0xA3, 0xB9, 0x1F])
pw = open(file, "rb").read().rstrip(b"\n") + b"\0"
pw += bytes(-len(pw) % 12)
fd = os.open("/etc/kcpassword", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, bytes(c ^ key[i % len(key)] for i, c in enumerate(pw))); os.close(fd)
subprocess.run(["defaults", "write", "/Library/Preferences/com.apple.loginwindow", "autoLoginUser", user], check=True)
P
V
}

add_tools() {
echo "== GitHub's runner and command line tool"
{ printf 'RUNNER_VER=%s RUNNER_SHA256=%s GH_VER=%s GH_SHA256=%s\n' "$RUNNER_VER" "$RUNNER_SHA256" "$GH_VER" "$GH_SHA256"; cat <<'V'
set -e; cd /tmp
curl -fsSL -o runner.tgz "https://github.com/actions/runner/releases/download/v$RUNNER_VER/actions-runner-osx-arm64-$RUNNER_VER.tar.gz"
curl -fsSL -o gh.zip "https://github.com/cli/cli/releases/download/v$GH_VER/gh_${GH_VER}_macOS_arm64.zip"
printf '%s  runner.tgz\n%s  gh.zip\n' "$RUNNER_SHA256" "$GH_SHA256" | shasum -a 256 -c -
rm -rf ~/runner gh_*; mkdir ~/runner; tar xzf runner.tgz -C ~/runner; unzip -q gh.zip
sudo mkdir -p /usr/local/bin /opt/ci; sudo install -m 755 "gh_${GH_VER}_macOS_arm64/bin/gh" /usr/local/bin/gh; rm -rf runner.tgz gh.zip gh_*
cat > /tmp/only-this-run <<'H'
#!/bin/bash
# The runner calls this before a job's first step. A job of any other run than the one this VM is for stops here.
[ -n "$GITHUB_RUN_ID" ] && [ "$GITHUB_RUN_ID" = "$(cat "$HOME/only-run")" ] || { echo "this VM is for another run"; exit 1; }
H
sudo install -m 755 -o root -g wheel /tmp/only-this-run /opt/ci/only-this-run.sh; rm /tmp/only-this-run
sudo mdutil -a -i off >/dev/null 2>&1 || true   # nobody searches in here
sudo touch /opt/ci/throwaway   # tools/install-test.sh runs only where this is, or on GitHub's own Macs
cat > /tmp/runner.plist <<'P'
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>ci.runner</string><key>RunAtLoad</key><true/><key>ProcessType</key><string>Interactive</string>
<key>EnvironmentVariables</key><dict><key>ACTIONS_RUNNER_HOOK_JOB_STARTED</key><string>/opt/ci/only-this-run.sh</string><key>PATH</key><string>/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
<key>ProgramArguments</key><array><string>/bin/bash</string><string>-c</string>
<string>cd ~/runner; jit="$(cat ~/jit)"; rm ~/jit; ./run.sh --jitconfig "$jit" &gt; ~/runner.log 2&gt;&amp;1; echo $? &gt; ~/runner.exit</string></array></dict></plist>
P
sudo install -m 644 -o root -g wheel /tmp/runner.plist /opt/ci/runner.plist; rm /tmp/runner.plist
/usr/local/bin/gh --version | head -1; ~/runner/bin/Runner.Listener --version; plutil -lint /opt/ci/runner.plist
V
} | in_vm
}

restart_vm() {
echo "== restart"
"$lima" --tty=false stop "$name"; "$lima" --tty=false start --timeout=10m "$name"
for _ in $(seq 30); do in_vm <<< 'launchctl print gui/$(id -u) >/dev/null 2>&1' && break; sleep 2; done
in_vm <<'V'
echo "user $(id -un), home $HOME, console $(stat -f %Su /dev/console)"; launchctl print gui/$(id -u) >/dev/null 2>&1 && echo "desktop session: yes" || { echo "desktop session: NO"; exit 1; }
security default-keychain 2>&1; python3 --version; df -h / | tail -1
V
}

only_tools=false
if [ "${1:-}" = --tools ]; then only_tools=true; shift; fi
[ "$#" -gt 0 ] || { echo "usage: mac-ci-setup.sh [--tools] 26|27 ..." >&2; exit 1; }
install_lima
for version in "$@"; do
  name="mac$version"
  if $only_tools; then "$lima" --tty=false start --timeout=10m "$name"; else create_vm; prepare_vm; fi
  add_tools
  restart_vm
  "$lima" --tty=false stop "$name"
  echo "== $name is ready"
done
