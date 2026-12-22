#!/bin/bash
# Turns a fresh Ubuntu 26.04 VM into a Chromebook (or a Debian 13 one, which older versions of this app made): ChromeOS on a virtual screen that only answers on a private Unix socket.
# aemu.py runs it inside the VM, as root, on the first start and again whenever this file or the ChromeOS build changes:
#   bash -s -- BUILD SHA256 GROUP MARK ANDROID     ChromeOS's zip is already at /var/tmp/chromeos.zip
# GROUP is the one that may open the screen's socket: aemu.py's own login, which carries the screen to the Mac over SSH.
# ANDROID is on or off. On: Waydroid's packages are already in /var/lib/aemu-android, and Android's images where Waydroid looks.
# Safe to run again; the user's ChromeOS profile (/home/chronos) is never touched.
set -euo pipefail
build="$1" sha256="$2" group="$3" mark="$4" android="${5:-off}"
zip=/var/tmp/chromeos.zip
export DEBIAN_FRONTEND=noninteractive

echo "Installing Linux packages..."
# Only the DNS servers the Mac passes on: systemd's built-in public ones are switched off.
mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nFallbackDNS=\nLLMNR=no\n' > /etc/systemd/resolved.conf.d/50-aemu.conf
systemctl restart systemd-resolved
# Lima's own DNS server comes along as a second one. It would answer from the Mac's settings, past the network profile.
mkdir -p /etc/systemd/network/10-netplan-eth0.network.d
printf '[DHCPv4]\nUseDNS=no\n[DHCPv6]\nUseDNS=no\n[IPv6AcceptRA]\nUseDNS=no\n' > /etc/systemd/network/10-netplan-eth0.network.d/50-aemu.conf
networkctl reload && networkctl reconfigure eth0 && sleep 2

# ChromeOS only comes for Intel processors: Rosetta runs it, with Linux's own Intel libraries.
dpkg --add-architecture amd64
# Without the service that keeps Rosetta's translations: for ChromeOS it takes over 7 GB of memory once, which a Chromebook doesn't
# have. Linux then ends it halfway, and ChromeOS never opens again with what it leaves. Translating as it goes starts as fast.
# Lima writes that service anew at each start, so a condition that is never met keeps it off.
mkdir -p /etc/systemd/system/rosettad.service.d
printf '[Unit]\nConditionPathExists=!/\n' > /etc/systemd/system/rosettad.service.d/aemu.conf
systemctl daemon-reload
systemctl stop rosettad 2>/dev/null || true
rm -f /var/cache/rosettad/*.aotcache
# At its first boot Linux updates its package lists too: waits for that instead of failing on its lock.
cloud-init status --wait >/dev/null 2>&1 || true
if [ "$(. /etc/os-release; echo "$ID")" = ubuntu ]; then
  # Ubuntu keeps its Intel packages on another server than the ones for ARM.
  sed -i '/^Architectures:/d; s/^Types:.*/&\nArchitectures: arm64/' /etc/apt/sources.list.d/ubuntu.sources
  cat > /etc/apt/sources.list.d/aemu-intel.sources <<'APT'
Types: deb
Architectures: amd64
URIs: http://archive.ubuntu.com/ubuntu/
Suites: resolute resolute-updates resolute-security
Components: main universe
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
APT
fi
libs=(libc6 libstdc++6 libnss3 libasound2t64 libcups2t64 libdbus-1-3 libgbm1 libegl1 libgl1 libgl1-mesa-dri libxkbcommon0
  libxkbcommon-x11-0 libx11-6 libx11-xcb1 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxrandr2 libxtst6 libxi6
  libatk1.0-0t64 libatk-bridge2.0-0t64 libpango-1.0-0 libcairo2 libudev1 libpulse0 libdrm2 libpci3 libffi8)
packages=(tigervnc-standalone-server unattended-upgrades unzip x11-xserver-utils fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji
  fonts-liberation "${libs[@]/%/:amd64}")
