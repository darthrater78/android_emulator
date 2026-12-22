#!/bin/bash
# Turns a fresh Debian 13 VM into a Chromebook: ChromeOS on a virtual screen that only answers on a private Unix socket.
# aemu.py runs it inside the VM, as root, on the first start and again whenever this file or the ChromeOS build changes:
#   bash -s -- BUILD SHA256 GROUP MARK     ChromeOS's zip is already at /var/tmp/chromeos.zip
# GROUP is the one that may open the screen's socket: aemu.py's own login, which carries the screen to the Mac over SSH.
# Safe to run again; the user's ChromeOS profile (/home/chronos) is never touched.
set -euo pipefail
build="$1" sha256="$2" group="$3" mark="$4"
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

# ChromeOS only comes for Intel processors: Rosetta runs it, with Debian's Intel libraries.
dpkg --add-architecture amd64
# Without the service that keeps Rosetta's translations: for ChromeOS it takes over 7 GB of memory once, which a Chromebook doesn't
# have. Linux then ends it halfway, and ChromeOS never opens again with what it leaves. Translating as it goes starts as fast.
# Lima writes that service anew at each start, so a condition that is never met keeps it off.
mkdir -p /etc/systemd/system/rosettad.service.d
printf '[Unit]\nConditionPathExists=!/\n' > /etc/systemd/system/rosettad.service.d/aemu.conf
systemctl daemon-reload
systemctl stop rosettad 2>/dev/null || true
rm -f /var/cache/rosettad/*.aotcache
# At its first boot Debian updates its package lists too: waits for that instead of failing on its lock.
cloud-init status --wait >/dev/null 2>&1 || true
libs=(libc6 libstdc++6 libnss3 libasound2t64 libcups2t64 libdbus-1-3 libgbm1 libegl1 libgl1 libgl1-mesa-dri libxkbcommon0
  libxkbcommon-x11-0 libx11-6 libx11-xcb1 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxrandr2 libxtst6 libxi6
  libatk1.0-0t64 libatk-bridge2.0-0t64 libpango-1.0-0 libcairo2 libudev1 libpulse0 libdrm2 libpci3 libffi8)
packages=(tigervnc-standalone-server unattended-upgrades unzip x11-xserver-utils fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji
  fonts-liberation "${libs[@]/%/:amd64}")
have=$(dpkg-query -W -f='${db:Status-Status}\n' "${packages[@]}" 2>/dev/null | grep -cx installed || true)
# Only if something is missing: a Chromebook that is Offline has to get through a new version of this script too.
if [ "$have" -lt "${#packages[@]}" ]; then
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
while kill -0 "$screen" 2>/dev/null; do
  # Each crash leaves a report of 300 MB that nobody reads: a ChromeOS that keeps crashing would fill the disk.
  rm -rf "$HOME/.config/chromium/Crash Reports"
  # Without sync and Google sign-in, ChromeOS opens straight to the desktop of its placeholder user.
  # Its profiler interrupts each thread many times a second at first, which makes Rosetta fail more often. Without it, ChromeOS can still
  # crash while it starts on a busy Mac: this loop then starts it again.
  /opt/chromeos/chrome-chromeos/chrome --ash-host-window-bounds=0+0-"$size" --user-data-dir="$HOME/chromeos" \
    --use-system-clipboard --disable-sync --disable-gaia-services --no-first-run --disable-stack-profiler >/dev/null 2>&1 </dev/null &
  browser=$!
  wait "$browser"
  sleep 2
done
exit 1
SESSION
chmod 755 /usr/local/bin/aemu-chromebook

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
systemctl daemon-reload
systemctl enable --quiet aemu-chromebook
systemctl restart aemu-chromebook
echo "$mark" > /var/lib/aemu-setup
echo "ChromeOS is installed."