have=$(dpkg-query -W -f='${db:Status-Status}\n' "${packages[@]}" 2>/dev/null | grep -cx installed || true)
# Only if something is missing: a Chromebook that is Offline has to get through a new version of this script too.
if [ "$have" -lt "${#packages[@]}" ] || [ -d /var/lib/aemu-android ]; then
  for try in $(seq 60); do
    apt-get update -q >/dev/null 2>/run/aemu-apt.err && break
    if [ "$try" = 60 ] || ! grep -q 'get lock' /run/aemu-apt.err; then cat /run/aemu-apt.err >&2; exit 1; fi
    sleep 5
  done
  apt-get -o DPkg::Lock::Timeout=600 install -yq --no-install-recommends "${packages[@]}" >/dev/null
fi

if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
swapon -a

if [ "$(cat /opt/chromeos/.build 2>/dev/null || true)" != "$build" ]; then
  echo "Installing ChromeOS (build $build)..."
  echo "$sha256  $zip" | sha256sum --check --quiet
  rm -rf /opt/chromeos.new && mkdir /opt/chromeos.new
  unzip -q "$zip" -d /opt/chromeos.new
  [ -x /opt/chromeos.new/chrome-chromeos/chrome ] || { echo "Unexpected ChromeOS archive layout." >&2; exit 1; }
  echo "$build" > /opt/chromeos.new/.build
  systemctl stop aemu-chromebook 2>/dev/null || true
  rm -rf /opt/chromeos && mv /opt/chromeos.new /opt/chromeos
fi
rm -f "$zip"

# ChromeOS runs as its own user, who can't log in or become root.
id chronos >/dev/null 2>&1 || useradd --create-home --shell /usr/sbin/nologin chronos
chmod 700 /home/chronos

cat > /usr/local/bin/aemu-chromebook <<'SESSION'
#!/bin/bash
# The Chromebook: a virtual screen, and ChromeOS on it, opened again whenever it closes. No TCP port anywhere. The screen's
# own list of blocked callers is off: it counts dropped connections, and here every viewer is the same caller.
set -u
sock=/run/aemu/screen.sock size=1600x900
rm -f "$sock"
Xtigervnc :1 -geometry "$size" -depth 24 -nolisten tcp -rfbport -1 -rfbunixpath "$sock" -rfbunixmode 0660 \
  -SecurityTypes None -UseBlacklist=0 -AlwaysShared -AcceptSetDesktopSize=0 -FrameRate 60 &
screen=$!
for _ in $(seq 60); do [ -S "$sock" ] && break; sleep 0.5; done
export DISPLAY=:1 XDG_RUNTIME_DIR=/run/aemu/session
mkdir -p -m 700 "$XDG_RUNTIME_DIR"
xset s off -dpms
browser=
# Stopping: lets ChromeOS save its session and quit by itself, while its screen is still there.
finish() {
  trap - TERM
  if [ -n "$browser" ] && kill "$browser" 2>/dev/null; then
    for _ in $(seq 100); do kill -0 "$browser" 2>/dev/null || break; sleep 0.1; done
  fi
  exit 0
}
trap finish TERM
# Android draws its windows through ChromeOS's Wayland server, which is only there when it is asked for.
extra=()
[ "${AEMU_ANDROID:-off}" = on ] && extra=(--enable-wayland-server)
while kill -0 "$screen" 2>/dev/null; do
  # Each crash leaves a report of 300 MB that nobody reads: a ChromeOS that keeps crashing would fill the disk.
  rm -rf "$HOME/.config/chromium/Crash Reports"
  # Without sync and Google sign-in, ChromeOS opens straight to the desktop of its placeholder user.
  # Its profiler interrupts each thread many times a second at first, which makes Rosetta fail more often. Without it, ChromeOS can still
  # crash while it starts on a busy Mac: this loop then starts it again.
  /opt/chromeos/chrome-chromeos/chrome --ash-host-window-bounds=0+0-"$size" --user-data-dir="$HOME/chromeos" \
    --use-system-clipboard --disable-sync --disable-gaia-services --no-first-run --disable-stack-profiler "${extra[@]}" >/dev/null 2>&1 </dev/null &
  browser=$!
  wait "$browser"
  rm -f "$XDG_RUNTIME_DIR"/wayland-*   # a crash leaves it, and Android would try to draw on it
  sleep 2
done
exit 1
SESSION
chmod 755 /usr/local/bin/aemu-chromebook

# Ubuntu lets no program make namespaces of its own, which ChromeOS's sandbox is made of, unless a profile allows it: this
# one does, for ChromeOS's service only. By its path: systemd's own AppArmorProfile= leaves Ubuntu's block in place.
if [ -e /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]; then
  printf 'abi <abi/4.0>,\nprofile aemu-chromebook /usr/local/bin/aemu-chromebook flags=(unconfined) {\n  userns,\n}\n' > /etc/apparmor.d/aemu-chromebook
  apparmor_parser --replace /etc/apparmor.d/aemu-chromebook
fi

cat > /etc/systemd/system/aemu-chromebook.service <<UNIT
[Unit]
Description=ChromeOS on a virtual screen
Wants=network-online.target
After=network-online.target

[Service]
User=chronos
Group=$group
RuntimeDirectory=aemu
RuntimeDirectoryMode=0750
Environment=AEMU_ANDROID=$android
ExecStart=/usr/local/bin/aemu-chromebook
Restart=always
RestartSec=2
KillMode=mixed
TimeoutStopSec=15
NoNewPrivileges=yes
CapabilityBoundingSet=
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=/home/chronos

[Install]
WantedBy=multi-user.target
UNIT

# ---- Android, if this Chromebook has it: Waydroid runs it in a container, and each app is a window in ChromeOS.
if [ "$android" = on ]; then
  echo "Installing Android..."
  if [ -d /var/lib/aemu-android ]; then   # only there when they are new
    apt-get -o DPkg::Lock::Timeout=600 install -yq --no-install-recommends /var/lib/aemu-android/*.deb >/dev/null
    rm -rf /var/lib/aemu-android
  fi
  # Waydroid brings a network of its own: the one that comes with the container tools would only be one more.
  systemctl disable --quiet --now lxc-net lxc lxc-monitord
  systemctl stop aemu-android 2>/dev/null || true
  systemctl stop waydroid-container
  waydroid init -f >/run/aemu-waydroid.log 2>&1 || { tail -n 5 /run/aemu-waydroid.log >&2; exit 1; }
  # No graphics card here, so Android draws in software. A lock screen would lie unseen over its windows and take every click.
  sed -i '/^\[properties\]/,$d' /var/lib/waydroid/waydroid.cfg
  printf '%s\n' '[properties]' 'ro.hardware.gralloc = default' 'ro.hardware.egl = swiftshader' \
    'persist.waydroid.multi_windows = true' 'ro.lockscreen.disable.default = true' >> /var/lib/waydroid/waydroid.cfg
  waydroid upgrade -o >/run/aemu-waydroid.log 2>&1 || { tail -n 5 /run/aemu-waydroid.log >&2; exit 1; }

  cat > /usr/local/bin/aemu-android <<'ANDROID'
#!/bin/bash
# Android's session on ChromeOS's screen, with a message bus of its own. It ends when ChromeOS closes or opens again, and
# systemd starts a new one. Waydroid wants a sound server's socket: there is no sound here, so nothing answers on this one.
set -u
export XDG_RUNTIME_DIR=/run/aemu/session WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
screen=$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY sound=$XDG_RUNTIME_DIR/pulse/native
for _ in $(seq 600); do [ -S "$screen" ] && break; sleep 0.5; done
seen=$(stat -c %i "$screen") || exit 1
mkdir -p -m 700 "${sound%/*}"
[ -S "$sound" ] || python3 -Ic 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$sound"
rm -f "$XDG_RUNTIME_DIR/bus"
dbus-daemon --session --nofork --nopidfile --address="$DBUS_SESSION_BUS_ADDRESS" &
for _ in $(seq 40); do [ -S "$XDG_RUNTIME_DIR/bus" ] && break; sleep 0.25; done
waydroid session start &
session=$!
finish() { trap - TERM; kill "$session" 2>/dev/null; wait "$session"; exit 0; }
trap finish TERM
# Waydroid doesn't notice when Android itself is gone, so this looks: a minute to start, and from then on it has to be there.
gone=-30
while kill -0 "$session" 2>/dev/null && [ "$(stat -c %i "$screen" 2>/dev/null)" = "$seen" ] && [ "$gone" -lt 2 ]; do
  if grep -qsx 'populated 1' /sys/fs/cgroup/lxc.payload.waydroid*/cgroup.events; then gone=0; else gone=$((gone + 1)); fi
  sleep 2 & wait $!   # so that a stop doesn't wait for it
done
kill "$session" 2>/dev/null
wait "$session"
exit 1
ANDROID
  chmod 755 /usr/local/bin/aemu-android

  cat > /usr/local/sbin/aemu-android-clean <<'CLEAN'
#!/bin/bash
# Runs before each session of Android, as root. If the one before ended while it was still starting, Waydroid's service can keep
# it noted and refuse every new one, or leave its Android running.
left=$(grep -lsx 'populated 1' /sys/fs/cgroup/lxc.payload.waydroid*/cgroup.events)
noted=$(timeout 20 busctl call id.waydro.Container /ContainerManager id.waydro.ContainerManager GetSession)
[ -z "$left" ] && [ "$noted" = 'a{ss} 0' ] && exit 0
echo "Clearing up after the last session."
for events in $left; do
  echo 1 > "${events%/*}/cgroup.kill"
  for _ in $(seq 50); do grep -qsx 'populated 1' "$events" || break; sleep 0.1; done
done
systemctl restart waydroid-container
CLEAN
  chmod 755 /usr/local/sbin/aemu-android-clean

  cat > /usr/local/sbin/aemu-android-ctl <<'CTL'
#!/usr/bin/python3 -I
"""What the manager asks of Android, as root: apps | open PACKAGE | id | install SIZE... (the files, one after another, on stdin)"""
import os
import re
import signal
import subprocess
import sys
import tempfile

SESSION = "/run/aemu/session"
CHUNK, LIMIT = 1 << 16, 1 << 20
TIME, SHORT = 840, 80   # s, for an installation and for anything else. Then this ends, and what it started with it


class Late(Exception):
    pass


def end(*_: object) -> None:
    os.killpg(0, signal.SIGKILL)


def late(*_: object) -> None:
    signal.signal(signal.SIGALRM, end)
    signal.alarm(20)   # to have Android forget what it got
    raise Late


def ask(cmd: list[str]) -> tuple[int, str]:
    """Its answer, up to a limit: what apps say about themselves is theirs."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = p.stdout.read(LIMIT)
    p.stdout.close()
    return p.wait(), said.decode(errors="replace").strip()


def android(*cmd: str) -> str:
    return ask(["waydroid", "shell", "--", *cmd])[1]


def waydroid_app(*args: str) -> int:
    """As ChromeOS's user, whose own files Python mustn't run here: outside its service, that user would be less locked in."""
    code, said = ask(["setpriv", "--reuid=chronos", "--regid=chronos", "--init-groups", "--no-new-privs", "--bounding-set=-all", "--inh-caps=-all",
                      "env", "-i", "PATH=/usr/bin:/bin", "HOME=/home/chronos", "PYTHONNOUSERSITE=1", f"XDG_RUNTIME_DIR={SESSION}",
                      f"DBUS_SESSION_BUS_ADDRESS=unix:path={SESSION}/bus", "waydroid", "app", *args])
    print(said)
    return code


def write(session: str, n: int, size: int) -> str:
    """One file into Android's installer. It may give up in the middle: then its answer says why."""
    with tempfile.TemporaryFile() as answer:   # not a pipe, which nobody would empty meanwhile
        p = subprocess.Popen(["waydroid", "shell", "--", "cmd", "package", "install-write", "-S", str(size), session, f"{n}.apk", "-"],
                             stdin=subprocess.PIPE, stdout=answer, stderr=subprocess.STDOUT)
        left = size
        try:
            while left:
                part = sys.stdin.buffer.raw.read(min(CHUNK, left))
                if not part:
                    p.kill()
                    return "The file broke off before its end."
                p.stdin.write(part)
                left -= len(part)
        except BrokenPipeError:
            pass
        except Late:
            p.kill()
            raise
        finally:
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
            try:
                p.wait()
            except Late:
                p.kill()
                raise
        answer.seek(0)
        return answer.read(LIMIT).decode(errors="replace").strip()


def install(sizes: list[int]) -> str:
    made = android("cmd", "package", "install-create", "-r", "-S", str(sum(sizes)))
    session = made.partition("[")[2].partition("]")[0]
    if not session.isdigit():
        return made
    try:
        for n, size in enumerate(sizes):
            said = write(session, n, size)
            if not said.startswith("Success"):
                break
        else:
            said = android("cmd", "package", "install-commit", session)
    except Late:
        said = "Android didn't finish installing it in time."
    if not said.startswith("Success"):
        android("cmd", "package", "install-abandon", session)
    return said


def main(what: str, *args: str) -> int:
    if android("getprop", "sys.boot_completed") != "1":
        print("Android is still starting.")
        return 3
    if what == "apps":
        return waydroid_app("list")
    if what == "open":
        if re.search(rf"^\s*taskId=\d+: {re.escape(args[0])}/.* visible=true", android("am", "stack", "list"), re.M):
            print("already open")
        return waydroid_app("launch", args[0])
    if what == "id":
        print(android("sqlite3", "/data/data/com.google.android.gsf/databases/gservices.db", "select value from main where name = 'android_id'"))
    if what == "install":
        said = install([int(x) for x in args])
        print(said or "Android didn't answer.")
        return 0 if said.startswith("Success") else 1
    return 0


if __name__ == "__main__":
    os.setpgrp()
    installing = sys.argv[1] == "install"
    signal.signal(signal.SIGALRM, late if installing else end)
    signal.alarm(TIME if installing else SHORT)
    sys.exit(main(*sys.argv[1:]))
CTL
  chmod 755 /usr/local/sbin/aemu-android-ctl

  cat > /etc/systemd/system/aemu-android.service <<UNIT
[Unit]
Description=Android in ChromeOS
Wants=waydroid-container.service
After=waydroid-container.service aemu-chromebook.service
PartOf=aemu-chromebook.service

[Service]
User=chronos
Group=$group
ExecStartPre=+/usr/local/sbin/aemu-android-clean
ExecStart=/usr/local/bin/aemu-android
Restart=always
RestartSec=3
KillMode=mixed
TimeoutStopSec=10
NoNewPrivileges=yes
CapabilityBoundingSet=
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=/home/chronos /run/aemu

[Install]
WantedBy=aemu-chromebook.service
UNIT
elif [ -e /etc/systemd/system/aemu-android.service ]; then
  # Turned off: Android's apps and data stay on the disk, for when it is turned on again.
  systemctl disable --quiet --now aemu-android waydroid-container
fi

systemctl daemon-reload
systemctl enable --quiet aemu-chromebook
if [ "$android" = on ]; then systemctl enable --quiet waydroid-container aemu-android; systemctl start waydroid-container; fi
systemctl restart aemu-chromebook   # and Android with it
echo "$mark" > /var/lib/aemu-setup
echo "ChromeOS is installed."
