#!/usr/bin/env python3
"""android-emu for macOS (Apple Silicon): the per-user backend of the web manager.

src/webui/server.py calls it for every change. Everything lives in the
user's own Library: no admin rights, no sudo, no Java.

  ~/Library/Application Support/android-emu/   SDK, devices, manager, state
  ~/Library/Logs/android-emu/                  one log per device + manager + adb
  ~/Library/LaunchAgents/local.android-emu.*   manager and adb server (start at login)

Devices run as LaunchAgents too, but their plists stay in the app folder so they
start only when asked. Each shows the normal emulator window on the Mac, and the
web manager's Video view reaches it through the private adb server.

A Chromebook is different: ChromeOS in a small Linux VM of its own (Lima), with no window on the Mac. See "Chromebooks".
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import errno
import fcntl
import hashlib
import http.client
import json
import os
import plistlib
import pwd
import re
import secrets
import shlex
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterator

VERSION = "@@VERSION@@"
REPO_URL = "@@REPO_URL@@"

HOME = Path.home()
BASE = Path(os.environ.get("AEMU_BASE", str(HOME / "Library/Application Support/android-emu")))
LOGS = Path(os.environ.get("AEMU_LOGS", str(HOME / "Library/Logs/android-emu")))
AGENTS = Path(os.environ.get("AEMU_AGENTS", str(HOME / "Library/LaunchAgents")))
APPLICATIONS = Path(os.environ.get("AEMU_APPLICATIONS", str(HOME / "Applications")))
DESKTOP_FOLDER = Path(os.environ.get("AEMU_DESKTOP", str(HOME / "Desktop")))
APP = BASE / "app"
WEB_UI = APP / "web-ui"
BIN = BASE / "bin" / "aemu"
PYTHON = BASE / "python" / "bin" / "python3"
SDK = BASE / "sdk"
DEVICES = BASE / "devices"
SNAPSHOTS = BASE / "snapshots"
NETFILTER = APP / "netfilter.dylib"
CHROMEBOOK_SETUP = APP / "chromebook.sh"
CHROMEOS = BASE / "chromeos"   # what every Chromebook is made from: Lima, Debian and ChromeOS
VMS = BASE / "vm"              # one Linux VM per Chromebook (Lima's own folder)
ANDROID_HOME_DIR = BASE / "home"
STATE = BASE / "state"
RUN = BASE / "run"
DEVICE_AGENTS = BASE / "agents"
TLS = BASE / "tls"
WEB_STATE = STATE / "web"
DEVICES_FILE = STATE / "devices.json"
SETTINGS_FILE = STATE / "settings.json"
SAVED_EXTENSIONS_FILE = STATE / "extensions.json"
TOLD_FILE = STATE / "told.json"   # the version this Mac was last told about
LOCK_FILE = STATE / "lock"
PARTS_LOCK = STATE / "parts.lock"   # held while a part of Chromebooks downloads, which a starting one does without the lock above
RESTORE_JOURNAL = STATE / "restoring.json"   # present only while a snapshot restore swaps files
ADB_SOCK = RUN / "adb.sock"
PORT_FILE = RUN / "manager.port"   # its size is the manager's port, which the filter keeps Android away from

LABEL = "local.android-emu"
KEYCHAIN_SERVICE = "android-emu-web-ui-key"
LAUNCHCTL = "/bin/launchctl"
SECURITY = "/usr/bin/security"
CURL = "/usr/bin/curl"
UNZIP = "/usr/bin/unzip"

DEF_TZ = "America/New_York"
DEF_WEBUI_IP = "127.0.0.1"
DEF_WEBUI_PORT = 8443
WINDOWS = ("minimized", "hidden", "normal")   # a device's window on this Mac: in the Dock, none at all, or open
DNS_MODES = ("mac", "network")   # which DNS servers devices get: those set on this Mac, or only those the network's DHCP gave it
ON_OFF = ("on", "off")
DEFAULT_SIZE = 6
DEFAULT_CORES = 4
MAX_SLOTS = 16
# Consoles at 5600.. stay outside the 5554-5585 range that Android Studio's own adb
# server scans, so this install and a normal Android Studio setup never see each other.
CONSOLE_BASE = 5600

REPO_BASE = "https://dl.google.com/android/repository/"
REPO_XML = REPO_BASE + "repository2-3.xml"
SYSIMG_BASE = REPO_BASE + "sys-img/"          # + TAG/sys-img2-3.xml
PLAYSTORE, PLAYSTORE_16K, DESKTOP = "google_apis_playstore", "google_apis_playstore_ps16k", "android-desktop"
TAG_DISPLAY = {PLAYSTORE: "Google Play", PLAYSTORE_16K: "Google Play", DESKTOP: "Desktop"}
# Phones and tablets come from Google's stable channel. Desktop images with the Play Store and a Chrome that runs
# extensions start at 37.1 and are only in beta so far.
OLDEST = {PLAYSTORE: (34,), PLAYSTORE_16K: (34,), DESKTOP: (37, 1)}
CHANNELS = {PLAYSTORE: ("channel-0",), PLAYSTORE_16K: ("channel-0",), DESKTOP: ("channel-0", "channel-1")}
# Devices made before each one remembered its own image.
FIRST_IMAGE = {"phone": f"34/{PLAYSTORE}", "tablet": f"34/{PLAYSTORE}", "desktop": f"37.1/{DESKTOP}"}
SCRCPY_VER = "3.3.3"
SCRCPY_SHA256 = "7e70323ba7f259649dd4acce97ac4fefbae8102b2c6d91e2e7be613fd5354be0"
SCRCPY_URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{SCRCPY_VER}/scrcpy-server-v{SCRCPY_VER}"

# Google's sample device-policy app. Inside a desktop device it may give Chrome policies, which is what locks an extension.
DPC_VER, DPC_PKG = "9.0.12", "com.afwsamples.testdpc"
DPC_SHA256 = "aad38c1f608b1c7289405c4e866977f5d231502643ce2e2401a7c305808f9c00"
DPC_URL = f"https://github.com/googlesamples/android-testdpc/releases/download/v{DPC_VER}/TestDPC_{DPC_VER}.apk"
STORE_UPDATES = "https://clients2.google.com/service/update2/crx"

# Chromebooks. Exact builds, checked against these SHA-256 sums. ChromeOS is a snapshot of Google's own open-source build.
LIMA_VER = "2.3.1"
LIMA_SHA256 = "79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1"
LIMA_URL = f"https://github.com/lima-vm/lima/releases/download/v{LIMA_VER}/lima-{LIMA_VER}-Darwin-arm64.tar.gz"
# Ubuntu, whose kernel can run Android too. Chromebooks made up to 2026.12.22-2 have Debian 13, and keep it until a reset.
LINUX_VER = "20261215"
LINUX_SHA256 = "a5c9c84c6b89a67016c83631a0007570cf47c8ad19c35721ec33c0b8a699a867"
LINUX_URL = f"https://cloud-images.ubuntu.com/minimal/releases/resolute/release-{LINUX_VER}/ubuntu-26.04-minimal-cloudimg-arm64.img"
CHROMEOS_BUILD, CHROMEOS_VERSION = "1779628", "162.0.8232.0"
CHROMEOS_SHA256 = "a12295c82f3acff893e53074d3dc23577c555dd26002d180e6ec256dbb870d43"
CHROMEOS_URL = f"https://commondatastorage.googleapis.com/chromium-browser-snapshots/Linux_ChromiumOS_Full/{CHROMEOS_BUILD}/chrome-chromeos.zip"
LIMA, LINUX, CHROMEOS_ZIP = CHROMEOS / f"lima-{LIMA_VER}", CHROMEOS / f"ubuntu-{LINUX_VER}.img", CHROMEOS / f"chromeos-{CHROMEOS_BUILD}.zip"
# Android for a Chromebook that has it: Waydroid's own packages for this Ubuntu, and its Android 13 with the Play Store.
# The "arm64_only" images: the others also run 32-bit apps, which Apple's processors can't.
WAYDROID_URL, WAYDROID_IMAGES = "https://repo.waydro.id/dists/resolute/", "https://sourceforge.net/projects/waydroid/files/images/"
ANDROID_BUILD = "20260927-20261022-1.6.3"
ANDROID_IMAGES = {
    "system.img": ("system/lineage/waydroid_arm64_only/lineage-20.0-20260927-GAPPS-waydroid_arm64_only-system.zip",
                   "29bf7d8b0a795f2b6972acc6bebb3607afc357b8d91a5e95310335bda87a728d"),
    "vendor.img": ("vendor/waydroid_arm64_only/lineage-20.0-20261022-MAINLINE-waydroid_arm64_only-vendor.zip",
                   "b634f6376cd20accfa835a78381e16f076057f8ca9a538a17282f25af04b44cc")}
WAYDROID_DEBS = {
    "libglibutil_1.0.80_arm64.deb": "4d6d148e8a067bf1494d916136382aca307899ba68cd8348f66b360e010cc0ae",
    "libgbinder_1.1.45_arm64.deb": "686e5d9372f54ddae261bd3db922ffc41b4b91e0c05ea9d498f4ac567f19451e",
    "python3-gbinder_1.3.1_arm64.deb": "4b37ccea79d57999637f10c5a13806dce32b6d0b10d26b3c137cb52f0c69a814",
    "waydroid_1.6.3_all.deb": "06bedda98365f6e54c312c3f6551528f1ac60cf1684e726183a779eb66817797"}
LINUX_ROSETTA = Path("/Library/Apple/usr/libexec/oah/RosettaLinux/rosetta")
CHROMEBOOK = "chromebook"
# What a Chromebook is, apart from its settings: its disk, its firmware's memory, what this app noted about it, and the key
# its Linux is known by, without which an older disk would be taken for a stranger after a reset.
VM_STATE = ("disk", "vz-efi", "aemu.json", "ssh.known_hosts")
CHROMEBOOK_RAM, CHROMEBOOK_SIZE, CHROMEBOOK_MIN_SIZE = 4, 20, 12   # GB
ANDROID_RAM, ANDROID_MIN_RAM, ANDROID_SIZE, ANDROID_MIN_SIZE = 8, 6, 24, 16   # GB, for a Chromebook with Android
SOCKET_PATH_MAX = 103          # macOS takes no longer path for a Unix socket

RELEASE_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}(?:-\d{1,3})?\Z")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}\Z")
NOT_A_NAME = {"all", "adb", "autostart", "manager", "update"}   # a word of ours, or the name of a log of ours
TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}\Z")
IP_RE = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\Z")
SIZE_RE = re.compile(r"^(\d{3,4})x(\d{3,4})\Z")
USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\Z")
EXTENSION_RE = re.compile(r"^[a-p]{32}\Z")   # a Chrome Web Store ID
UPDATE_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?/[A-Za-z0-9._~/?=&%+-]{0,300}\Z")   # no quotes, spaces or ";"
IMAGE_RE = re.compile(rf"^(\d{{2,3}}(?:\.\d{{1,2}})?)/({PLAYSTORE}|{PLAYSTORE_16K}|{DESKTOP})\Z")   # "37.2/google_apis_playstore"
LABEL_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,40}\Z")   # the name of a saved extension, in anyone's own words
VERSION_RE = re.compile(r"^\d{2,3}(?:\.\d{1,2})?\Z")
PACKAGE_RE = re.compile(r"^(?=.{3,200}\Z)[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+\Z")   # an Android app's own name
VM_RE = re.compile(r"^cb[1-9]\d?\Z")       # a Chromebook's VM
HEX_RE = re.compile(r"^[0-9a-f]{40}\Z|^[0-9a-f]{64}\Z")

# By default all emulators share one netsimd process for Wi-Fi, and it dies with the device that started it, cutting
# off the others. Without this feature each emulator runs its own Wi-Fi.
OWN_WIFI = "-WiFiPacketStream"

# From API 37 the emulator draws through ANGLE by default, which leaves magenta blocks in Chrome; the Mac's own OpenGL
# doesn't (emulator 37.3.10, Apple M6).
GPU_FROM_37 = ["-gpu", "host", "-feature", f"-GuestAngle,-Vulkan,{OWN_WIFI}"]
GPU_BEFORE = ["-gpu", "auto", "-feature", OWN_WIFI]

# What Android can reach, enforced by src/macos/netfilter.c. The order matters: the filter knows them by number.
NET_PROFILES = ("home", "outside", "restricted", "offline")
NO_FILTER = "The network filter isn't in this build: it has to be built on a Mac."

# Hardware per type: pixel_8 / pixel_tablet screens, RAM in MB. "desktop" is Google's
# desktop Android (shelf, resizable windows, Play Store, Chrome with extensions), its closest image to a Chromebook.
PROFILES: dict[str, dict[str, Any]] = {
    "phone": {"device": "pixel_8", "width": 1080, "height": 2400, "density": 420, "ram": 3072, "orientation": "portrait"},
    "tablet": {"device": "pixel_tablet", "width": 2560, "height": 1600, "density": 320, "ram": 4096, "orientation": "landscape"},
    "desktop": {"device": "desktop_large", "width": 1920, "height": 1080, "density": 160, "ram": 4096, "orientation": "landscape"},
}
KINDS = (*PROFILES, CHROMEBOOK)


class Fail(Exception):
    """A user-facing error: printed without a traceback, exit 1."""


def say(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- small helpers
def run(cmd: list[str], timeout: int = 60, check: bool = False, **kw: Any) -> subprocess.CompletedProcess[str]:
    p = subprocess.run(cmd, stdin=kw.pop("stdin", subprocess.DEVNULL), capture_output=True, text=True,
                       timeout=timeout, errors="replace", **kw)
    if check and p.returncode != 0:
        raise Fail(f"{Path(cmd[0]).name} failed: {(p.stderr or p.stdout).strip()[:400]}")
    return p


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def stage_json(path: Path, data: Any) -> Path:
    """Writes a private (0600), fsynced temp file next to path, ready for os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        return Path(tmp)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data: Any) -> None:
    """Atomic, private write (0600)."""
    tmp = stage_json(path, data)
    try:
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def is_chromebook(d: dict[str, Any]) -> bool:
    return d["type"] == CHROMEBOOK


def valid_device(d: Any) -> bool:
    return (isinstance(d, dict) and bool(NAME_RE.match(str(d.get("name", "")))) and d.get("type") in KINDS
            and bool(VM_RE.match(str(d.get("vm", ""))) if is_chromebook(d) else IMAGE_RE.match(str(d.get("image", FIRST_IMAGE[d["type"]]))))
            and isinstance(d.get("slot"), int) and isinstance(d.get("size"), int))


def devices() -> list[dict[str, Any]]:
    """The device list. A damaged file stops everything: read as "no devices", Clean up would offer to delete them all."""
    if not DEVICES_FILE.exists():
        return []
    data = read_json(DEVICES_FILE, None)
    if not isinstance(data, list) or not all(map(valid_device, data)):
        raise Fail(f"The device list is damaged, so nothing was changed: {DEVICES_FILE}")
    return data


def save_devices(devs: list[dict[str, Any]]) -> None:
    write_json(DEVICES_FILE, sorted(devs, key=lambda d: d["slot"]))


def settings() -> dict[str, Any]:
    s = read_json(SETTINGS_FILE, {})
    s = s if isinstance(s, dict) else {}
    s.setdefault("tz", DEF_TZ)
    s.setdefault("webui_ip", DEF_WEBUI_IP)
    s.setdefault("webui_port", DEF_WEBUI_PORT)
    if s.get("dns") not in DNS_MODES:   # an install from before this setting keeps what it did
        s["dns"] = "network" if SETTINGS_FILE.exists() else "mac"
    if s.get("windows") not in WINDOWS:
        s["windows"] = WINDOWS[0]
    for key in ("notify", "login"):
        if s.get(key) not in ON_OFF:
            s[key] = "on"
    return s


def find_device(name: str) -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise Fail("Names are lowercase letters, digits and dashes (up to 31).")
    for d in devices():
        if d["name"] == name:
            return d
    raise Fail(f"No device named {name}.")


def android_devices() -> list[dict[str, Any]]:
    return [d for d in devices() if not is_chromebook(d)]


def console_port(slot: int) -> int:
    return CONSOLE_BASE + 2 * (slot - 1)


def serial_of(d: dict[str, Any]) -> str:
    return f"emulator-{console_port(d['slot'])}"


# An image is written "API/TAG", as in Google's index: "37.2/google_apis_playstore".
def image_of(d: dict[str, Any]) -> str:
    return str(d.get("image") or FIRST_IMAGE[d["type"]])


def api_of(image: str) -> tuple[int, ...]:
    return tuple(map(int, image.split("/")[0].split(".")))


def android_name(image: str) -> str:
    """"Android 17 (API 37.2)": since API 31 the Android version is the API level minus 20."""
    return f"Android {api_of(image)[0] - 20} (API {image.split('/')[0]})"


def image_rel(image: str) -> str:
    api, tag = image.split("/")
    return f"system-images/android-{api}/{tag}/arm64-v8a"


def has_image(image: str) -> bool:
    return (SDK / image_rel(image) / "system.img").exists()


def installed_images() -> list[str]:
    found = [f"{p.parts[-4].removeprefix('android-')}/{p.parts[-3]}" for p in SDK.glob("system-images/*/*/arm64-v8a/system.img")]
    return sorted((i for i in found if IMAGE_RE.match(i)), key=api_of)


def images_in_use() -> set[str]:
    """What devices and their snapshots need."""
    return {image_of(d) for d in android_devices()} | {s["image"] for d in android_devices() for s in snapshots(d["name"])}


def android_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(ANDROID_HOME=str(SDK), ANDROID_SDK_ROOT=str(SDK), ANDROID_USER_HOME=str(ANDROID_HOME_DIR / ".android"),
               HOME=str(ANDROID_HOME_DIR), ADB_SERVER_SOCKET=f"localfilesystem:{ADB_SOCK}")
    return env


def adb(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return run([str(SDK / "platform-tools/adb")] + args, timeout=timeout, env=android_env())


class Lock:
    """The install-wide lock every changing command holds (the page shows it as busy)."""

    def __init__(self, wait: float = 0.2, inherit: bool = False, recover: bool = True) -> None:
        self.wait = wait   # seconds; small default rides out a transient is_busy() probe
        self.inherit = inherit
        self.recover = recover

    def _finish_enter(self) -> "Lock":
        if self.recover:
            try:
                recover_restore()
            except BaseException as e:
                self.__exit__()
                if isinstance(e, OSError):
                    raise Fail(f"A snapshot was being restored when it broke off, and that can't be undone yet: {e}. "
                               "If the disk is full, make room, for example with Clean up. Then try again.") from None
                raise
        return self

    def __enter__(self) -> "Lock":
        if self.inherit:
            raw = os.environ.pop("AEMU_LOCK_FD", "")
            if raw.isdigit():
                fd = int(raw)
                try:
                    if LOCK_FILE.exists() and os.path.samestat(os.fstat(fd), LOCK_FILE.stat()):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        os.set_inheritable(fd, False)
                        self.f = os.fdopen(fd, "a+", encoding="utf-8")
                        return self._finish_enter()
                except OSError:
                    pass
        STATE.mkdir(parents=True, exist_ok=True)
        self.f = open(LOCK_FILE, "a+", encoding="utf-8")
        end, told = time.monotonic() + self.wait, False
        step = 0.02 if self.wait < 1 else 0.2
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self._finish_enter()
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                    self.f.close()
                    raise
                if time.monotonic() >= end:
                    self.f.close()
                    raise Fail("Another change is running. Try again when it's done.") from None
                if self.wait >= 1 and not told:
                    say("Waiting for another change to finish...")
                    told = True
            time.sleep(step)

    def __exit__(self, *exc: Any) -> None:
        try:
            fcntl.flock(self.f, fcntl.LOCK_UN)
        finally:
            self.f.close()


def is_busy() -> bool:
    try:
        f = open(LOCK_FILE, "rb")
    except FileNotFoundError:
        return False
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return True
            raise
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


# ---------------------------------------------------------------- launchd
def domain() -> str:
    return f"gui/{os.getuid()}"


def agent_state(label: str) -> dict[str, Any]:
    """{'loaded', 'pid', 'exit'} from launchctl print; not loaded if launchctl is missing."""
    if not Path(LAUNCHCTL).exists():
        return {"loaded": False, "pid": None, "exit": None}
    p = run([LAUNCHCTL, "print", f"{domain()}/{label}"], timeout=10)
    if p.returncode != 0:
        return {"loaded": False, "pid": None, "exit": None}
    pid = re.search(r"^\s*pid = (\d+)", p.stdout, re.M)
    code = re.search(r"^\s*last exit code = (-?\d+)", p.stdout, re.M)
    return {"loaded": True, "pid": int(pid.group(1)) if pid else None, "exit": int(code.group(1)) if code else None}


def trim_log(log: Path) -> None:
    """Before an agent starts: keeps one older copy once its log passes 5 MB (launchd never rotates it)."""
    try:
        if log.stat().st_size > 5 * 1024 * 1024:
            os.replace(log, log.with_suffix(".old.log"))
    except FileNotFoundError:
        pass


def agent_load(plist: Path, label: str) -> None:
    if agent_state(label)["loaded"]:
        run([LAUNCHCTL, "kickstart", f"{domain()}/{label}"], timeout=30, check=True)
        return
    run([LAUNCHCTL, "bootstrap", domain(), str(plist)], timeout=30, check=True)


def agent_unload(label: str, timeout: int = 90) -> None:
    if not agent_state(label)["loaded"]:
        return
    run([LAUNCHCTL, "bootout", f"{domain()}/{label}"], timeout=timeout)
    end = time.monotonic() + timeout   # bootout can return before the job is gone; loading it again then fails
    while agent_state(label)["loaded"]:
        if time.monotonic() > end:
            raise Fail(f"{label} didn't stop in time.")
        time.sleep(0.2)


def write_plist(path: Path, label: str, args: list[str], log: Path, keep_alive: Any, env: dict[str, str] | None = None,
                at_load: bool = True, exit_timeout: int = 20) -> None:
    data: dict[str, Any] = {
        "Label": label, "ProgramArguments": args, "RunAtLoad": at_load, "KeepAlive": keep_alive,
        "StandardOutPath": str(log), "StandardErrorPath": str(log), "ProcessType": "Interactive",
        "ExitTimeOut": exit_timeout, "WorkingDirectory": str(BASE), "Umask": 0o077,
    }
    if env:
        data["EnvironmentVariables"] = env
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            plistlib.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def device_label(name: str) -> str:
    return f"{LABEL}.device.{name}"


def device_plist(name: str) -> Path:
    return DEVICE_AGENTS / f"{device_label(name)}.plist"


def device_state(d: dict[str, Any]) -> str:
    st = agent_state(device_label(d["name"]))
    if not st["loaded"]:
        return "inactive"
    if st["pid"]:
        return "active" if read_json(RUN / f"{d['name']}.json", {"ready": False}).get("ready", True) else "activating"
    return "failed" if st["exit"] not in (None, 0) else "inactive"


# ---------------------------------------------------------------- downloads and the SDK
def fetch(url: str, dest: Path, timeout: int = 1800) -> None:
    """HTTPS only, TLS 1.2+, through macOS curl so the Mac's own trust store (and any company CA) applies."""
    if not url.startswith("https://"):
        raise Fail(f"Refusing a non-HTTPS download: {url}")
    p = run([CURL, "-fsSL", "--proto", "=https", "--tlsv1.2", "--max-time", str(timeout), "-o", str(dest), url],
            timeout=timeout + 30)
    if p.returncode != 0:
        raise Fail(f"Download failed ({url}): {p.stderr.strip()[:300]}")


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path, algo: str, expected: str) -> None:
    got = file_digest(path, algo)
    if not HEX_RE.match(expected) or got != expected:
        path.unlink(missing_ok=True)
        raise Fail(f"{path.name}: {algo} checksum mismatch (expected {expected}, got {got}); refusing to install.")


def _tag(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def _child(e: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in e if _tag(c) == name), None)


def _revision(pkg: ET.Element) -> tuple[int, ...]:
    rev = _child(pkg, "revision")
    if rev is None:
        return (0,)
    return tuple(int(c.text or 0) for c in rev if (c.text or "").isdigit())


def _archive_for_mac(pkg: ET.Element) -> tuple[str, str, str] | None:
    """(url, algo, checksum) of the archive that runs on macOS arm64, if any."""
    archives = _child(pkg, "archives")
    for a in (archives if archives is not None else []):
        host, arch = _child(a, "host-os"), _child(a, "host-arch")
        if host is not None and host.text != "macosx":
            continue
        if arch is not None and arch.text not in ("aarch64", "arm64"):
            continue
        done = _child(a, "complete")
        url = _child(done, "url") if done is not None else None
        csum = _child(done, "checksum") if done is not None else None
        if url is not None and csum is not None and url.text and csum.text:
            algo = (csum.attrib.get("type") or "sha1").lower()
            if algo in ("sha1", "sha256"):
                return url.text.strip(), algo, csum.text.strip().lower()
    return None


def parse_index(xml_path: Path) -> ET.Element:
    # Google's index over TLS; ElementTree never fetches external entities and Python 3.13's expat
    # refuses entity-expansion bombs. The size cap bounds the rest (the real files are under 1 MB).
    if xml_path.stat().st_size > 20_000_000:
        raise Fail(f"{xml_path.name} is unexpectedly large; refusing to parse it.")
    return ET.parse(xml_path).getroot()  # nosec B314


def pick_package(xml_path: Path, path: str, channels: tuple[str, ...] = ("channel-0",)) -> dict[str, Any]:
    """The newest macOS arm64 build of an SDK package from the given channels (stable only by default), with its license."""
    root = parse_index(xml_path)
    licenses = {lic.attrib.get("id"): (lic.text or "") for lic in root if _tag(lic) == "license"}
    best: dict[str, Any] | None = None
    for pkg in root:
        if _tag(pkg) != "remotePackage" or pkg.attrib.get("path") != path:
            continue
        ch = _child(pkg, "channelRef")
        if ch is not None and ch.attrib.get("ref") not in channels:
            continue
        arch = _archive_for_mac(pkg)
        if arch is None:
            continue
        lic = _child(pkg, "uses-license")
        lic_id = lic.attrib.get("ref", "") if lic is not None else ""
        cand = {"path": path, "rev": _revision(pkg), "url": arch[0], "algo": arch[1], "sum": arch[2],
                "license_id": lic_id, "license": licenses.get(lic_id, "")}
        if best is None or cand["rev"] > best["rev"]:
            best = cand
    if best is None:
        raise Fail(f"Google's repository has no usable macOS arm64 build of {path}.")
    return best


def license_hash(text: str) -> str:
    # sdkmanager's format for an accepted license (an id, not a security check).
    return hashlib.sha1(text.strip().encode("utf-8"), usedforsecurity=False).hexdigest()


def license_accepted(lic_id: str, text: str) -> bool:
    f = SDK / "licenses" / lic_id
    try:
        return license_hash(text) in f.read_text(encoding="utf-8").split()
    except OSError:
        return False


def accept_licenses(pkgs: list[dict[str, Any]], assume_yes: bool) -> None:
    """Shows each license not yet accepted and records the answer the way sdkmanager does."""
    for lic_id, text in {p["license_id"]: p["license"] for p in pkgs if p["license_id"]}.items():
        if license_accepted(lic_id, text):
            continue
        if not assume_yes:
            if not sys.stdin.isatty():
                raise Fail(f"Google's license '{lic_id}' has to be accepted first. On the Mac, run this in Terminal, then try again:\n"
                           '  "$HOME/Library/Application Support/android-emu/bin/aemu" --licenses')
            print(f"\n---- {lic_id} ----\n{text.strip()}\n")
            if input(f"Accept '{lic_id}'? Type yes: ").strip().lower() != "yes":
                raise Fail("License not accepted; nothing was installed.")
        f = SDK / "licenses" / lic_id
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"\n{license_hash(text)}", encoding="utf-8")


def install_zip(pkg: dict[str, Any], base_url: str, dest: Path) -> None:
    """Downloads, verifies and unpacks one SDK package into dest (replacing it)."""
    url = pkg["url"] if pkg["url"].startswith("https://") else base_url + pkg["url"]
    if "/" in pkg["url"] and not pkg["url"].startswith("https://dl.google.com/"):
        raise Fail(f"Unexpected download location for {pkg['path']}: {pkg['url']}")
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        z = Path(tmp) / "pkg.zip"
        say(f"Downloading {pkg['path']} ({'.'.join(map(str, pkg['rev']))})...")
        fetch(url, z)
        verify(z, pkg["algo"], pkg["sum"])
        out = Path(tmp) / "x"
        # macOS unzip keeps the executable bits and symlinks the emulator needs, and skips ../ paths.
        run([UNZIP, "-q", str(z), "-d", str(out)], timeout=1800, check=True)
        tops = [p for p in out.iterdir() if not p.name.startswith(".")]
        if len(tops) != 1 or not tops[0].is_dir():
            raise Fail(f"{pkg['path']}: unexpected archive layout.")
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tops[0]), str(dest))


def wanted_packages(images: list[str], tmp: Path) -> list[tuple[dict[str, Any], str, Path]]:
    """(package, download base, where it goes) for the newest emulator, platform-tools and builds of these images."""
    repo = tmp / "repo.xml"
    fetch(REPO_XML, repo, timeout=300)
    return [(pick_package(repo, "emulator"), REPO_BASE, SDK / "emulator"),
            (pick_package(repo, "platform-tools"), REPO_BASE, SDK / "platform-tools"),
            *(image_package(image, tmp) for image in images)]


def install_sdk(images: list[str], assume_yes: bool) -> None:
    """Installs or updates the emulator, platform-tools and these system images."""
    SDK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        todo = [w for w in wanted_packages(images, Path(tmp)) if not sdk_package_current(w[0], w[2])]
        accept_licenses([w[0] for w in todo], assume_yes)
        for w in todo:
            install_package(*w)


def index_base(tag: str) -> str:
    return f"{SYSIMG_BASE}{PLAYSTORE if tag == PLAYSTORE_16K else tag}/"   # both Play Store builds are in one index


def image_index(tag: str, tmp: Path) -> Path:
    xml = tmp / f"{index_base(tag).split('/')[-2]}.xml"
    if not xml.exists():
        fetch(index_base(tag) + "sys-img2-3.xml", xml, timeout=300)
    return xml


def image_package(image: str, tmp: Path) -> tuple[dict[str, Any], str, Path]:
    api, tag = image.split("/")
    pkg = pick_package(image_index(tag, tmp), f"system-images;android-{api};{tag};arm64-v8a", CHANNELS[tag])
    return pkg, index_base(tag), SDK / image_rel(image)


def offered_images(kind: str) -> list[str]:
    """Every Android version Google offers for this type now, newest first. New ones show up by themselves."""
    best: dict[tuple[int, ...], str] = {}
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        for tag in ((DESKTOP,) if kind == "desktop" else (PLAYSTORE, PLAYSTORE_16K)):   # the usual build first
            root = parse_index(image_index(tag, Path(tmp)))
            for pkg in root:
                m = re.fullmatch(rf"system-images;android-([0-9.]+);{tag};arm64-v8a", pkg.attrib.get("path", ""))
                ch = _child(pkg, "channelRef")
                image = f"{m[1]}/{tag}" if m else ""
                if IMAGE_RE.match(image) and api_of(image) >= OLDEST[tag] and (ch is None or ch.attrib.get("ref") in CHANNELS[tag]):
                    best.setdefault(api_of(image), image)
    return [best[k] for k in sorted(best, reverse=True)]


def pick_image(kind: str, version: str | None) -> str:
    """The image for "37.2", or the newest one. Without a connection, one that is already here will do."""
    if version is not None and not VERSION_RE.match(version):
        raise Fail("The Android version is an API level, for example 37.2.")
    try:
        images = offered_images(kind)
    except Fail:
        images = [i for i in reversed(installed_images()) if (i.endswith(f"/{DESKTOP}")) == (kind == "desktop")]
    match = [i for i in images if version is None or i.split("/")[0] == version]
    if not match:
        raise Fail(f"Google offers no Android {version or 'image'} for a {kind} now. See --android-versions.")
    return match[0]


def cmd_licenses(assume_yes: bool) -> None:
    """Asks for every license that adding a phone, tablet or desktop can need, so the page never has to."""
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        accept_licenses([w[0] for w in wanted_packages([pick_image("phone", None), pick_image("desktop", None)], Path(tmp))], assume_yes)
    say("Google's licenses are accepted.")


def sdk_complete(images: list[str]) -> bool:
    return all((SDK / tool / ".aemu-revision").exists() for tool in ("emulator", "platform-tools")) and all(map(has_image, images))


def ensure_image(image: str) -> None:
    if has_image(image):
        return
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        pkg, base_url, dest = image_package(image, Path(tmp))
        accept_licenses([pkg], False)
        install_package(pkg, base_url, dest)


def install_package(pkg: dict[str, Any], base_url: str, dest: Path) -> None:
    install_zip(pkg, base_url, dest)
    (dest / ".aemu-revision").write_text(".".join(map(str, pkg["rev"])), encoding="utf-8")


def sdk_package_current(pkg: dict[str, Any], dest: Path) -> bool:
    try:
        return (dest / ".aemu-revision").read_text(encoding="utf-8").strip() == ".".join(map(str, pkg["rev"]))
    except OSError:
        return False


# ---------------------------------------------------------------- AVD files (no avdmanager, so no Java)
def avd_home(name: str) -> Path:
    return DEVICES / name


def avd_dir(name: str) -> Path:
    return avd_home(name) / f"{name}.avd"


def base_config(d: dict[str, Any]) -> dict[str, str]:
    p = PROFILES[d["type"]]
    return {
        "AvdId": d["name"], "avd.ini.displayname": d["name"], "avd.ini.encoding": "UTF-8",
        "PlayStore.enabled": "true", "abi.type": "arm64-v8a", "hw.cpu.arch": "arm64",
        "hw.device.name": p["device"], "hw.device.manufacturer": "Google",
        "hw.lcd.width": str(p["width"]), "hw.lcd.height": str(p["height"]), "hw.lcd.density": str(p["density"]),
        "hw.initialOrientation": p["orientation"], "hw.mainKeys": "no", "hw.sdCard": "no",
        "hw.accelerometer": "yes", "hw.audioInput": "no", "hw.camera.back": "none", "hw.camera.front": "none",
        "showDeviceFrame": "no", "skin.dynamic": "yes", "fastboot.forceColdBoot": "yes",
    }


def owned_config(d: dict[str, Any]) -> dict[str, str]:
    """Keys set on every start, replacing any earlier value (the emulator keeps the first of a repeated key)."""
    image = image_of(d)
    api, tag = image.split("/")
    return {"image.sysdir.1": image_rel(image) + "/", "tag.id": tag, "tag.display": TAG_DISPLAY[tag], "target": f"android-{api}",
            "hw.ramSize": str(PROFILES[d["type"]]["ram"]), "hw.cpu.ncore": str(d.get("cores", DEFAULT_CORES)),
            "hw.keyboard": "yes", "hw.keyboard.lid": "no", "hw.gpu.enabled": "yes", "hw.gpu.mode": "auto"}


def read_ini(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        k, sep, v = line.partition("=")
        if sep and k.strip() and k.strip() not in out:
            out[k.strip()] = v.strip()
    return out


def write_ini(path: Path, values: dict[str, str]) -> None:
    for k, v in values.items():
        if "\n" in k or "\n" in v or "=" in k:
            raise Fail("Bad AVD setting.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")


def prepare_avd(d: dict[str, Any]) -> None:
    """Creates the AVD on first use, then applies the keys this script owns."""
    ad = avd_dir(d["name"])
    cfg = read_ini(ad / "config.ini") or base_config(d)
    if cfg.get("AvdId") != d["name"]:   # a renamed device, or a snapshot from before that
        cfg.update({"AvdId": d["name"], "avd.ini.displayname": d["name"]})
        (ad / "hardware-qemu.ini").unlink(missing_ok=True)   # the emulator writes it again, with the new paths
    cfg.update(owned_config(d))
    if not (ad / "userdata-qemu.img").exists():   # storage can change until the first boot
        cfg["disk.dataPartition.size"] = f"{d['size']}G"
    write_ini(ad / "config.ini", cfg)
    write_ini(avd_home(d["name"]) / f"{d['name']}.ini",
              {"avd.ini.encoding": "UTF-8", "path": str(ad), "target": cfg["target"]})
    for lock in ad.glob("*.lock"):              # left behind by an unclean stop; they block the next boot
        shutil.rmtree(lock, ignore_errors=True) if lock.is_dir() else lock.unlink(missing_ok=True)


# ---------------------------------------------------------------- device runner (inside the device's LaunchAgent)
def announce_once(port: int) -> None:
    """Once the emulator's adb port is open, sends the 'host:emulator:PORT' message it would send to TCP 5037."""
    msg = f"host:emulator:{port}".encode()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(ADB_SOCK))
            s.sendall(b"%04x" % len(msg) + msg)
    except OSError:
        pass


def announce(port: int, stop: threading.Event) -> None:
    """Keeps the private adb server (socket only, never TCP 5037) aware of the emulator, also after it restarts."""
    while not stop.is_set():
        listed = adb(["devices"], timeout=10).stdout if (SDK / "platform-tools/adb").exists() else ""
        known = f"emulator-{port - 1}\t" in listed
        if not known:
            announce_once(port)
        stop.wait(10 if known else 5)


def sign_in_desktop(d: dict[str, Any], stop: threading.Event) -> None:
    """After a restart the desktop image waits at a user picker, offline. Picks its first real user (a PIN still applies)."""
    while not stop.wait(3):
        if adb_out(d, "getprop sys.boot_completed").strip() != "1":
            continue
        if adb_out(d, "am get-current-user").strip() != "0":
            return
        user = re.search(r"UserInfo\{([1-9]\d*):", adb_out(d, "pm list users"))
        if user:
            adb_out(d, f"am switch-user {user.group(1)}")
            return


def keyboard_mark(name: str) -> Path:
    return RUN / f"{name}.keyboard"     # there while someone wants the on-screen keyboard; gone when the device stops


def hide_keyboard(d: dict[str, Any], stop: threading.Event) -> None:
    """The on-screen keyboard is off at every start, on every device. Turning it on lasts until the device stops."""
    while not stop.wait(2) and not keyboard_mark(d["name"]).exists():
        if adb_out(d, "getprop sys.boot_completed").strip() != "1":
            continue
        if d["type"] == "desktop" and adb_out(d, "am get-current-user").strip() == "0":
            continue   # the user who gets the desktop isn't signed in yet
        adb_out(d, KEYBOARD_HIDE)
        if "/" in adb_out(d, "settings --user $(am get-current-user) get secure aemu_keyboard_main"):
            say("[android-emu] on-screen keyboard: off")
            return


def graceful_stop(serial: str, child: subprocess.Popen[bytes]) -> None:
    """Flushes Android's data and powers it off before the emulator is killed, so userdata is never torn."""
    # Android's own shutdown writes out settings still in memory; "reboot -p" alone cuts the last second or two off.
    adb(["-s", serial, "shell", "svc power shutdown || { sync; reboot -p; }"], timeout=10)
    for _ in range(50):
        if child.poll() is not None:
            return
        time.sleep(0.5)
    adb(["-s", serial, "emu", "kill"], timeout=5)
    try:
        child.wait(10)
    except subprocess.TimeoutExpired:
        child.kill()


def dhcp_dns() -> list[str]:
    """The DNS servers the LAN's DHCP gave this Mac, even if a VPN or a manual entry overrides them on the Mac."""
    route = run(["/sbin/route", "-n", "get", "default"], timeout=5).stdout
    first = re.search(r"interface: (en\d+)", route)
    names = run(["/sbin/ifconfig", "-l"], timeout=5).stdout.split()
    for nic in dict.fromkeys(([first.group(1)] if first else []) + [n for n in names if re.fullmatch(r"en\d+", n)]):
        packet = run(["/usr/sbin/ipconfig", "getpacket", nic], timeout=5).stdout
        m = re.search(r"^domain_name_server \(ip_mult\): \{([^}]*)\}", packet, re.M)
        servers = [x.strip() for x in m.group(1).split(",") if IP_RE.match(x.strip())] if m else []
        if servers:
            return servers[:4]   # the emulator takes at most four
    return []


def mac_dns() -> list[str]:
    """The DNS servers this Mac uses now, whether from its settings, a VPN or DHCP."""
    first = run(["/usr/sbin/scutil", "--dns"], timeout=5).stdout.partition("resolver #2")[0]
    return [ip for ip in re.findall(r"nameserver\[\d+\] : (\S+)", first) if IP_RE.match(ip)][:4]


def device_dns() -> list[str]:
    """What a device gets when it starts. Empty: it asks the Mac, which happens when no server is known."""
    return dhcp_dns() if settings()["dns"] == "network" else mac_dns()


def emulator_args(d: dict[str, Any], s: dict[str, Any], dns: list[str]) -> list[str]:
    say(f"[android-emu] DNS: {', '.join(dns) or 'none found, using the Mac settings'}")
    return [str(SDK / "emulator/emulator"), "-avd", d["name"], "-port", str(console_port(d["slot"])),
            "-accel", "on", *(GPU_FROM_37 if api_of(image_of(d)) >= (37,) else GPU_BEFORE), "-no-audio", "-no-boot-anim", "-no-snapshot", "-no-metrics",
            "-timezone", s["tz"], *(["-no-window"] if s["windows"] == "hidden" else []),
            *(["-dns-server", ",".join(dns)] if dns else [])]


def filter_mark(name: str) -> Path:
    return RUN / f"{name}.filter"       # made by the filter itself, once it is inside the emulator


def profile_file(name: str) -> Path:
    return RUN / f"{name}.profile"      # its size is the profile's number, which the filter reads for every connection


def profile_of(d: dict[str, Any]) -> str:
    p = d.get("profile", "home")
    return p if p in NET_PROFILES else "offline"   # an unknown value must not open the LAN


def set_profile_file(d: dict[str, Any]) -> None:
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = RUN / f".{d['name']}.profile"
    tmp.write_bytes(b"x" * NET_PROFILES.index(profile_of(d)))
    os.replace(tmp, profile_file(d["name"]))


def filter_env(d: dict[str, Any], dns: list[str]) -> dict[str, str]:
    """Loads src/macos/netfilter.c into this device's emulator only. The home profile blocks nothing."""
    filter_mark(d["name"]).unlink(missing_ok=True)
    set_profile_file(d)
    return {"DYLD_INSERT_LIBRARIES": str(NETFILTER), "AEMU_ALLOW_DNS": ",".join(dns),
            "AEMU_FILTER_MARK": str(filter_mark(d["name"])), "AEMU_PROFILE_FILE": str(profile_file(d["name"])),
            "AEMU_PORT_FILE": str(PORT_FILE), "AEMU_WINDOW": settings()["windows"]}


def require_filter(d: dict[str, Any], stop: threading.Event, asked: threading.Event) -> None:
    """Fails closed: if the filter isn't in the emulator, the device is stopped rather than left on the LAN, or able
    to reach the manager's page for this Mac (server.py keeps that page shut until the filter is in)."""
    if not stop.wait(15) and not filter_mark(d["name"]).exists():
        say("[android-emu] The network filter didn't load: stopping the device.")
        asked.set()


def cmd_run(name: str) -> int:
    if RESTORE_JOURNAL.exists():
        with Lock():
            pass
    d, s = find_device(name), settings()
    if is_chromebook(d):
        return run_chromebook(d)
    prepare_avd(d)
    env = android_env()
    env["ANDROID_AVD_HOME"] = str(avd_home(name))
    serial = serial_of(d)
    say(f"[android-emu] booting {name} (adb: {serial}, window on this Mac)")
    dns = device_dns()
    if not NETFILTER.exists():
        say("[android-emu] The network filter is missing: not starting.")
        return 0   # not a crash: launchd must not retry
    say(f"[android-emu] network profile: {profile_of(d)}")
    env.update(filter_env(d, dns))
    child = subprocess.Popen(emulator_args(d, s, dns), env=env, stdin=subprocess.DEVNULL)
    RUN.mkdir(parents=True, exist_ok=True)
    write_json(RUN / f"{name}.json", {"pid": child.pid, "since": time.strftime("%Y-%m-%d %H:%M:%S"), "guard": True})
    stop, asked = threading.Event(), threading.Event()
    threading.Thread(target=announce, args=(console_port(d["slot"]) + 1, stop), daemon=True).start()
    keyboard_mark(name).unlink(missing_ok=True)
    threading.Thread(target=hide_keyboard, args=(d, stop), daemon=True).start()
    if d["type"] == "desktop":
        threading.Thread(target=sign_in_desktop, args=(d, stop), daemon=True).start()
    threading.Thread(target=require_filter, args=(d, stop, asked), daemon=True).start()

    # The handler only sets a flag: shutting down from inside it would deadlock on Popen's wait lock.
    signal.signal(signal.SIGTERM, lambda signum, frame: asked.set())
    try:
        while child.poll() is None:
            if asked.wait(0.5):
                stop.set()
                graceful_stop(serial, child)
        code = child.returncode
    finally:
        stop.set()
        for left in (RUN / f"{name}.json", filter_mark(name), profile_file(name), keyboard_mark(name)):
            left.unlink(missing_ok=True)
    # A stop we asked for is a clean exit (launchd must not restart it); a crash keeps its code.
    return 0 if asked.is_set() else code


# ---------------------------------------------------------------- Chromebooks
# Each one is an Ubuntu VM (Lima, on Apple's own virtualization) that runs ChromeOS on a virtual screen. The VM shares no
# files with the Mac, and only Lima's own SSH port shows up on it, on loopback: the screen is a Unix socket in the VM, which Lima's SSH connection carries
# to RUN/screen-NAME.sock, and the manager shows that to whoever is signed in. src/macos/chromebook.sh sets up the inside.
@contextlib.contextmanager
def parts_lock(wait: bool) -> Iterator[None]:
    STATE.mkdir(parents=True, exist_ok=True)
    with open(PARTS_LOCK, "a", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Fail("A download for a Chromebook is still running. Try again when it's done.") from None
        yield


def install_part(what: str, url: str, sha256: str, dest: Path) -> None:
    if dest.exists():
        return
    with parts_lock(wait=True):
        if not dest.exists():   # another Chromebook may just have fetched it
            fetch_part(what, url, sha256, dest)


def fetch_part(what: str, url: str, sha256: str, dest: Path) -> None:
    CHROMEOS.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=str(CHROMEOS), prefix=".tmp-") as tmp:
        got = Path(tmp) / "download"
        say(f"Downloading {what}...")
        fetch(url, got)
        verify(got, "sha256", sha256)
        if url.endswith(".tar.gz"):
            out = Path(tmp) / "x"
            with tarfile.open(got) as t:
                t.extractall(out, filter="data")
            got = out
        os.replace(got, dest)


def android_file(name: str) -> Path:
    return CHROMEOS / f"android-{name}"


def android_files() -> set[Path]:
    return {android_file(url.rsplit("/", 1)[1]) for url, _ in ANDROID_IMAGES.values()} | {android_file(deb) for deb in WAYDROID_DEBS}


def install_lima() -> None:
    install_part(f"Lima {LIMA_VER}", LIMA_URL, LIMA_SHA256, LIMA)


def install_chromeos() -> None:
    install_part(f"ChromeOS build {CHROMEOS_BUILD}", CHROMEOS_URL, CHROMEOS_SHA256, CHROMEOS_ZIP)


def install_android() -> None:
    for deb, sha256 in WAYDROID_DEBS.items():
        install_part(f"Android's Linux part ({deb.partition('_')[0]})", WAYDROID_URL + deb, sha256, android_file(deb))
    for image, (url, sha256) in ANDROID_IMAGES.items():
        install_part(f"Android 13 ({image})", f"{WAYDROID_IMAGES}{url}/download", sha256, android_file(url.rsplit("/", 1)[1]))


def install_chromebook_parts(android: bool = False) -> None:
    """All that a new Chromebook is made from. They share it, so only the first one downloads it. One that exists has its own
    copy of most, and asks only for what it lacks: it has to start without a connection too."""
    install_lima()
    install_part("Ubuntu 26.04", LINUX_URL, LINUX_SHA256, LINUX)
    install_chromeos()
    if android:
        install_android()


def limactl(args: list[str], timeout: int = 60, **kw: Any) -> subprocess.CompletedProcess[str]:
    return run([str(LIMA / "bin/limactl"), "--tty=false", *args], timeout=timeout, env={**os.environ, "LIMA_HOME": str(VMS)}, **kw)


def in_vm(d: dict[str, Any], cmd: list[str], timeout: int = 60, **kw: Any) -> subprocess.CompletedProcess[str]:
    return limactl(["shell", "--workdir", "/", d["vm"], *cmd], timeout=timeout, **kw)


def vm_answers(d: dict[str, Any], cmd: tuple[str, ...] = ("true",)) -> bool:
    try:
        return in_vm(d, list(cmd), timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def chromeos_is_up(d: dict[str, Any]) -> bool:
    """ChromeOS itself, not only the still black virtual screen: Rosetta translates it first, which
    takes a while. Its helper processes ("zygotes") start right after that."""
    return vm_answers(d, ("pgrep", "-f", "--", "--type=zygote")) and screen_answers(d["name"])


def screen_socket(name: str) -> Path:
    return RUN / f"screen-{name}.sock"   # server.py looks for it by this name


def vm_config(d: dict[str, Any], dns: list[str]) -> dict[str, Any]:
    """Lima's settings for one Chromebook. No mounts, and nothing that listens in the VM appears on the Mac."""
    dns = [ip for ip in dns if not ip.startswith("127.")]   # a server on the Mac itself: inside the VM that would be the VM
    return {
        "vmType": "vz", "arch": "aarch64", "images": [{"location": str(LINUX), "arch": "aarch64", "digest": f"sha256:{LINUX_SHA256}"}],
        "cpus": d.get("cores", DEFAULT_CORES), "memory": f"{d.get('memory', CHROMEBOOK_RAM)}GiB", "disk": f"{d['size']}GiB",
        "vmOpts": {"vz": {"rosetta": {"enabled": True, "binfmt": True}}},
        "timezone": settings()["tz"], "mounts": [], "containerd": {"system": False, "user": False}, "video": {"display": "none"},
        "user": {"name": "linux"}, "ssh": {"loadDotSSHPubKeys": False, "forwardAgent": False},
        # The LAN's own DNS servers, as for the other devices. Without any, Lima asks the ones this Mac uses.
        "hostResolver": {"enabled": not dns}, "dns": dns,
        "portForwards": [{"guestSocket": "/run/aemu/screen.sock", "hostSocket": str(screen_socket(d["name"]))},
                         {"guestIP": "0.0.0.0", "guestPortRange": [1, 65535], "proto": "any", "ignore": True}],   # nosec B104 (turns forwarding off)
    }


def write_vm_config(d: dict[str, Any], dns: list[str]) -> None:
    write_json(VMS / d["vm"] / "lima.yaml", vm_config(d, dns))   # JSON is YAML too


def create_vm(d: dict[str, Any]) -> None:
    """A new, empty VM for this Chromebook, in place of any earlier one."""
    VMS.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.rmtree(VMS / d["vm"], ignore_errors=True)
    with tempfile.TemporaryDirectory(dir=str(CHROMEOS), prefix=".tmp-") as tmp:
        config = Path(tmp) / "vm.yaml"
        write_json(config, vm_config(d, device_dns()))
        p = limactl(["create", f"--name={d['vm']}", str(config)], timeout=600)
    if p.returncode != 0:
        shutil.rmtree(VMS / d["vm"], ignore_errors=True)
        raise Fail(f"Couldn't create the Linux VM: {p.stderr.strip()[-400:]}")


def need_rosetta() -> None:
    """ChromeOS is only built for Intel processors. This is Rosetta's part for Linux VMs: a Mac can have it without the one for
    Mac apps."""
    if not LINUX_ROSETTA.exists():
        raise Fail("A Chromebook needs Apple's Rosetta, which this Mac doesn't have yet. In Terminal, run: softwareupdate --install-rosetta "
                   "Then add the Chromebook again.")


def new_vm(name: str) -> str:
    """A free name for the VM of a Chromebook of that name."""
    vm = next(f"cb{i}" for i in range(1, 100) if not (VMS / f"cb{i}").exists())
    # Lima adds a random ending of 17 characters while it opens its connection.
    if len(os.fsencode(screen_socket(name))) > SOCKET_PATH_MAX or len(os.fsencode(VMS / vm / "ssh.sock")) + 17 > SOCKET_PATH_MAX:
        raise Fail("macOS can't make a connection with a path this long: pick a shorter name.")
    return vm


def has_android(d: dict[str, Any]) -> bool:
    return bool(d.get("android_apps"))


def runs_debian(d: dict[str, Any]) -> bool:
    """A Chromebook made up to 2026.12.22-2: its Linux can't run Android. One that hasn't started yet is made with Ubuntu."""
    info = vm_info(d)
    return bool(info.get("build")) and info.get("os") != "ubuntu"


def room_for_android(d: dict[str, Any]) -> None:
    if has_android(d) and d.get("memory", CHROMEBOOK_RAM) < ANDROID_MIN_RAM:
        raise Fail(f"Android apps need at least {ANDROID_MIN_RAM} GB of memory. {ANDROID_RAM} is better.")
    if has_android(d) and d["size"] < ANDROID_MIN_SIZE:
        raise Fail(f"Android apps need at least {ANDROID_MIN_SIZE} GB of storage, and {d['name']} has {d['size']}. Storage can change with a reset.")


def add_chromebook(a: argparse.Namespace) -> None:
    if a.android:
        raise Fail("--android is for Android devices. For Android apps on a Chromebook: --android-apps on.")
    android = a.android_apps == "on"
    with Lock():
        devs = devices()
        name = new_device_name(CHROMEBOOK, a.name, devs)
        vm = new_vm(name)
        d = {"name": name, "type": CHROMEBOOK, "slot": free_slot(devs), "vm": vm,
             "size": checked_int(a.data_size, CHROMEBOOK_MIN_SIZE, 512, "Storage") or (ANDROID_SIZE if android else CHROMEBOOK_SIZE),
             "cores": checked_int(a.cores, 1, os.cpu_count() or 1, "CPU cores") or DEFAULT_CORES,
             "memory": checked_int(a.memory, 3, 64, "Memory") or (ANDROID_RAM if android else CHROMEBOOK_RAM), "profile": a.net_profile or "home",
             "android_apps": android}
        room_for_android(d)
        need_rosetta()
        install_chromebook_parts(android)
        create_vm(d)
        save_devices(devs + [d])
        say(f"Added Chromebook {name}. Its first start installs ChromeOS{' and Android' if android else ''}, which takes a few minutes.")
        start(d)


def setup_mark(build: str, android: bool) -> str:
    """Changes with anything that has to be installed in the VM again."""
    return hashlib.sha256(CHROMEBOOK_SETUP.read_bytes() + build.encode() + (ANDROID_BUILD.encode() if android else b"")).hexdigest()


def vm_info_file(d: dict[str, Any]) -> Path:
    return VMS / d["vm"] / "aemu.json"


def vm_info(d: dict[str, Any]) -> dict[str, Any]:
    """What was last seen inside the VM: its Linux ("os"), its ChromeOS ("build", "version"), its Android ("android") and how many Linux updates wait ("linux")."""
    info = read_json(vm_info_file(d), {})
    return info if isinstance(info, dict) else {}


def note_vm_info(d: dict[str, Any], **seen: Any) -> None:
    write_json(vm_info_file(d), {**vm_info(d), **seen})


def send_android(d: dict[str, Any]) -> None:
    """Android's images and packages, unless this build is there. Unpacked on the way: the zips never take up space in the VM."""
    where = "/etc/waydroid-extra/images"
    if in_vm(d, ["cat", f"{where}/.build"]).stdout.strip() == ANDROID_BUILD:
        if vm_info(d).get("android") != ANDROID_BUILD:
            note_vm_info(d, android=ANDROID_BUILD)
        return
    install_android()
    say("[android-emu] Copying Android into the Chromebook...")

    def check(p: subprocess.CompletedProcess[str]) -> None:
        if p.returncode != 0:
            raise Fail(f"Couldn't copy Android into the VM: {p.stderr.strip()[-300:] or 'no reason given'}. Press Start to try again.")
    check(in_vm(d, ["sudo", "rm", "-rf", "/var/lib/aemu-android"]))   # what an attempt that broke off left
    check(in_vm(d, ["sudo", "mkdir", "-p", where, "/var/lib/aemu-android"]))
    for deb in WAYDROID_DEBS:
        with open(android_file(deb), "rb") as f:
            check(in_vm(d, ["sudo", "dd", f"of=/var/lib/aemu-android/{deb}", "bs=1M", "status=none"], timeout=300, stdin=f))
    for image, (url, _) in ANDROID_IMAGES.items():
        with subprocess.Popen(["/usr/bin/unzip", "-p", str(android_file(url.rsplit("/", 1)[1])), image], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as unpack:
            p = in_vm(d, ["sudo", "dd", f"of={where}/{image}.new", "bs=1M", "status=none"], timeout=900, stdin=unpack.stdout)
        check(p)
        if unpack.returncode != 0:
            raise Fail(f"Couldn't unpack {image}. Press Start to try again.")
    # Only now in place of an older Android, which may be running.
    in_vm_script(d, f"systemctl stop aemu-android waydroid-container 2>/dev/null || true\ncd {where}\n"
                 + "".join(f"mv {image}.new {image}\n" for image in ANDROID_IMAGES) + f"echo {ANDROID_BUILD} > .build\n", 90)
    note_vm_info(d, android=ANDROID_BUILD)


VM_STATUS = """grep '^ID=' /etc/os-release
echo "BUILD=$(cat /opt/chromeos/.build 2>/dev/null)"
echo "SETUP=$(cat /var/lib/aemu-setup 2>/dev/null)\""""


def set_up_vm(d: dict[str, Any], update: bool = False) -> None:
    """Installs ChromeOS in the VM unless this exact setup is already there. A Chromebook keeps the ChromeOS it has, also
    when this app knows a newer one, until someone asks for the update."""
    seen = dict(x.split("=", 1) for x in in_vm(d, ["sh", "-c", VM_STATUS]).stdout.splitlines() if "=" in x)
    system, have = seen.get("ID", ""), seen.get("BUILD", "")
    if system not in ("ubuntu", "debian") or "SETUP" not in seen:   # no answer mustn't pass for an old Linux or a missing ChromeOS
        raise Fail("Linux in the VM didn't say what it is. Press Start to try again.")
    build = have if have.isdigit() and not update else CHROMEOS_BUILD
    if vm_info(d) and vm_info(d).get("os") != system:
        note_vm_info(d, os=system)
    android = has_android(d) and system == "ubuntu"
    mark = setup_mark(build, android)
    if seen["SETUP"] == mark:
        if vm_info(d).get("build") != build:   # the note was lost
            note_vm_info(d, os=system, build=build, version=CHROMEOS_VERSION if build == CHROMEOS_BUILD else "")
        return
    say("[android-emu] Installing or updating what this Chromebook needs. The first time takes a few minutes.")
    if build != have:
        install_chromeos()
        for left in (2, 1, 0):   # right after its first boot, the VM sometimes isn't ready for it yet
            with open(CHROMEOS_ZIP, "rb") as f:
                p = in_vm(d, ["sudo", "dd", "of=/var/tmp/chromeos.zip", "bs=1M", "status=none"], timeout=600, stdin=f)
            if p.returncode == 0:
                break
            say(f"[android-emu] Couldn't copy ChromeOS into the VM: {p.stderr.strip()[-300:] or 'no reason given'}")
            if not left:
                raise Fail("Couldn't copy ChromeOS into the VM. Press Start to try again.")
            time.sleep(5)
    if android:
        send_android(d)
    with open(CHROMEBOOK_SETUP, "rb") as f:
        p = in_vm(d, ["sudo", "bash", "-s", "--", build, CHROMEOS_SHA256, "linux", mark, "on" if android else "off"], timeout=1800, stdin=f)
    say(p.stdout.strip())
    if p.returncode != 0:
        raise Fail(f"Setting up ChromeOS failed: {p.stderr.strip()[-800:]}")
    if build == CHROMEOS_BUILD:
        note_vm_info(d, os=system, build=build, version=CHROMEOS_VERSION)


# Linux installs its security updates by itself, once a day. These two are for the rest. Another apt may be at work.
LINUX_LISTS = """for try in $(seq 60); do
  apt-get update -q >/dev/null 2>/var/tmp/apt.err && break
  if [ "$try" = 60 ] || ! grep -q 'get lock' /var/tmp/apt.err; then cat /var/tmp/apt.err >&2; exit 1; fi
  sleep 5
done
"""
LINUX_UPGRADE = LINUX_LISTS + """export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confold full-upgrade -yq
apt-get -o DPkg::Lock::Timeout=600 autoremove -yq
"""


def in_vm_script(d: dict[str, Any], script: str, timeout: int) -> str:
    with tempfile.TemporaryFile("w+", encoding="utf-8") as f:
        f.write("set -euo pipefail\n" + script)
        f.seek(0)
        p = in_vm(d, ["sudo", "bash", "-s"], timeout=timeout, stdin=f)
    if p.returncode != 0:
        raise Fail(f"Linux on {d['name']} couldn't be updated or checked: {p.stderr.strip()[-600:]}")
    return p.stdout


def count_linux_updates(d: dict[str, Any], ask: bool, timeout: int = 400) -> int:
    out = in_vm_script(d, (LINUX_LISTS if ask else "") + "apt-get -s full-upgrade", timeout)
    n = len(re.findall(r"^Inst ", out, re.M))
    note_vm_info(d, linux=n)
    return n


def newer_chromeos(d: dict[str, Any]) -> bool:
    """Whether this app knows a newer ChromeOS than the Chromebook has. An older app must not offer the way back."""
    build = str(vm_info(d).get("build") or "")
    return build.isdigit() and int(build) < int(CHROMEOS_BUILD)


def cut_connections(d: dict[str, Any]) -> None:
    """Every open connection of the VM but Lima's own SSH one. Android's are in a network of their own, out of sight of the first."""
    in_vm_script(d, "ss -K -tu state connected '( sport != :22 )' >/dev/null; resolvectl flush-caches\n"
                 "if command -v waydroid >/dev/null && in=$(lxc-info -P /var/lib/waydroid/lxc -n waydroid -p -H 2>/dev/null) && [ -n \"$in\" ]; then\n"
                 "  nsenter -t \"$in\" -n ss -K -tu state connected >/dev/null || ! kill -0 \"$in\" 2>/dev/null\nfi\n", 30)   # or it just stopped


def need_internet(d: dict[str, Any]) -> None:
    if profile_of(d) == "offline":
        raise Fail(f"{d['name']} is Offline: pick another network profile first.")


def running_chromebook(name: str) -> dict[str, Any]:
    d = find_device(name)
    if not is_chromebook(d):
        raise Fail(f"{name} isn't a Chromebook.")
    if device_state(d) != "active":
        raise Fail(f"Start {name} first.")
    return d


def cmd_update_linux(name: str) -> None:
    with Lock():
        d = running_chromebook(name)
        need_internet(d)
        n = count_linux_updates(d, True)
        if not n:
            say(f"Linux on {name} is up to date.")
            return
        say(f"Installing {n} Linux update{'s' if n > 1 else ''} on {name}...")
        in_vm_script(d, LINUX_UPGRADE, 3000)
        left = count_linux_updates(d, False)
        say(f"Restarting {name} to use {'them' if n > 1 else 'it'}.")
        stop(d)
        start(d)
    say(f"Linux on {name} is up to date." if not left else f"{left} Linux updates still wait on {name}: its makers hold them back for now.")


def cmd_update_chromeos(name: str) -> None:
    with Lock():
        d = running_chromebook(name)
        if not newer_chromeos(d):
            say(f"{name} has the newest ChromeOS this app was tested with, or a newer one.")
            return
        install_chromeos()
        say(f"Updating {name} to ChromeOS {CHROMEOS_VERSION}. Its windows close; its files, settings and extensions stay.")
        set_up_vm(d, update=True)
        say("Opening it. The first time takes up to a minute longer...")
        wait_for(lambda: chromeos_is_up(d), threading.Event(), 300, "ChromeOS")
    say(f"{name} has ChromeOS {CHROMEOS_VERSION}.")


def chromebook_updates(d: dict[str, Any]) -> dict[str, Any]:
    info = vm_info(d)
    has = f"ChromeOS {info['version']}" if info.get("version") else "ChromeOS"
    return {"chromeos": has, "chromeos_new": CHROMEOS_VERSION if newer_chromeos(d) else None,
            "linux_updates": info["linux"] if isinstance(info.get("linux"), int) else None}


def check_chromebooks() -> list[dict[str, Any]]:
    """For the update check: asks the Linux of every running Chromebook. A stopped one keeps what was last seen."""
    def ask(d: dict[str, Any]) -> None:
        with contextlib.suppress(Fail, OSError, subprocess.SubprocessError):
            count_linux_updates(d, True, 45)   # the page gives the whole check two minutes
    books = [d for d in devices() if is_chromebook(d)]
    asked = [threading.Thread(target=ask, args=(d,)) for d in books if device_state(d) == "active" and profile_of(d) != "offline"]
    for t in asked:
        t.start()
    for t in asked:
        t.join()
    return [{"device": d["name"], **chromebook_updates(d)} for d in books]


EXTENSION_DIR = "/usr/share/chromium/extensions"   # ChromeOS installs what is listed here by itself, when it opens


def chromebook_extensions(d: dict[str, Any]) -> dict[str, str]:
    """ID -> update URL, checked again: they go into a root shell in the VM."""
    noted = d.get("extensions")
    return {e: u for e, u in noted.items() if EXTENSION_RE.match(e) and UPDATE_URL_RE.match(str(u))} if isinstance(noted, dict) else {}


def apply_extensions(d: dict[str, Any]) -> bool:
    """Lists the extensions in the VM, and reopens ChromeOS if that changed anything. Returns whether it did."""
    files = "".join(f"printf '%s' '{json.dumps({'external_update_url': u, 'user_type': ['unmanaged', 'managed']})}' > \"$new/{e}.json\"\n"
                    for e, u in chromebook_extensions(d).items())
    script = (f"set -e; umask 022; mkdir -p {EXTENSION_DIR}; new=$(mktemp -d); chmod 755 \"$new\"\n{files}"
              f"if diff -r \"$new\" {EXTENSION_DIR} >/dev/null; then rm -r \"$new\"; exit; fi\n"
              f"rm -r {EXTENSION_DIR}; mv \"$new\" {EXTENSION_DIR}; systemctl restart aemu-chromebook; echo changed\n")
    with tempfile.TemporaryFile("w+", encoding="utf-8") as f:
        f.write(script)
        f.seek(0)
        p = in_vm(d, ["sudo", "bash", "-s"], stdin=f)
    if p.returncode != 0:
        raise Fail(f"Couldn't set the Chromebook's extensions: {p.stderr.strip()[-300:]}")
    return "changed" in p.stdout


def chromeos_has(d: dict[str, Any], ext: str) -> bool:
    return vm_answers(d, ("sudo", "sh", "-c", f"ls -d /home/chronos/chromeos/*/Extensions/{ext}/*"))


def change_extensions(name: str, change: Any) -> dict[str, Any]:
    """Saves the changed list. A running Chromebook gets it at once, a stopped one at its next start."""
    devs = devices()
    d = next((x for x in devs if x["name"] == name), None)
    if d is None or not is_chromebook(d):
        raise Fail(f"{name} isn't a Chromebook.")
    d["extensions"] = change(chromebook_extensions(d))
    save_devices(devs)
    if device_state(d) == "active":
        apply_extensions(d)
        wait_for(lambda: chromeos_is_up(d), threading.Event(), 60, "ChromeOS")
    return d


def add_chromebook_extension(name: str, ext: str, url: str | None) -> None:
    url = url or STORE_UPDATES
    if not EXTENSION_RE.match(ext):
        raise Fail("That isn't a Chrome extension ID (32 letters, a to p).")
    if not UPDATE_URL_RE.match(url):
        raise Fail("The update URL has to start with https:// and can't have spaces, quotes or semicolons.")
    with Lock():
        if device_state(find_device(name)) == "active":
            need_internet(find_device(name))
        d = change_extensions(name, lambda have: {**have, ext: url})
        if device_state(d) != "active":
            say(f"{name} installs {ext} at its next start.")
            return
        say("ChromeOS was reopened. Waiting for it to install the extension...")
        end = time.monotonic() + 60
        while not chromeos_has(d, ext):
            if time.monotonic() > end:
                raise Fail("ChromeOS hasn't installed it after a minute. Check the ID and the update URL. If it was removed inside ChromeOS before, "
                           "ChromeOS doesn't install it again until you reset the Chromebook.")
            time.sleep(2)
    say(f"Installed on {name}: {ext}.")


def cmd_remove_extension(name: str, ext: str) -> None:
    def without(have: dict[str, str]) -> dict[str, str]:
        if have.pop(ext, None) is None:
            raise Fail(f"{ext} isn't on the list of {name}.")
        return have
    with Lock():
        change_extensions(name, without)
    say(f"Removed {ext} from {name}.")


# ---- Android on a Chromebook. chromebook.sh puts the other half in the VM: aemu-android-ctl.
def android_book(name: str) -> dict[str, Any]:
    d = running_chromebook(name)
    if not has_android(d) or runs_debian(d):
        raise Fail(f"{name} doesn't have Android apps. Turn them on under Manage, or with --name {name} --android-apps on.")
    return d


def android_ctl(d: dict[str, Any], *args: str, timeout: int = 90, **kw: Any) -> str:
    p = in_vm(d, ["sudo", "/usr/local/sbin/aemu-android-ctl", *args], timeout=timeout, **kw)
    if p.returncode != 0:
        raise Fail(p.stdout.strip()[-600:] or p.stderr.strip()[-300:] or "Android didn't answer.")
    return p.stdout


def parse_apps(text: str) -> list[dict[str, str]]:
    """Waydroid's list, sorted by name. The names are the apps' own words: one line each, and not too long."""
    out = {m[2]: "".join(c for c in m[1] if c.isprintable()).strip()[:60] or m[2]
           for m in re.finditer(r"^Name: (.*)\npackageName: (.*)$", text, re.M) if PACKAGE_RE.match(m[2])}
    return sorted(({"package": p, "name": n} for p, n in out.items()), key=lambda x: x["name"].casefold())


def cmd_apps(name: str, as_json: bool) -> None:
    d = android_book(name)
    apps = parse_apps(android_ctl(d, "apps"))
    if as_json:
        number = android_ctl(d, "id").strip()   # what Google wants to know before it lets this Android use the Play Store
        print(json.dumps({"apps": apps, "id": number if number.isdigit() else None}))
        return
    for x in apps:
        say(f"{x['package']:<48} {x['name']}")


def cmd_open_app(name: str, package: str | None) -> None:
    if not PACKAGE_RE.match(package or ""):
        raise Fail("Name the app with --package, for example com.android.vending (--apps lists them).")
    had = "already open" in android_ctl(android_book(name), "open", str(package))
    say(f"{package} is already open on {name}." if had else f"Opened {package} on {name}.")


def cmd_install_apk(name: str, sizes: str | None) -> None:
    """The files of one app come one after another on stdin, and go straight to Android's installer. No lock: nothing here changes."""
    if not re.match(r"^[1-9]\d{0,10}(?:,[1-9]\d{0,10}){0,63}\Z", sizes or ""):
        raise Fail("--apk-sizes takes the size of each file in bytes, separated by commas.")
    try:
        android_ctl(android_book(name), "install", *str(sizes).split(","), timeout=870, stdin=sys.stdin.buffer)
    except subprocess.TimeoutExpired:
        raise Fail("Android didn't finish installing it in time.") from None
    say(f"Installed on {name}.")


def screen_answers(name: str) -> bool:
    """Whether the virtual screen greets us through the socket, as any VNC server does."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(screen_socket(name)))
            return s.recv(4) == b"RFB "
    except OSError:
        return False


def wait_for(ready: Any, asked: threading.Event, timeout: int, what: str) -> None:
    end = time.monotonic() + timeout
    while not ready():
        if asked.wait(2):
            return
        if time.monotonic() > end:
            raise Fail(f"{what} didn't answer in {timeout // 60} minutes.")


def vm_log(d: dict[str, Any]) -> Path:
    return VMS / d["vm"] / "ha.stderr.log"


def vm_crashed(d: dict[str, Any]) -> bool:
    """Lima only notes it, and goes on waiting for Linux."""
    try:
        return "VirtualMachineStateError" in vm_log(d).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def bring_up_chromebook(d: dict[str, Any], info: dict[str, Any], asked: threading.Event, failed: threading.Event) -> None:
    """Beside the VM: waits for Linux, sets ChromeOS up if needed, and reports the device as running once its screen is there."""
    try:
        # Not at its first answer: on a new VM, Lima still installs what it needs then, and opens its connection again after.
        wait_for(lambda: vm_answers(d, ("test", "-e", "/run/lima-boot-done")) or vm_crashed(d), asked, 600, "Linux")
        if vm_crashed(d):
            raise Fail("macOS's virtualization crashed while starting the VM. Start the Chromebook again.")
        if not asked.is_set():
            set_up_vm(d)
            say("[android-emu] opening ChromeOS")
            apply_extensions(d)
            wait_for(lambda: chromeos_is_up(d), asked, 300, "ChromeOS")
        if not asked.is_set():
            write_json(RUN / f"{d['name']}.json", {**info, "ready": True})
            say("[android-emu] ChromeOS is running")
            with contextlib.suppress(Fail, subprocess.SubprocessError):   # only a number for the page
                count_linux_updates(d, False)
    except (Fail, OSError, subprocess.SubprocessError) as e:
        if not asked.is_set():
            say(f"[android-emu] {e}")
            failed.set()
            asked.set()


def run_chromebook(d: dict[str, Any]) -> int:
    name = d["name"]
    if not NETFILTER.exists():
        say("[android-emu] The network filter is missing: not starting.")
        return 0
    dns = device_dns()
    write_vm_config(d, dns)
    say(f"[android-emu] network profile: {profile_of(d)}")
    say(f"[android-emu] starting {name} (Linux VM {d['vm']}, DNS: {', '.join(dns) or 'the Mac settings'})")
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in (screen_socket(name), vm_log(d)):
        old.unlink(missing_ok=True)
    # The same filter as Android's: from the VM, the Mac's loopback address is in reach (192.168.5.2), and with it the
    # manager's page that needs no sign-in.
    env = {**os.environ, "LIMA_HOME": str(VMS), **filter_env(d, dns)}
    child = subprocess.Popen([str(LIMA / "bin/limactl"), "--tty=false", "start", "--foreground", d["vm"]], env=env, stdin=subprocess.DEVNULL)
    info = {"pid": child.pid, "since": time.strftime("%Y-%m-%d %H:%M:%S"), "guard": True, "ready": False}
    write_json(RUN / f"{name}.json", info)
    stop, asked, failed = threading.Event(), threading.Event(), threading.Event()
    threading.Thread(target=require_filter, args=(d, stop, asked), daemon=True).start()
    threading.Thread(target=bring_up_chromebook, args=(d, info, asked, failed), daemon=True).start()
    signal.signal(signal.SIGTERM, lambda signum, frame: asked.set())
    try:
        while child.poll() is None:
            if asked.wait(0.5):
                stop.set()
                stop_vm(d, child)
        code = child.returncode
    finally:
        stop.set()
        for left in (RUN / f"{name}.json", filter_mark(name), profile_file(name), screen_socket(name)):
            left.unlink(missing_ok=True)
    return 1 if failed.is_set() else 0 if asked.is_set() else code or 1   # it never ends by itself unless something broke


def stop_vm(d: dict[str, Any], child: subprocess.Popen[bytes]) -> None:
    """Shuts Linux down, so its disk is never torn; pulls the plug if that takes too long (launchd waits 45 seconds)."""
    try:
        limactl(["stop", d["vm"]], timeout=30)
        child.wait(5)
    except subprocess.TimeoutExpired:
        child.kill()   # Apple's VM process ends with it


# ---------------------------------------------------------------- device commands
def device_agent(d: dict[str, Any]) -> None:
    # Never restarted by launchd, not even after a crash: a device runs only when someone starts it (or see autostart).
    write_plist(device_plist(d["name"]), device_label(d["name"]), [str(BIN), "--run", d["name"]],
                LOGS / f"{d['name']}.log", False, exit_timeout=45)


def autostart_plist() -> Path:
    return AGENTS / f"{LABEL}.autostart.plist"


def sync_autostart() -> None:
    """The login agent exists only while a device wants it. It isn't loaded here, so it first runs at the next login."""
    if not any(d.get("autostart") for d in devices()):
        autostart_plist().unlink(missing_ok=True)
        return
    write_plist(autostart_plist(), f"{LABEL}.autostart", [str(BIN), "--autostart-run"], LOGS / "autostart.log", False)


def cmd_autostart(name: str, on: bool) -> None:
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        d["autostart"] = on
        save_devices(devs)
        sync_autostart()
    say(f"{name} starts {'when you log in to this Mac' if on else 'only when you start it'}.")


def cmd_autostart_run() -> None:
    """At login. Waits for the network first, since a device takes its DNS servers from the LAN when it starts."""
    end = time.monotonic() + 60
    while not dhcp_dns() and time.monotonic() < end:
        time.sleep(2)
    for d in devices():
        if d.get("autostart") and device_state(d) not in ("active", "activating"):
            try:
                cmd_service("start", d["name"])
            except (Fail, subprocess.SubprocessError) as e:
                say(f"{d['name']}: {e}")   # the others still start


def start(d: dict[str, Any]) -> None:
    if is_chromebook(d):
        if not (VMS / d["vm"] / "lima.yaml").exists():
            raise Fail(f"The Linux VM of {d['name']} is gone: reset the Chromebook, or remove it.")
        install_lima()
    elif not has_image(image_of(d)):
        raise Fail(f"{android_name(image_of(d))} isn't installed: use Updates in the page, or --update-sdk.")
    if not NETFILTER.exists():
        raise Fail(NO_FILTER)
    LOGS.mkdir(parents=True, exist_ok=True, mode=0o700)
    trim_log(LOGS / f"{d['name']}.log")
    if not is_chromebook(d):
        ensure_adb(settings())
    device_agent(d)
    if not agent_state(device_label(d["name"]))["pid"]:
        agent_unload(device_label(d["name"]))   # launchd keeps a stopped device's old rules until it is loaded again
    agent_load(device_plist(d["name"]), device_label(d["name"]))
    say(f"Started {d['name']}.")


def stop(d: dict[str, Any]) -> None:
    agent_unload(device_label(d["name"]))
    (RUN / f"{d['name']}.json").unlink(missing_ok=True)
    say(f"Stopped {d['name']}.")


def targets(name: str) -> list[dict[str, Any]]:
    return devices() if name == "all" else [find_device(name)]


def cmd_service(verb: str, name: str) -> None:
    with Lock():
        for d in targets(name):
            if verb in ("stop", "restart"):
                stop(d)
            if verb in ("start", "restart"):
                start(d)


def free_slot(devs: list[dict[str, Any]]) -> int:
    used = {d["slot"] for d in devs}
    for s in range(1, MAX_SLOTS + 1):
        if s not in used:
            return s
    raise Fail(f"All {MAX_SLOTS} device slots are in use.")


def next_name(kind: str, devs: list[dict[str, Any]]) -> str:
    names = {d["name"] for d in devs}
    return next(n for n in (f"{kind}-{i}" for i in range(1, 1000)) if n not in names and not has_leftovers(n))


def has_leftovers(name: str) -> bool:
    """Data or snapshots of a device of that name which was removed. A new one would inherit them."""
    return avd_home(name).exists() or (SNAPSHOTS / name).exists()


def checked_int(v: str | None, lo: int, hi: int, label: str) -> int | None:
    if v is None:
        return None
    if not re.fullmatch(r"\d{1,6}", v) or not lo <= int(v) <= hi:
        raise Fail(f"{label} must be a whole number from {lo} to {hi}.")
    return int(v)


def new_device_name(kind: str, wanted: str | None, devs: list[dict[str, Any]]) -> str:
    return checked_new_name(wanted or next_name(kind, devs), devs)


def checked_new_name(name: str | None, devs: list[dict[str, Any]]) -> str:
    if not name or not NAME_RE.match(name):
        raise Fail("Names are lowercase letters, digits and dashes (up to 31).")
    if name in NOT_A_NAME:
        raise Fail(f"{name} can't be the name of a device: pick another one.")
    if any(d["name"] == name for d in devs):
        raise Fail(f"There is already a device named {name}.")
    if has_leftovers(name):
        raise Fail(f"Data of an earlier {name} is still here: remove it with Clean up first, or pick another name.")
    return name


def cmd_add(kind: str, a: argparse.Namespace) -> None:
    if kind == CHROMEBOOK:
        return add_chromebook(a)
    if a.memory:
        raise Fail("--memory is for Chromebooks.")
    if a.android_apps:
        raise Fail("--android-apps is for Chromebooks: other devices are Android already.")
    if kind not in PROFILES:
        raise Fail("--device must be phone, tablet, desktop or chromebook.")
    with Lock():
        devs = devices()
        name = new_device_name(kind, a.name, devs)
        d = {"name": name, "type": kind, "slot": free_slot(devs),
             "size": checked_int(a.data_size, 2, 512, "Storage") or DEFAULT_SIZE,
             "cores": checked_int(a.cores, 1, os.cpu_count() or 1, "CPU cores") or DEFAULT_CORES,
             "profile": a.net_profile or "home", "image": pick_image(kind, a.android)}
        ensure_image(d["image"])
        save_devices(devs + [d])
        avd_home(name).mkdir(parents=True, mode=0o700)
        prepare_avd(d)
        say(f"Added {kind} {name} with {android_name(d['image'])}.")
        start(d)


def cmd_change(a: argparse.Namespace) -> None:
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == a.name), None)
        if d is None:
            raise Fail(f"No device named {a.name}.")
        size = checked_int(a.data_size, 2, 512, "Storage")
        if is_chromebook(d):
            if size and size != d["size"]:
                raise Fail("A Chromebook's storage can only change with a reset.")
            have = d.get("memory", CHROMEBOOK_RAM)
            if a.android_apps == "on" and not has_android(d):
                if runs_debian(d):
                    raise Fail(f"{a.name} was made with an older Linux that can't run Android. Reset it with Android apps on, or add a new Chromebook.")
                if vm_info(d).get("android") != ANDROID_BUILD:   # it keeps Android when that is turned off
                    need_internet(d)
                    install_android()   # first: without a connection, nothing changes
                have = have if have >= ANDROID_MIN_RAM else ANDROID_RAM
            d["android_apps"] = a.android_apps == "on" if a.android_apps else has_android(d)
            d["memory"] = checked_int(a.memory, 3, 64, "Memory") or have
            room_for_android(d)
        elif a.memory or a.android_apps:
            raise Fail("--memory and --android-apps are for Chromebooks.")
        if size and size != d["size"] and (avd_dir(d["name"]) / "userdata-qemu.img").exists():
            raise Fail("Storage can only change with a factory reset once the device has booted.")
        d["size"] = size or d["size"]
        d["cores"] = checked_int(a.cores, 1, os.cpu_count() or 1, "CPU cores") or d.get("cores", DEFAULT_CORES)
        save_devices(devs)
        running = device_state(d) in ("active", "activating")
        if running:
            stop(d)
        if is_chromebook(d):
            write_vm_config(d, device_dns())
        else:
            prepare_avd(d)
        if running:
            start(d)
        say(f"Saved {d['name']}.")


def cmd_reset(name: str, size: str | None, android: str | None = None) -> None:
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        was = device_state(d) in ("active", "activating")
        new_size = checked_int(size, CHROMEBOOK_MIN_SIZE if is_chromebook(d) else 2, 512, "Storage") or d["size"]
        if is_chromebook(d):
            if android == "on" and not has_android(d):
                d["memory"] = max(d.get("memory", CHROMEBOOK_RAM), ANDROID_RAM)
            d["android_apps"], d["size"] = android == "on" if android else has_android(d), new_size
            room_for_android(d)
            install_chromebook_parts(has_android(d))   # first: without a connection, nothing is erased
        elif android:
            raise Fail("--android-apps is for Chromebooks: other devices are Android already.")
        stop(d)
        d["size"] = new_size
        forget_settings(d)
        save_devices(devs)
        if is_chromebook(d):
            create_vm(d)
            say(f"Reset {name}: its files, settings and extensions are gone.")
        else:
            shutil.rmtree(avd_dir(name), ignore_errors=True)
            prepare_avd(d)
            say(f"Factory reset {name}: apps, Google sign-in and settings are gone.")
        if was:
            start(d)


def cmd_remove(name: str, purge: bool) -> None:
    with Lock():
        d = find_device(name)
        stop(d)
        device_plist(name).unlink(missing_ok=True)
        save_devices([x for x in devices() if x["name"] != name])
        sync_autostart()
        if purge:
            shutil.rmtree(VMS / d["vm"] if is_chromebook(d) else avd_home(name), ignore_errors=True)
            shutil.rmtree(SNAPSHOTS / name, ignore_errors=True)
            say(f"Removed {name}, its data and its snapshots.")
        else:
            say(f"Removed {name}. Its data stays until Clean up.")


def cmd_profile(name: str, profile: str | None) -> None:
    """Live switch: the filter checks the profile for every connection Android opens."""
    if profile is None:
        raise Fail(f"Add --net-profile with one of: {', '.join(NET_PROFILES)}.")
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        if profile != "home" and not NETFILTER.exists():
            raise Fail(NO_FILTER)
        state = device_state(d)
        running = state in ("active", "activating")   # a new Chromebook installs for minutes, already online
        if profile != "home" and running and not filter_mark(name).exists():
            if state == "activating":
                raise Fail(f"{name} is only just starting. Try again in a moment.")
            raise Fail(f"{name} started before this feature was installed: restart it once, then try again.")
        d["profile"] = profile
        save_devices(devs)
        if running and filter_mark(name).exists():
            set_profile_file(d)
            # Drops what is already connected, as when changing networks: open connections aren't checked again.
            if is_chromebook(d):
                if state == "active" or vm_answers(d):
                    cut_connections(d)
                elif profile != "home":
                    raise Fail(f"{name} now uses {profile}, but what it had already connected to couldn't be cut off. Restart it to be sure.")
                say(f"Network profile of {name}: {profile}.")
                return
            if state == "active":
                adb_out(d, "cmd connectivity airplane-mode enable; sleep 1; cmd connectivity airplane-mode disable")
    say(f"Network profile of {name}: {profile}.")


# ---------------------------------------------------------------- snapshots and clones
@contextlib.contextmanager
def paused(d: dict[str, Any]) -> Iterator[None]:
    """Stops the device cleanly, so its disks are complete, and starts it again afterwards if it was running."""
    was = device_state(d) in ("active", "activating")
    if was:
        stop(d)
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        if was:
            if failed:
                try:
                    start(d)
                except (Fail, OSError, subprocess.SubprocessError) as e:
                    say(f"Couldn't start {d['name']} again: {e}")
            else:
                start(d)


def copy_disks(src: Path, dst: Path) -> None:
    """An APFS clone: instant, and it only takes space for what changes later. Lands at dst complete or not at all."""
    if not (src / "config.ini").exists():
        raise Fail("This device has no data yet: start it once first.")
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = Path(tempfile.mkdtemp(prefix=".copy-", dir=str(dst.parent)))
    try:
        run(["/bin/cp", "-Rc", str(src), str(tmp / "avd")], timeout=1800, check=True)
        for lock in (tmp / "avd").glob("*.lock"):
            shutil.rmtree(lock) if lock.is_dir() else lock.unlink()
        os.replace(tmp / "avd", dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def copy_vm(src: Path, dst: Path) -> None:
    """The same for a Chromebook: the files in VM_STATE."""
    if not (src / "disk").exists() or not (src / "aemu.json").exists():
        raise Fail("This Chromebook has no data yet: start it once first.")
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = Path(tempfile.mkdtemp(prefix=".copy-", dir=str(dst.parent)))
    try:
        for name in VM_STATE:
            if (src / name).exists():
                run(["/bin/cp", "-c", str(src / name), str(tmp / name)], timeout=1800, check=True)
        os.replace(tmp, dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def snapshots(name: str) -> list[dict[str, Any]]:
    """Newest first."""
    out = []
    for p in (SNAPSHOTS / name).glob("*/meta.json"):
        meta = read_json(p, {})
        if NAME_RE.match(p.parent.name) and isinstance(meta, dict):
            if meta.get("type") == CHROMEBOOK:
                out.append({"name": p.parent.name, "created": str(meta.get("created", "")), "android": f"ChromeOS {meta.get('chromeos') or ''}".strip()})
                continue
            image = str(meta.get("image") or FIRST_IMAGE.get(str(meta.get("type")), ""))
            if IMAGE_RE.match(image):
                out.append({"name": p.parent.name, "created": str(meta.get("created", "")), "image": image, "android": android_name(image)})
    return sorted(out, key=lambda x: x["created"], reverse=True)


def snapshot_dir(name: str, snap: str) -> Path:
    if not NAME_RE.match(snap or ""):
        raise Fail("Snapshot names are lowercase letters, digits and dashes (up to 31).")
    return SNAPSHOTS / name / snap


def take_snapshot(d: dict[str, Any], snap: str) -> None:
    """Of a stopped device."""
    dest = snapshot_dir(d["name"], snap)
    if dest.exists():
        raise Fail(f"{d['name']} already has a snapshot named {snap}.")
    meta = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "type": d["type"], "size": d["size"]}
    try:
        if is_chromebook(d):
            copy_vm(VMS / d["vm"], dest / "vm")
            meta |= {"chromeos": vm_info(d).get("version", ""), "extensions": d.get("extensions", {}), "android_apps": has_android(d)}
        else:
            copy_disks(avd_dir(d["name"]), dest / "avd")
            meta |= {"image": image_of(d), "animations_off": bool(d.get("animations_off"))}
        write_json(dest / "meta.json", meta)
    except BaseException:   # half of one would take up space, and its name, without being in the list
        shutil.rmtree(dest, ignore_errors=True)
        raise


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _rollback_restore(journal: dict[str, Any]) -> None:
    """Puts every live path back as it was before a snapshot restore started."""
    for part in journal["parts"]:
        here, kept = Path(part["here"]), Path(part["kept"])
        if part["had_here"]:
            if kept.exists():
                if here.exists():
                    _remove_path(here)
                os.replace(kept, here)
        elif here.exists():
            _remove_path(here)
    shutil.rmtree(Path(journal["new"]), ignore_errors=True)
    shutil.rmtree(Path(journal["old"]), ignore_errors=True)
    RESTORE_JOURNAL.unlink(missing_ok=True)
    Path(journal["staged"]).unlink(missing_ok=True)   # last: while the journal exists, staged tells recovery to roll back


def recover_restore() -> None:
    """Finishes or rolls back a snapshot restore interrupted by a crash before anything else touches live files."""
    if not RESTORE_JOURNAL.exists():
        return
    j = read_json(RESTORE_JOURNAL, None)
    if not isinstance(j, dict) or not all(k in j for k in ("new", "old", "staged", "parts")):
        return
    if Path(j["staged"]).exists():
        _rollback_restore(j)   # devices.json was never replaced, so roll back every swapped file
    else:
        shutil.rmtree(Path(j["new"]), ignore_errors=True)
        shutil.rmtree(Path(j["old"]), ignore_errors=True)
        RESTORE_JOURNAL.unlink(missing_ok=True)


def put_back(d: dict[str, Any], snap: str, devs: list[dict[str, Any]]) -> None:
    """Of a stopped device: its disks, storage size and Android version. All of it, or it keeps what it had: never
    the disks of one time with the settings of another. Under Lock, which first finishes a restore that was interrupted."""
    src, name = snapshot_dir(d["name"], snap), d["name"]
    meta, before = read_json(src / "meta.json", {}), dict(d)
    home = VMS / d["vm"] if is_chromebook(d) else avd_home(name)
    new, old = home / "restore.new", home / "restore.old"
    for left in (new, old):
        shutil.rmtree(left, ignore_errors=True)
    staged: Path | None = None
    journal: dict[str, Any] | None = None
    try:
        if is_chromebook(d):
            copy_vm(src / "vm", new)
            old.mkdir()
            parts = [(home / part, new / part, old / part) for part in VM_STATE]
            d["size"], d["extensions"] = meta.get("size", d["size"]), meta.get("extensions", {})
            d["android_apps"] = bool(meta.get("android_apps"))
            if has_android(d):
                d["memory"] = max(d.get("memory", CHROMEBOOK_RAM), ANDROID_MIN_RAM)
        else:
            copy_disks(src / "avd", new)
            parts = [(avd_dir(name), new, old)]
            d["animations_off"] = bool(meta.get("animations_off"))
            d["size"], d["image"] = meta.get("size", d["size"]), meta.get("image", FIRST_IMAGE[d["type"]])
        staged = stage_json(DEVICES_FILE, sorted(devs, key=lambda x: x["slot"]))
        journal = {"new": str(new), "old": str(old), "staged": str(staged),
                   "parts": [{"here": str(h), "kept": str(k), "had_here": h.exists()} for h, _, k in parts]}
        write_json(RESTORE_JOURNAL, journal)
        for here, there, kept in parts:
            for a, b in ((here, kept), (there, here)):
                if a.exists():
                    os.replace(a, b)
        os.replace(staged, DEVICES_FILE)
    except BaseException:
        d.clear()
        d.update(before)
        if journal is not None:
            try:
                _rollback_restore(journal)
            except OSError as e:
                shutil.rmtree(new, ignore_errors=True)   # free space; keep old, staged and journal so recovery finishes later
                say(f"Couldn't finish rolling back {name} ({e}); it will recover on the next run.")
        else:
            if staged is not None:
                staged.unlink(missing_ok=True)
            shutil.rmtree(old, ignore_errors=True)
            shutil.rmtree(new, ignore_errors=True)
        raise
    recover_restore()   # all is in place: only clears up


def cmd_snapshot(name: str, snap: str | None) -> None:
    with Lock():
        d = find_device(name)
        snap = snap or time.strftime("%Y-%m-%d-%H%M%S")
        if snapshot_dir(name, snap).exists():
            raise Fail(f"{name} already has a snapshot named {snap}.")
        with paused(d):
            take_snapshot(d, snap)
        say(f"Saved snapshot {snap} of {name}.")


def cmd_restore(name: str, snap: str) -> None:
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        meta = read_json(snapshot_dir(name, snap) / "meta.json", None)
        if not isinstance(meta, dict):
            raise Fail(f"{name} has no snapshot named {snap}.")
        if meta.get("type") != d["type"]:
            raise Fail(f"That snapshot is of a {meta.get('type')}, and {name} is a {d['type']}.")
        if not is_chromebook(d):
            ensure_image(str(meta.get("image") or FIRST_IMAGE[d["type"]]))
        with paused(d):
            put_back(d, snap, devs)
        say(f"{name} is back to snapshot {snap}.")


def booted(d: dict[str, Any], timeout: int = 300) -> bool:
    """Waits until Android, in the version the device should have, is up."""
    want, end = str(api_of(image_of(d))[0]), time.monotonic() + timeout
    while time.monotonic() < end and device_state(d) in ("active", "activating"):
        if adb_out(d, "getprop sys.boot_completed; getprop ro.build.version.sdk").split() == ["1", want]:
            return True
        time.sleep(2)
    return False


def cmd_upgrade(name: str, version: str | None) -> None:
    """Moves a device to a newer Android and keeps its data, as a phone's own update does. Android can't go back, so a
    snapshot is taken first, and put back by itself if the new version doesn't start."""
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        old, new = image_of(d), pick_image(d["type"], version)
        if api_of(new) <= api_of(old):
            raise Fail(f"{name} has {android_name(old)} already. Android can't go back to an older version: restore a snapshot for that.")
        ensure_image(new)
        was = device_state(d) in ("active", "activating")
        if was:
            stop(d)
        snap = None
        if (avd_dir(name) / "userdata-qemu.img").exists():
            snap = f"before-api-{new.split('/')[0].replace('.', '-')}-{time.strftime('%H%M%S')}"
            take_snapshot(d, snap)
            say(f"Saved snapshot {snap}.")
        d["image"] = new
        save_devices(devs)
        prepare_avd(d)
        say(f"Starting {name} with {android_name(new)}...")
        start(d)
        ok = booted(d)
        if not ok or not was:
            stop(d)
        if not ok:
            if snap:
                put_back(d, snap, devs)
            d["image"] = old
            save_devices(devs)
            prepare_avd(d)
            if was:
                start(d)
            raise Fail(f"{android_name(new)} didn't start on {name}, so it is back on {android_name(old)} with its data.")
        say(f"{name} now has {android_name(new)}." + (f" To go back, restore {snap}." if snap else ""))


def cmd_versions(kind: str | None, as_json: bool) -> None:
    if kind == CHROMEBOOK:
        raise Fail("A Chromebook has no Android version.")
    out = {k: [{"version": i.split("/")[0], "name": android_name(i), "installed": has_image(i)} for i in offered_images(k)]
           for k in ([kind] if kind else ("phone", "desktop"))}
    if as_json:
        print(json.dumps(out))
        return
    for k, images in out.items():
        for x in images:
            say(f"{'phone, tablet' if k == 'phone' else k}: {x['version']:<6} {x['name']}{'  (installed)' if x['installed'] else ''}")


def cmd_delete_snapshot(name: str, snap: str) -> None:
    with Lock(recover=False):   # as with Clean up
        find_device(name)
        path = snapshot_dir(name, snap)
        if not path.exists():
            raise Fail(f"{name} has no snapshot named {snap}.")
        safe_rmtree(path)
        say(f"Deleted snapshot {snap} of {name}.")


def cmd_clone(name: str, new: str | None) -> None:
    with Lock():
        devs, src = devices(), find_device(name)
        new = new_device_name(src["type"], new, devs)
        d = {**src, "name": new, "slot": free_slot(devs), "autostart": False}
        if is_chromebook(src):
            d["vm"] = new_vm(new)
            if not (VMS / src["vm"] / "aemu.json").exists():
                raise Fail("This Chromebook has no data yet: start it once first.")
            with paused(src):
                p = limactl(["clone", src["vm"], d["vm"]], timeout=600)   # gives the copy an identity of its own
            if p.returncode != 0:
                shutil.rmtree(VMS / d["vm"], ignore_errors=True)
                raise Fail(f"Couldn't clone {name}: {p.stderr.strip()[-400:]}")
            write_json(vm_info_file(d), vm_info(src))
            save_devices(devs + [d])
            say(f"Cloned {name} to {new}.")
            start(d)
            return
        with paused(src):
            copy_disks(avd_dir(name), avd_dir(new))
        prepare_avd(d)   # the disks refer to each other by file name only, so just the AVD's own name changes
        save_devices(devs + [d])
        say(f"Cloned {name} to {new}.")
        start(d)


def cmd_rename(name: str, new: str | None) -> None:
    """Everything that carries the name moves with it, or nothing does. A Chromebook's VM has a name of its own."""
    with Lock():
        devs = devices()
        d = next((x for x in devs if x["name"] == name), None)
        if d is None:
            raise Fail(f"No device named {name}.")
        if new == name:
            raise Fail(f"It is already named {name}.")
        new = checked_new_name(new, devs)
        if is_chromebook(d) and len(os.fsencode(screen_socket(new))) > SOCKET_PATH_MAX:
            raise Fail("macOS can't make a connection with a path this long: pick a shorter name.")
        was = device_state(d) in ("active", "activating")
        stop(d)
        moved: list[tuple[Path, Path]] = []
        try:
            for old_path, new_path in ((avd_home(name), avd_home(new)), (avd_home(new) / f"{name}.avd", avd_dir(new)), (SNAPSHOTS / name, SNAPSHOTS / new),
                                       (LOGS / f"{name}.log", LOGS / f"{new}.log")):
                if old_path.exists():
                    os.rename(old_path, new_path)
                    moved.append((old_path, new_path))
            d["name"] = new
            save_devices(devs)
        except OSError as e:
            for old_path, new_path in reversed(moved):
                os.rename(new_path, old_path)
            d["name"] = name
            if was:
                start(d)
            raise Fail(f"Couldn't rename {name}, so it keeps its name: {e.strerror or e}") from None
        device_plist(name).unlink(missing_ok=True)
        (avd_home(new) / f"{name}.ini").unlink(missing_ok=True)
        if not is_chromebook(d) and avd_dir(new).exists():
            prepare_avd(d)
        say(f"{name} is now named {new}.")
        if was:
            start(d)


# ---------------------------------------------------------------- in-device settings (adb, immediate)
def running_device(name: str) -> dict[str, Any]:
    d = find_device(name)
    if device_state(d) != "active":
        raise Fail(f"{name} isn't running.")
    return d


def adb_shell(d: dict[str, Any], command: str) -> None:
    p = adb(["-s", serial_of(d), "shell", command])
    if p.returncode != 0:
        raise Fail(f"adb: {(p.stderr or p.stdout).strip()[:300] or 'failed'}")


# "Hide" has to switch the keyboard app off: Android's own setting leaves a toolbar strip inside apps. Typing from the
# page still works, because it arrives as a hardware keyboard. The names are kept on the device, so "Show" can undo it.
# Android then falls back to Google's voice typing, and turns that on again at every start, so its app goes off as well.
# It also does speech, which can't be heard here (-no-audio). Other input apps, such as password managers, stay installed.
VOICE = "com.google.android.tts"
KEYBOARD_HIDE = f"""U=$(am get-current-user); settings --user $U put secure show_ime_with_hard_keyboard 0
MAIN=$(settings --user $U get secure aemu_keyboard_main)
case "$MAIN" in */*) ;; *) MAIN=$(settings --user $U get secure default_input_method); IDS=$(ime list -s --user $U)
case "$MAIN" in */*) ;; *) exit 0;; esac
settings --user $U put secure aemu_keyboard_main "$MAIN"; settings --user $U put secure aemu_keyboard_ids "$(echo $IDS)"
for i in $IDS; do ime disable --user $U $i; done; pm disable-user --user $U ${{MAIN%%/*}};; esac
case "$(ime list -a -s --user $U)" in *{VOICE}/*) pm disable-user --user $U {VOICE};; esac"""
KEYBOARD_SHOW = f"""U=$(am get-current-user); MAIN=$(settings --user $U get secure aemu_keyboard_main)
case "$MAIN" in */*) pm enable --user $U {VOICE}; pm enable --user $U ${{MAIN%%/*}}; sleep 1
for i in $(settings --user $U get secure aemu_keyboard_ids); do ime enable --user $U $i; done; ime set --user $U $MAIN
settings --user $U delete secure aemu_keyboard_main; settings --user $U delete secure aemu_keyboard_ids;; esac
settings --user $U put secure show_ime_with_hard_keyboard 1"""


def remember(name: str, key: str, value: bool) -> None:
    """Notes a setting in the device list, for the page to show without asking the device."""
    with Lock():
        devs = devices()
        next(d for d in devs if d["name"] == name)[key] = value
        save_devices(devs)


def forget_settings(d: dict[str, Any]) -> None:
    """After its data was replaced: what the page shows starts from Android's defaults again."""
    d.pop("animations_off", None)
    d.pop("extensions", None)


def cmd_keyboard(name: str, show: bool) -> None:
    d = running_device(name)
    if show:
        keyboard_mark(name).touch()   # first, so a device that is still starting doesn't hide it again
    adb_shell(d, KEYBOARD_SHOW if show else KEYBOARD_HIDE)
    if not show:
        keyboard_mark(name).unlink(missing_ok=True)
    say(f"On-screen keyboard {'on' if show else 'off'} for {name}.")


def cmd_animations(name: str, on: bool) -> None:
    d, v = running_device(name), "1" if on else "0"
    adb_shell(d, " && ".join(f"settings put global {k} {v}" for k in
                             ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")))
    remember(name, "animations_off", not on)
    say(f"Animations {'on' if on else 'off'} for {name}.")


def cmd_display(name: str, density: str | None, size: str | None) -> None:
    d = running_device(name)
    if size is not None:
        m = SIZE_RE.match(size)
        if size != "reset" and not (m and all(480 <= int(x) <= 3840 for x in m.groups())):
            raise Fail("Size is reset or WIDTHxHEIGHT, each 480 to 3840.")
        adb_shell(d, f"wm size {size}")
    if density is not None:
        if density != "reset" and checked_int(density, 120, 640, "Density") is None:
            raise Fail("Density is reset or 120 to 640.")
        adb_shell(d, f"wm density {density}")
    say(f"Display updated for {name}.")


def cmd_rotate(name: str) -> None:
    """Turns the virtual device a quarter, as in someone's hands, or back upright. Setting Android's rotation instead
    doesn't last: its motion sensor turns the picture straight back."""
    d = running_device(name)
    if d["type"] == "desktop":
        raise Fail("A desktop doesn't rotate.")
    upright = "ROTATION_0" in adb_out(d, "settings put system accelerometer_rotation 1; dumpsys window displays | grep -m1 -oE 'mCurrentRotation=[A-Z_0-9]+'")
    for _ in range(1 if upright else 3):   # onwards to upright: phones don't show the upside-down position in between
        p = adb(["-s", serial_of(d), "emu", "rotate"])
        if p.returncode != 0 or "KO" in p.stdout:
            raise Fail(f"The emulator didn't turn {name}: {(p.stdout or p.stderr).strip()[:200]}")
    say(f"Turned {name}.")


UI_DUMP = "/data/local/tmp/aemu-ui.xml"


def adb_out(d: dict[str, Any], command: str, timeout: int = 20) -> str:
    return adb(["-s", serial_of(d), "shell", command], timeout=timeout).stdout


def screen_texts(d: dict[str, Any]) -> list[tuple[str, int, int]]:
    """(text, x, y) of everything readable on the screen, from Android's own accessibility dump."""
    raw = adb_out(d, f"rm -f {UI_DUMP}; uiautomator dump {UI_DUMP} >/dev/null 2>&1; cat {UI_DUMP}; rm -f {UI_DUMP}")
    if len(raw) > 5_000_000:
        return []
    try:
        root = ET.fromstring(raw)  # nosec B314 - size-capped; expat 3.13 refuses entity bombs and fetches nothing
    except ET.ParseError:
        return []
    out = []
    for n in root.iter("node"):
        text = (n.get("text") or n.get("content-desc") or "").strip()
        m = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if text and m:
            x1, y1, x2, y2 = map(int, m.groups())
            out.append((text, (x1 + x2) // 2, (y1 + y2) // 2))
    return out


def install_from_store(d: dict[str, Any], ext: str) -> str:
    """Opens the extension's Chrome Web Store page and presses the same two buttons a person would."""
    # Wakes it and clears a swipe lock screen; a PIN or password is still asked for.
    adb_shell(d, "input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; am start --user current -a android.intent.action.VIEW "
                 f"-d https://chromewebstore.google.com/detail/{ext} com.android.chrome")
    pressed: set[str] = set()
    end = time.monotonic() + 60
    while time.monotonic() < end:
        time.sleep(1.5)
        seen = screen_texts(d)
        texts = [t for t, _, _ in seen]
        if "Remove from Chrome" in texts or any(t.endswith("has been added to Chrome") for t in texts):
            return "Installed" if pressed else "Already installed"
        if "Stay signed out" in texts:
            raise Fail("Chrome's welcome screen is showing: finish it on the desktop once, then try again.")
        for button in ("Add extension", "Add to Chrome"):   # the confirmation first: it covers the page
            spot = next(((x, y) for t, x, y in seen if t == button), None)
            if spot is None or button in pressed:
                continue
            if button == "Add extension":
                k = texts.index(button)
                asked = next((n for n, t in enumerate(texts[:k]) if t.startswith("Add ") and t.endswith("?")), k)
                say("Accepting: " + " / ".join(t for t in texts[asked:k] if t != "Cancel"))
            adb_shell(d, f"input tap {spot[0]} {spot[1]}")
            pressed.add(button)
            break
    raise Fail("Chrome didn't finish installing it in a minute. Check the desktop's screen: the page is open there.")


def desktop_user(name: str) -> tuple[dict[str, Any], str]:
    """The running desktop device, and the Android user its Chrome belongs to."""
    d = running_device(name)
    if d["type"] != "desktop":
        raise Fail("Chrome extensions only work on a desktop device.")
    user = adb_out(d, "am get-current-user").strip()
    if not user.isdigit() or user == "0":
        raise Fail(f"{name} is at its sign-in screen: click User there first, then try again.")
    return d, user


# Android goes on listing the image's own Chrome, under "Hidden system packages", after the Play Store has replaced it.
CHROME_CHECK = """f=$( { pm path com.android.chrome | sed s/package://
dumpsys package com.android.chrome | sed '/^Hidden system packages:/,$d' | grep -oE '/[^][ ,{}#]*[Tt]richrome[^][ ,{}#]*[.]apk'; } | sort -u)
for x in $f; do [ -r "$x" ] || exit 0; done
[ -n "$f" ] && grep -qF ExtensionInstallForcelist $f && { grep -qF external_update_url $f && echo runs || echo lacks; }"""


def need_extension_chrome(d: dict[str, Any]) -> None:
    """The Play Store can replace the image's Chrome with a build for phones, which takes the policy but has no code to run
    extensions. The first string is in both, so a file that can't be searched doesn't count as a no."""
    said = adb_out(d, CHROME_CHECK, 60)   # searches about 200 MB
    if said.strip() == "lacks":
        raise Fail(f"The Play Store has replaced Chrome on {d['name']} with a version that can't run extensions. On its screen, open Settings > Apps > "
                   "Chrome, then the menu at the top right > Uninstall updates (this clears Chrome's data), and try again. "
                   "Once you're signed in to the Play Store there, turn off \"Enable auto update\" for Chrome.")


def locked_extensions(d: dict[str, Any], user: str) -> dict[str, str]:
    """ID -> update URL. Noted on the device, so snapshots, clones and resets carry or drop it with the policy itself."""
    noted = adb_out(d, f"settings --user {user} get secure aemu_locked_extensions").split()
    pairs = [x.partition(";")[::2] for x in noted]
    return {ext: url for ext, url in pairs if EXTENSION_RE.match(ext) and UPDATE_URL_RE.match(url)}


def manage_user(d: dict[str, Any], user: str) -> None:
    """Makes Google's Test DPC the manager of the desktop's user, once. Managing the whole device isn't possible there."""
    owner = re.search(rf"User\s+{user}: admin=([^/,\s]+)", adb_out(d, "dpm list-owners"))
    if owner and owner[1] == DPC_PKG:
        return
    if owner:
        raise Fail(f"{d['name']} is managed by another app already ({owner[1]}), so extensions can't be locked here.")
    say(f"Installing Google's Test DPC {DPC_VER} on {d['name']}: it hands Chrome the policy...")
    with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
        apk = Path(tmp) / "testdpc.apk"
        fetch(DPC_URL, apk, timeout=300)
        verify(apk, "sha256", DPC_SHA256)
        p = adb(["-s", serial_of(d), "install", "--user", user, str(apk)], timeout=180)
    if "Success" not in p.stdout:
        raise Fail(f"Test DPC didn't install: {(p.stdout + p.stderr).strip()[-300:]}")
    said = adb_out(d, f"dpm set-profile-owner --user {user} {DPC_PKG}/.DeviceAdminReceiver 2>&1", timeout=30)
    if "Success" not in said:
        adb(["-s", serial_of(d), "uninstall", "--user", user, DPC_PKG], timeout=60)
        if "account" in said.lower():
            raise Fail(f"Android allows this only before an account is signed in, and {d['name']} has one. Add a new desktop device, "
                       "lock the extension there first, then sign in.")
        raise Fail(f"Android refused: {said.strip()[:300]}")


def apply_locked(d: dict[str, Any], user: str, wanted: dict[str, str]) -> None:
    value = " ".join(f"{ext};{url}" for ext, url in wanted.items())
    # Test DPC cuts the value at its second "=", and update URLs often have some; Chrome reads the JSON escape as the same character.
    listed = json.dumps([f"{ext};{url}" for ext, url in wanted.items()]).replace("=", "\\u003d")
    policy = f"'ExtensionInstallForcelist={listed}'" if wanted else ""
    said = adb_out(d, f"dumpsys activity service {DPC_PKG}/.DeviceAdminService set-app-restrictions com.android.chrome {policy}", timeout=30)
    if f"Set {1 if wanted else 0} app restrictions" not in said:
        raise Fail(f"Test DPC didn't take the policy: {said.strip()[-300:]}")
    adb_shell(d, f"settings --user {user} " + (f"put secure aemu_locked_extensions '{value}'" if wanted else "delete secure aemu_locked_extensions"))


def chrome_has(d: dict[str, Any], user: str, ext: str) -> bool:
    return ext in adb_out(d, f"su 0 ls /data/user/{user}/com.android.chrome/app_chrome/Default/Extensions").split()


def saved_extensions() -> list[dict[str, str]]:
    """The user's own list, for any device: it outlives resets and removed devices."""
    data = read_json(SAVED_EXTENSIONS_FILE, [])
    return [{"id": x["id"], "url": x["url"], "name": x["name"]} for x in (data if isinstance(data, list) else [])
            if isinstance(x, dict) and all(isinstance(x.get(k), str) for k in ("id", "url", "name"))
            and EXTENSION_RE.match(x["id"]) and UPDATE_URL_RE.match(x["url"]) and LABEL_RE.match(x["name"])]


def save_extension(ext: str, url: str | None, label: str) -> None:
    """Adds it, or changes its name and address."""
    label, url = label.strip(), url or STORE_UPDATES
    if not EXTENSION_RE.match(ext) or not UPDATE_URL_RE.match(url):
        raise Fail("Saving needs a Chrome extension ID (32 letters, a to p) and an https update URL.")
    if not LABEL_RE.match(label):
        raise Fail("Give it a name of up to 40 characters.")
    with Lock():
        kept = [x for x in saved_extensions() if x["id"] != ext] + [{"id": ext, "url": url, "name": label}]
        write_json(SAVED_EXTENSIONS_FILE, sorted(kept, key=lambda x: x["name"].casefold()))
    say(f"Saved {label} for your other devices.")


def cmd_saved_extensions(as_json: bool) -> None:
    saved = saved_extensions()
    print(json.dumps(saved) if as_json else "\n".join(f"{x['name']}  {x['id']}  {x['url']}" for x in saved) or "No saved extensions.")


def cmd_forget_extension(ext: str) -> None:
    with Lock():
        saved = saved_extensions()
        if ext not in {x["id"] for x in saved}:
            raise Fail(f"{ext} isn't saved.")
        write_json(SAVED_EXTENSIONS_FILE, [x for x in saved if x["id"] != ext])
    say("Forgotten. Devices that have it keep it.")


def cmd_lock_extension(name: str, ext: str, url: str | None) -> None:
    """Chrome's own ExtensionInstallForcelist policy: installs it by itself, and nobody can remove it in Chrome."""
    url = url or STORE_UPDATES
    if not EXTENSION_RE.match(ext):
        raise Fail("That isn't a Chrome extension ID (32 letters, a to p).")
    if not UPDATE_URL_RE.match(url):
        raise Fail("The update URL has to start with https:// and can't have spaces, quotes or semicolons.")
    with Lock():
        d, user = desktop_user(name)
        need_extension_chrome(d)
        manage_user(d, user)
        apply_locked(d, user, {**locked_extensions(d, user), ext: url})
        say("Chrome has the policy. Waiting for it to install the extension...")
        adb_out(d, "pidof com.android.chrome >/dev/null || am start --user current -a android.intent.action.VIEW -d https://example.com com.android.chrome")
        end = time.monotonic() + 60
        while not chrome_has(d, user, ext):
            if time.monotonic() > end:
                raise Fail("It is locked, but Chrome hasn't installed it after a minute. Check the ID and the update URL, and that whoever provides it "
                           "offers it for Chrome on Android; unlock it under Chrome extensions.")
            time.sleep(1.5)
    say(f"Installed and locked on {name}: {ext}.")


def cmd_unlock_extension(name: str, ext: str) -> None:
    with Lock():
        d, user = desktop_user(name)
        wanted = locked_extensions(d, user)
        if wanted.pop(ext, None) is None:
            raise Fail(f"{ext} isn't locked on {name}.")
        apply_locked(d, user, wanted)
    say(f"Unlocked {ext} on {name}. Chrome removes it.")


def cmd_extensions(name: str, as_json: bool) -> None:
    if is_chromebook(d := find_device(name)):
        up = device_state(d) == "active"
        listed = [{"id": e, "url": u, "store": u == STORE_UPDATES, "installed": up and chromeos_has(d, e)} for e, u in chromebook_extensions(d).items()]
        print(json.dumps(listed) if as_json else "\n".join(f"{x['id']}  {x['url']}" for x in listed) or "No extensions.")
        return
    d, user = desktop_user(name)
    found = [{"id": ext, "url": url, "store": url == STORE_UPDATES, "installed": chrome_has(d, user, ext)} for ext, url in locked_extensions(d, user).items()]
    print(json.dumps(found) if as_json else "\n".join(f"{x['id']}  {x['url']}" for x in found) or "No locked extensions.")


def cmd_extension(name: str, ext: str, url: str | None = None) -> None:
    if is_chromebook(find_device(name)):
        return add_chromebook_extension(name, ext, url)
    if url and url != STORE_UPDATES:
        raise Fail("On Android, an extension from another update URL can only be installed locked: --lock-extension.")
    if not EXTENSION_RE.match(ext):
        raise Fail("That isn't a Chrome Web Store extension ID (32 letters, a to p).")
    d, _ = desktop_user(name)
    need_extension_chrome(d)
    say(f"Installing extension {ext} on {name}...")
    say(f"{install_from_store(d, ext)} on {name}.")


# ---------------------------------------------------------------- status (--list --json)
def mem_mb(name: str) -> int | None:
    pid = read_json(RUN / f"{name}.json", {}).get("pid")
    if not isinstance(pid, int):
        return None
    p = run(["/bin/ps", "-o", "rss=", "-p", str(pid)], timeout=5)
    return int(p.stdout.strip()) // 1024 if p.stdout.strip().isdigit() else None


def dir_mb(path: Path) -> int | None:
    """A folder's (or one file's) real use of the disk."""
    if not path.exists():
        return None
    total = 0
    for f in path.rglob("*") if path.is_dir() else (path,):
        try:
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_blocks * 512
        except OSError:
            continue
    return total // 1048576


def ram_mb() -> tuple[int | None, int | None]:
    total = run(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=5).stdout.strip() if Path("/usr/sbin/sysctl").exists() else ""
    vm = run(["/usr/bin/vm_stat"], timeout=5).stdout if Path("/usr/bin/vm_stat").exists() else ""
    page = re.search(r"page size of (\d+) bytes", vm)
    free = sum(int(m) for m in re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", vm))
    avail = free * int(page.group(1)) // 1048576 if page else None
    return (int(total) // 1048576 if total.isdigit() else None), avail


def host_json(s: dict[str, Any]) -> dict[str, Any]:
    du = shutil.disk_usage(str(BASE if BASE.exists() else HOME))
    total, avail = ram_mb()
    return {"cores": os.cpu_count() or 1, "ram_total_mb": total, "ram_avail_mb": avail,
            "disk_total_mb": du.total // 1048576, "disk_free_mb": du.free // 1048576,
            "max_fit_gb": max(0, (du.free // 1048576 - 500) * 10 // 12 // 1024)}


def device_json(d: dict[str, Any]) -> dict[str, Any]:
    run_info = read_json(RUN / f"{d['name']}.json", {})
    if is_chromebook(d):
        # No memory figure: macOS runs the VM in a process of its own that doesn't say whose it is.
        return {"name": d["name"], "type": d["type"], "size_gb": d["size"], "slot": d["slot"], "state": device_state(d), "booted": True,
                "data_mb": dir_mb(VMS / d["vm"]), "mem_mb": None, "since": run_info.get("since", ""), "profile": profile_of(d), "snapshots": snapshots(d["name"]),
                "cores": d.get("cores", DEFAULT_CORES), "memory_gb": d.get("memory", CHROMEBOOK_RAM), **chromebook_updates(d), "autostart": bool(d.get("autostart")),
                "android_apps": has_android(d), "debian": runs_debian(d)}
    return {"name": d["name"], "type": d["type"], "size_gb": d["size"], "slot": d["slot"],
            "state": device_state(d), "booted": (avd_dir(d["name"]) / "userdata-qemu.img").exists(),
            "data_mb": dir_mb(avd_home(d["name"])), "mem_mb": mem_mb(d["name"]), "since": run_info.get("since", ""),
            "profile": profile_of(d), "snapshots": snapshots(d["name"]),
            "cores": d.get("cores", DEFAULT_CORES), "android": android_name(image_of(d)), "version": image_of(d).split("/")[0],
            "keyboard_hidden": not keyboard_mark(d["name"]).exists(), "animations_off": bool(d.get("animations_off")), "autostart": bool(d.get("autostart")), "serial": serial_of(d)}


def leftovers_json() -> list[dict[str, Any]]:
    names, chromebooks = {d["name"] for d in devices()}, [d for d in devices() if is_chromebook(d)]
    out = [{"kind": "data", "path": str(p), "size": f"{(dir_mb(p) or 0) / 1024:.1f} GB"}
           for root in (DEVICES, SNAPSHOTS) if root.exists() for p in sorted(root.glob("*")) if p.is_dir() and p.name not in names]
    used = images_in_use()
    for image in installed_images():
        path = (SDK / image_rel(image)).parent
        if image not in used:
            out.append({"kind": "image", "path": str(path), "size": f"{(dir_mb(path) or 0) / 1024:.1f} GB"})
    vms, parts = {d["vm"] for d in chromebooks}, {LIMA, LINUX, CHROMEOS_ZIP} if chromebooks else set()
    if any(has_android(d) for d in chromebooks):
        parts |= android_files()
    for kind, paths in (("data", [p for p in sorted(VMS.glob("cb*")) if p.name not in vms]),
                        ("image", [p for p in sorted(CHROMEOS.glob("*")) if p not in parts])):
        out += [{"kind": kind, "path": str(p), "size": f"{(dir_mb(p) or 0) / 1024:.1f} GB"} for p in paths]
    return out


def status_json() -> dict[str, Any]:
    s = settings()
    return {"version": VERSION, "settings": {"tz": s["tz"], "windows": s["windows"], "dns": s["dns"], "notify": s["notify"]},
            "host": host_json(s), "busy": is_busy(),
            "instances": [device_json(d) for d in devices()], "leftovers": leftovers_json(),
            "webui": {"addresses": mac_addresses(), "installed": any((x / f"{LABEL}.manager.plist").exists() for x in (AGENTS, DEVICE_AGENTS)), "login": s["login"] == "on", "shortcut": bool(shortcut()),
                      "port": s["webui_port"], "ip": s["webui_ip"]}}


def cmd_list(as_json: bool) -> None:
    if as_json:
        print(json.dumps(status_json(), separators=(",", ":")))
        return
    s = settings()
    say(f"Settings: TZ {s['tz']} | version {VERSION}")
    for d in devices():
        say(f"  {d['name']:<16} {d['type']:<7} {device_state(d):<10} {d['vm'] if is_chromebook(d) else serial_of(d)}  {d['size']} GB  {d.get('cores')} cores")
    if not devices():
        say("  No devices yet.")


def tail(path: Path, lines: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2_000_000))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])


def cmd_logs(name: str, lines: str) -> None:
    find_device(name)
    print(tail(LOGS / f"{name}.log", checked_int(lines, 1, 5000, "Lines") or 200) or f"No log for {name} yet.")


def cmd_diagnostics() -> None:
    """For support: versions, agent states, disk and recent logs. Holds no passwords or keys."""
    s = settings()
    sw = run(["/usr/bin/sw_vers"], timeout=5).stdout.strip() if Path("/usr/bin/sw_vers").exists() else "?"
    say(f"android-emu {VERSION} (macOS backend)\n{sw}\narch {os.uname().machine}, python {sys.version.split()[0]}")
    say(f"tz {s['tz']}, manager {s['webui_ip']}:{s['webui_port']}")
    for f in ("emulator", "platform-tools", *map(image_rel, installed_images())):
        rev = SDK / f / ".aemu-revision"
        say(f"sdk {f}: {rev.read_text(encoding='utf-8').strip() if rev.exists() else 'missing'}")
    for label in (f"{LABEL}.manager", f"{LABEL}.adb"):
        say(f"{label}: {agent_state(label)}")
    for d in devices():
        say(f"{d['name']}: {device_state(d)} slot {d['slot']} {d['vm'] if is_chromebook(d) else serial_of(d)}")
    for log in ("manager", "adb") + tuple(d["name"] for d in devices()):
        say(f"---- {log}.log (last 40 lines) ----\n{tail(LOGS / f'{log}.log', 40)}")


# ---------------------------------------------------------------- settings, cleanup, uninstall
def cmd_settings(tz: str | None, windows: str | None, dns: str | None, restart: bool, notify: str | None = None) -> None:
    if tz and (not TZ_RE.match(tz) or not Path("/usr/share/zoneinfo", tz).is_file()):
        raise Fail(f"Unknown time zone: {tz}")
    with Lock():
        s = settings()
        s["tz"], s["windows"], s["dns"], s["notify"] = tz or s["tz"], windows or s["windows"], dns or s["dns"], notify or s["notify"]
        write_json(SETTINGS_FILE, s)
    say(f"Time zone {s['tz']}, device windows {s['windows']}, DNS servers {'of the network only' if s['dns'] == 'network' else 'of this Mac'}; devices pick it up when they restart.")
    if restart:
        cmd_service("restart", "all")


def cmd_tell_update(version: str) -> None:
    """A notification on this Mac, once for each version. macOS shows it as coming from Script Editor.
    Without the lock: a long job must not cost it a day."""
    if not RELEASE_RE.match(version):
        raise Fail("That isn't a version.")
    if settings()["notify"] != "on" or read_json(TOLD_FILE, {}).get("version") == version:
        return
    p = run(["/usr/bin/osascript", "-e", "on run argv", "-e", "display notification (item 1 of argv) with title (item 2 of argv)", "-e", "end run", "--",
             "Open the device page and press Update. Nothing installs by itself.", f"Android emulator manager {version} is available"], timeout=20)
    if p.returncode != 0:
        raise Fail(f"macOS didn't show the notification: {p.stderr.strip()[:200]}")
    write_json(TOLD_FILE, {"version": version})


def mac_addresses() -> list[str]:
    """This Mac's IPv4 addresses, without loopback: what the page can offer to listen on."""
    found = re.findall(r"^\s+inet (\S+)", run(["/sbin/ifconfig", "-a", "inet"], timeout=5).stdout, re.M)
    return [ip for ip in dict.fromkeys(found) if IP_RE.match(ip) and not ip.startswith("127.")]


def cmd_address(ip: str | None, port: str | None) -> None:
    """Moves the manager to another address or port, then restarts it. It always listens on 127.0.0.1 as well."""
    with Lock():
        s = settings()
        new_ip, new_port = ip or s["webui_ip"], checked_int(port, 1024, 65535, "--web-ui-port") or s["webui_port"]
        if new_ip != "127.0.0.1" and new_ip not in mac_addresses():
            raise Fail(f"{new_ip} isn't an address of this Mac. It has: {', '.join(mac_addresses()) or 'none'}.")
        if new_port != s["webui_port"]:
            for host in dict.fromkeys(("127.0.0.1", new_ip)):
                with socket.socket() as probe:
                    try:
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        probe.bind((host, new_port))
                    except OSError:
                        raise Fail(f"Port {new_port} is already in use on {host}.") from None
        s["webui_ip"], s["webui_port"] = new_ip, new_port
        make_cert(new_ip)
        write_json(SETTINGS_FILE, s)
    say(f"The manager moves to https://{new_ip}:{new_port}/ now; on this Mac also https://127.0.0.1:{new_port}/")
    restart_manager_later()


def restart_manager_later() -> None:
    """Its own session: launchd stops the manager's process group, which this may run in."""
    LOGS.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(LOGS / "update.log", "ab") as log_file:
        subprocess.Popen([str(BIN), "--restart-manager", "--delay"], stdin=subprocess.DEVNULL, stdout=log_file, stderr=log_file,
                         start_new_session=True)


def cmd_restart_manager(delay: bool) -> None:
    if delay:
        time.sleep(2)   # lets the page hear that this worked
    with Lock():
        load_manager(settings())
    say("The manager was restarted.")


def manager_answers(port: int) -> bool:
    """Ours: while it is off, another account's program could take the port. Only ours has the key of this certificate."""
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE   # nobody signed it: compared with our own copy instead
    page = http.client.HTTPSConnection("127.0.0.1", port, timeout=3, context=context)
    try:
        page.connect()
        if page.sock.getpeercert(True) != ssl.PEM_cert_to_DER_cert((TLS / "web-ui.crt").read_text(encoding="utf-8")):
            return False
        page.request("GET", "/healthz")
        answer = page.getresponse()
        return answer.status == 200 and answer.read(9) == b"ok"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        page.close()


def cmd_break_glass() -> None:
    """The way in when locked out or when the page is down. Only this macOS account can run it."""
    s = settings()
    port = s["webui_port"]
    if not manager_answers(port):
        with Lock():
            s = settings()
            port = s["webui_port"]
            if not manager_answers(port):
                say("The manager doesn't answer: restarting it.")
                load_manager(s)
        end = time.monotonic() + 30
        while not manager_answers(port):
            if time.monotonic() > end:
                raise Fail(f"The manager doesn't start. Its log: {LOGS / 'manager.log'}. Running the installer again repairs it; devices keep their data.")
            time.sleep(0.5)
    p = run([str(PYTHON), "-I", str(APP / "server.py"), "admin", "break-glass"], timeout=30, env=dict(os.environ, **manager_env(s)), check=True)
    url = f"https://127.0.0.1:{port}/rescue?token={p.stdout.strip()}"
    say(f"Break-glass access, for this Mac only, once, within 15 minutes:\n  {url}")
    # The link goes to the browser through a private file: as an argument, other accounts could read it in the process list.
    page = RUN / "break-glass.html"
    page.unlink(missing_ok=True)
    with open(os.open(page, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(f'<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer"><title>Break-glass access</title>'
                f'<meta http-equiv="refresh" content="0;url={url}"><a href="{url}">Continue</a>\n')
    try:
        if run(["/usr/bin/open", str(page)], timeout=15).returncode == 0:
            time.sleep(20)   # the browser may have to start first
    finally:
        page.unlink(missing_ok=True)


def safe_rmtree(path: Path) -> None:
    """Deletes only inside this install's own folders."""
    p = path.resolve()
    if not any(p != r.resolve() and r.resolve() in p.parents for r in (DEVICES, SNAPSHOTS, SDK / "system-images", VMS, CHROMEOS)):
        raise Fail(f"Refusing to delete {path}.")
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()


def cmd_cleanup() -> None:
    with Lock(recover=False), parts_lock(wait=False):   # it may be what makes room to undo a restore
        for item in leftovers_json():
            safe_rmtree(Path(item["path"]))
            say(f"Deleted {item['path']} ({item['size']}).")
    say("Clean up done.")


def keychain_delete() -> None:
    if Path(SECURITY).exists():
        run([SECURITY, "delete-generic-password", "-a", user(), "-s", KEYCHAIN_SERVICE], timeout=15)


def cmd_uninstall() -> None:
    if BASE.name != "android-emu" or LOGS.name != "android-emu":
        raise Fail("Unexpected install folder; delete it by hand.")
    try:
        os.setsid()   # started from the web page: leave the manager's process group, so stopping it doesn't stop us
    except OSError:
        pass
    with Lock(recover=False):
        for plist in DEVICE_AGENTS.glob(f"{LABEL}.device.*.plist"):   # not the device list: it may be damaged
            agent_unload(plist.stem)
        agent_unload(f"{LABEL}.adb")
        keychain_delete()
        say("Uninstalling: devices, SDK, manager, settings and logs. The page stops now.")
        for name in ("autostart", "manager"):   # before the files go: a running manager would write new ones
            agent_unload(f"{LABEL}.{name}")
        for name in ("adb", "manager", "autostart"):
            for folder in (AGENTS, DEVICE_AGENTS):
                (folder / f"{LABEL}.{name}.plist").unlink(missing_ok=True)
        remove_app()
        shutil.rmtree(LOGS, ignore_errors=True)
        shutil.rmtree(BASE, ignore_errors=True)


# ---------------------------------------------------------------- install (manager, adb server, SDK)
def user() -> str:
    """The account's real name (not $USER/$LOGNAME), so Terminal and launchd agree on the keychain item."""
    u = pwd.getpwuid(os.getuid()).pw_name
    if not USER_RE.match(u):
        raise Fail("Unexpected user name.")
    return u


def keychain_ensure() -> None:
    """The key that encrypts the manager's 2FA secret lives in the login keychain, not in a file."""
    if run([SECURITY, "find-generic-password", "-a", user(), "-s", KEYCHAIN_SERVICE], timeout=15).returncode == 0:
        return
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    # Sent on stdin to `security -i`, so the key never appears in a process listing.
    cmd = f'add-generic-password -a "{user()}" -s "{KEYCHAIN_SERVICE}" -l "android-emu web manager" -w "{key}"\n'
    p = run([SECURITY, "-i"], timeout=30, stdin=None, input=cmd)
    if p.returncode != 0 or "error" in (p.stdout + p.stderr).lower():
        raise Fail("Couldn't store the manager key in the login keychain.")


def make_cert(ip: str) -> None:
    crt, key, made_for = TLS / "web-ui.crt", TLS / "web-ui-cert.key", TLS / "web-ui.ip"
    if crt.exists() and key.exists() and made_for.exists() and made_for.read_text(encoding="utf-8").strip() == ip:
        return   # the certificate names the address, so a new --web-ui-ip needs a new one
    TLS.mkdir(parents=True, exist_ok=True, mode=0o700)
    code = ("import sys,datetime,ipaddress\n"
            "from cryptography import x509\nfrom cryptography.x509.oid import NameOID\n"
            "from cryptography.hazmat.primitives import hashes,serialization\n"
            "from cryptography.hazmat.primitives.asymmetric import ec\n"
            "k=ec.generate_private_key(ec.SECP256R1());n=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'android-emu')])\n"
            "t=datetime.datetime.now(datetime.timezone.utc)\n"
            "san=x509.SubjectAlternativeName([x509.DNSName('localhost'),x509.IPAddress(ipaddress.ip_address('127.0.0.1')),"
            "x509.IPAddress(ipaddress.ip_address(sys.argv[1]))])\n"
            "c=x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(x509.random_serial_number())"
            ".not_valid_before(t).not_valid_after(t+datetime.timedelta(days=825)).add_extension(san,False).sign(k,hashes.SHA256())\n"
            "open(sys.argv[3],'wb').write(k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))\n"
            "open(sys.argv[2],'wb').write(c.public_bytes(serialization.Encoding.PEM))\n")
    old = os.umask(0o077)
    try:
        run([sys.executable, "-I", "-c", code, ip, str(crt), str(key)], timeout=60, check=True)
        made_for.write_text(ip + "\n", encoding="utf-8")
    finally:
        os.umask(old)


def manager_env(s: dict[str, Any]) -> dict[str, str]:
    return {"AEMU_SETUP": str(BIN), "WEBUI_DIR": str(WEB_UI), "WEBUI_STATE": str(WEB_STATE),
            "WEBUI_KEY_KEYCHAIN": KEYCHAIN_SERVICE, "WEBUI_CERT": str(TLS / "web-ui.crt"),
            "WEBUI_CERT_KEY": str(TLS / "web-ui-cert.key"), "ADB_SOCKET": str(ADB_SOCK),
            "WEBUI_KEEP_AWAKE": "" if s["webui_ip"] == "127.0.0.1" else "1", "WEBUI_IP": s["webui_ip"], "WEBUI_PORT": str(s["webui_port"]), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}


def server_plist(name: str, s: dict[str, Any]) -> Path:
    """Of the manager or adb. macOS starts everything in LaunchAgents at login; kept with the devices' own, it only runs
    when someone starts it. Never in both places: it moves there, so only for a command that holds the lock."""
    here, other = (AGENTS, DEVICE_AGENTS) if s["login"] == "on" else (DEVICE_AGENTS, AGENTS)
    plist = here / f"{LABEL}.{name}.plist"
    if (other / plist.name).exists():
        here.mkdir(parents=True, exist_ok=True)
        os.replace(other / plist.name, plist)
    return plist


def cmd_login(on: bool) -> None:
    """Whether the manager starts when someone logs in to this Mac. What runs now keeps running."""
    with Lock():
        s = settings()
        s["login"] = "on" if on else "off"
        write_json(SETTINGS_FILE, s)
        for name in ("manager", "adb"):
            server_plist(name, s)
    say("The manager starts when you log in to this Mac." if on else f"The manager no longer starts by itself. After a restart of the Mac, start it with: '{BIN}' --restart-manager")


# ---------------------------------------------------------------- the app to double-click
APP_NAME = "Android emulator manager.app"


def make_app() -> None:
    """In the person's own Applications folder: starts the manager if it isn't running, and opens this Mac's own page.
    It is a script in an app's clothes, made here and not downloaded, so macOS opens it without questions."""
    with tempfile.TemporaryDirectory(dir=str(BASE), prefix=".app-") as tmp:
        new = Path(tmp) / APP_NAME
        (new / "Contents/MacOS").mkdir(parents=True)
        (new / "Contents/Resources").mkdir()
        with open(new / "Contents/Info.plist", "wb") as f:
            plistlib.dump({"CFBundleName": "Android emulator manager", "CFBundleIdentifier": f"{LABEL}.app", "CFBundleExecutable": "open", "CFBundleIconFile": "app",
                           "CFBundlePackageType": "APPL", "CFBundleShortVersionString": VERSION, "LSUIElement": True,
                           "LSArchitecturePriority": ["arm64"], "LSRequiresNativeExecution": True}, f)   # or macOS asks for Rosetta
        script = new / "Contents/MacOS/open"
        script.write_text(f"#!/bin/sh\nexec {shlex.quote(str(BIN))} --open\n", encoding="utf-8")
        script.chmod(0o755)
        shutil.copyfile(APP / "app.icns", new / "Contents/Resources/app.icns")
        APPLICATIONS.mkdir(parents=True, exist_ok=True)
        remove_app(keep_shortcut=True)
        if os.path.lexists(APPLICATIONS / APP_NAME):
            raise Fail(f"There is already something else named {APP_NAME} in {APPLICATIONS}. Move it away, then try again.")
        os.replace(new, APPLICATIONS / APP_NAME)


def our_app(path: Path) -> bool:
    if path.is_symlink():   # we make no links there
        return False
    try:
        with open(path / "Contents/Info.plist", "rb") as f:
            return bool(plistlib.load(f).get("CFBundleIdentifier") == f"{LABEL}.app")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def shortcut() -> Path | None:
    """The one on the Desktop, if it is there and ours."""
    link = DESKTOP_FOLDER / APP_NAME
    try:
        return link if os.readlink(link) == str(APPLICATIONS / APP_NAME) else None
    except OSError:
        return None


def remove_app(keep_shortcut: bool = False) -> None:
    if not keep_shortcut and (link := shortcut()):
        link.unlink(missing_ok=True)
    if our_app(APPLICATIONS / APP_NAME):
        shutil.rmtree(APPLICATIONS / APP_NAME, ignore_errors=True)


def cmd_shortcut(on: bool) -> None:
    if not on:
        if link := shortcut():
            try:
                link.unlink(missing_ok=True)
            except PermissionError:
                raise Fail("macOS didn't allow it. Drag the shortcut from the Desktop to the Trash yourself.") from None
        return say("The Desktop has no shortcut to the manager.")
    if not our_app(APPLICATIONS / APP_NAME):
        with Lock():
            make_app()
    if not shortcut():   # without the lock: macOS may ask first, and wait for the answer
        try:
            os.symlink(APPLICATIONS / APP_NAME, DESKTOP_FOLDER / APP_NAME)
        except FileExistsError:
            raise Fail(f"There is already something else named {APP_NAME} on the Desktop.") from None
        except PermissionError:
            raise Fail("macOS didn't allow it. Allow access to the Desktop under System Settings > Privacy & Security > Files and Folders, or drag the app there "
                       "yourself: it is in the Applications folder of your home folder.") from None
    say("The shortcut is on the Desktop.")


def cmd_open() -> None:
    """What the app does. It has no window, so a failure is shown as a message."""
    s = settings()
    try:
        if not manager_answers(s["webui_port"]):
            with Lock():
                s = settings()
                if not manager_answers(s["webui_port"]):
                    load_manager(s)
            end = time.monotonic() + 30
            while not manager_answers(s["webui_port"]):
                if time.monotonic() > end:
                    raise Fail(f"The manager doesn't start. Its log: {LOGS / 'manager.log'}")
                time.sleep(0.5)
        run(["/usr/bin/open", f"https://127.0.0.1:{s['webui_port']}/local"], timeout=15, check=True)
    except (Fail, OSError, subprocess.SubprocessError) as e:
        run(["/usr/bin/osascript", "-e", "on run argv", "-e", 'display alert "Android emulator manager" message (item 1 of argv) giving up after 60', "-e", "end run", "--", str(e)], timeout=90)
        raise


def install_agents(s: dict[str, Any]) -> None:
    LOGS.mkdir(parents=True, exist_ok=True, mode=0o700)
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    adb_plist, label = server_plist("adb", s), f"{LABEL}.adb"
    env = android_env()
    write_plist(adb_plist, f"{LABEL}.adb", [str(SDK / "platform-tools/adb"), "-L", f"localfilesystem:{ADB_SOCK}", "server", "nodaemon"],
                LOGS / "adb.log", True, {k: env[k] for k in ("HOME", "ANDROID_USER_HOME", "ANDROID_HOME")})
    agent_unload(label)
    trim_log(LOGS / "adb.log")
    agent_load(adb_plist, label)
    load_manager(s)


def ensure_adb(s: dict[str, Any]) -> None:
    """After a login without the manager, nothing has started it yet."""
    plist = server_plist("adb", s)
    if plist.exists() and not agent_state(f"{LABEL}.adb")["loaded"]:
        agent_load(plist, f"{LABEL}.adb")


def load_manager(s: dict[str, Any]) -> None:
    """(Re)starts the manager with the current settings."""
    label = f"{LABEL}.manager"
    plist = server_plist("manager", s)
    ensure_adb(s)
    write_plist(plist, label, [str(PYTHON), "-I", str(APP / "server.py")], LOGS / "manager.log", True, manager_env(s))
    agent_unload(label)
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = RUN / ".manager.port"
    tmp.write_bytes(b"x" * int(s["webui_port"]))   # while no manager runs, so there's never a page on an unguarded port
    os.replace(tmp, PORT_FILE)
    trim_log(LOGS / "manager.log")
    agent_load(plist, label)


def install_scrcpy() -> None:
    dest = WEB_UI / "scrcpy-server"
    if dest.exists() and file_digest(dest, "sha256") == SCRCPY_SHA256:
        return
    tmp = WEB_UI / ".scrcpy-server.tmp"
    fetch(SCRCPY_URL, tmp, timeout=300)
    verify(tmp, "sha256", SCRCPY_SHA256)
    os.replace(tmp, dest)


def needs_password(s: dict[str, Any]) -> bool:
    """Opens the page's first-password form for 24 hours if no password is set yet."""
    env = dict(os.environ, **manager_env(s))
    p = run([str(PYTHON), "-I", str(APP / "server.py"), "admin", "status"], timeout=30, env=env)
    if "Password set: yes" in p.stdout:
        return False
    run([str(PYTHON), "-I", str(APP / "server.py"), "admin", "open-setup"], timeout=30, env=env, check=True)
    return True


def cmd_install(a: argparse.Namespace) -> None:
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        raise Fail("This installer is for Macs with Apple silicon.")
    if os.geteuid() == 0:
        raise Fail("Run the installer as yourself, not with sudo: everything goes in your own Library.")
    with Lock(wait=3600, inherit=True):   # install.sh already holds the lock and hands it over; fallback waits if run directly
        s = settings()
        existing = any((x / f"{LABEL}.manager.plist").exists() for x in (AGENTS, DEVICE_AGENTS))   # not one that broke off
        if a.web_ui_ip is not None:
            if not IP_RE.match(a.web_ui_ip):
                raise Fail("--web-ui-ip must be an IPv4 address of this Mac (127.0.0.1 = this Mac only).")
            if a.web_ui_ip != "127.0.0.1" and a.web_ui_ip not in mac_addresses():
                raise Fail(f"{a.web_ui_ip} isn't an address of this Mac. It has: {', '.join(mac_addresses()) or 'none'}.")
            s["webui_ip"] = a.web_ui_ip
        s["webui_port"] = checked_int(a.web_ui_port, 1024, 65535, "--web-ui-port") or s["webui_port"]
        for p in (STATE, WEB_STATE, DEVICES, DEVICE_AGENTS, ANDROID_HOME_DIR / ".android"):
            p.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_json(SETTINGS_FILE, s)
        install_scrcpy()
        images = [] if a.no_image else sorted(images_in_use()) or ([] if existing else installed_images()[-1:] or [pick_image("phone", None)])   # a first phone then starts without a download
        if sdk_complete(images):   # updated from the page, when asked: never under a running device
            say("Android's own components stay as they are; Updates on the page renews them.")
        else:
            cmd_licenses(a.accept_licenses)
            install_sdk(images, a.accept_licenses)
        keychain_ensure()
        make_cert(s["webui_ip"])
        first_visit = needs_password(s)   # first: it creates the sign-in file the manager needs to start
        install_agents(s)
        try:
            make_app()
        except (Fail, OSError) as e:   # everything else works without it
            say(f"WARNING: the app to double-click couldn't be made: {e}")
    here = f"https://127.0.0.1:{s['webui_port']}/"
    say(f"\nandroid-emu {VERSION} is installed.\n  On this Mac:       {here}\n  Settings and help: {here}local (this Mac only, no sign-in)\n  Or open:           {APPLICATIONS / APP_NAME}")
    if s["webui_ip"] != "127.0.0.1":
        say(f"  On your network:   https://{s['webui_ip']}:{s['webui_port']}/")
    if first_visit:
        say("  Choose the password now. Until you do (24 hours at most), anyone who can open the page could.")
        if sys.stdin.isatty():
            run(["/usr/bin/open", here], timeout=15)


# ---------------------------------------------------------------- updates (check, then only when asked)
def updates_module() -> Any:
    """The release checker, next to this file."""
    sys.path.insert(0, str(APP))   # python -I leaves the script's folder out
    import updates
    return updates


def check_sdk() -> dict[str, Any]:
    res: dict[str, Any] = {"installed": [], "updates": [], "available": False, "error": None}
    try:
        with tempfile.TemporaryDirectory(dir=str(BASE)) as tmp:
            wanted = wanted_packages(sorted(images_in_use() | set(installed_images())), Path(tmp))
    except (Fail, OSError, subprocess.TimeoutExpired) as e:
        res["error"] = f"Couldn't check Google's package list: {e}"
        return res
    for pkg, _, dest in wanted:
        rev, newest = dest / ".aemu-revision", ".".join(map(str, pkg["rev"]))
        have = rev.read_text(encoding="utf-8").strip() if rev.exists() else "missing"
        res["installed"].append({"id": pkg["path"], "version": have, "available": newest if newest != have else None})
        if newest != have:
            res["updates"].append({"id": pkg["path"], "installed": have, "available": newest})
    res["available"] = bool(res["updates"])
    return res


def newer_android() -> list[dict[str, str]]:
    """Devices that could move to a newer Android. A hint, not counted as an update: staying on a version is fine."""
    out, newest = [], {}
    try:
        for d in android_devices():
            kind = "desktop" if d["type"] == "desktop" else "phone"
            newest[kind] = newest.get(kind) or pick_image(kind, None)
            if api_of(newest[kind]) > api_of(image_of(d)):
                out.append({"device": d["name"], "has": android_name(image_of(d)), "newest": android_name(newest[kind])})
    except (Fail, OSError, subprocess.TimeoutExpired):
        return []
    return out


def cmd_check_updates(as_json: bool) -> None:
    u = updates_module()
    app, sdk = u.check_app(VERSION, REPO_URL), check_sdk()
    books = check_chromebooks()
    report = {"checked_at": int(time.time()), "app": app, "sdk": sdk, "newer_android": newer_android(), "chromebooks": books,
              "available_count": int(app["available"]) + int(sdk["available"]) + sum(bool(x["chromeos_new"] or x["linux_updates"]) for x in books)}
    if as_json:
        print(json.dumps(report))
        return
    say(f"This app: {app['current']}" + (f" -> {app['latest']}" if app["available"] else f" ({app['error'] or 'up to date'})"))
    for x in sdk["installed"]:
        say(f"Android:  {x['id']} {x['version']}" + (f" -> {x['available']}" if x["available"] else ""))
    for x in report["newer_android"]:
        say(f"{x['device']}: {x['has']}, {x['newest']} is out (--upgrade {x['device']})")
    for x in books:
        say(f"{x['device']}: {x['chromeos']}" + (f" -> {x['chromeos_new']} (--update-chromeos {x['device']})" if x["chromeos_new"] else "")
            + (f", {x['linux_updates']} Linux updates (--update-linux {x['device']})" if x["linux_updates"] else ""))
    if sdk["error"]:
        say(f"Android:  {sdk['error']}")


def cmd_update_sdk(restart: bool) -> None:
    """Replaces the emulator, adb and Android images with Google's newest. Never under a running device."""
    with Lock():
        running = [d for d in android_devices() if device_state(d) in ("active", "activating")]
        if running and not restart:
            raise Fail(f"Running: {', '.join(d['name'] for d in running)}. Stop them first, or choose to restart them.")
        for d in running:
            stop(d)
        try:
            install_sdk(sorted(images_in_use() | set(installed_images())), False)
            label = f"{LABEL}.adb"
            agent_unload(label)
            agent_load(server_plist("adb", settings()), label)
        finally:
            for d in running:
                start(d)
    say("Android components are up to date.")


def cmd_update_app() -> None:
    """Downloads the newest release's installer, checks it against the release's SHA-256 list, and runs it."""
    u = updates_module()
    app = u.check_app(VERSION, REPO_URL)
    if app["error"]:
        raise Fail(app["error"])
    if not app["available"]:
        say(f"Already running the newest version ({VERSION}).")
        return
    base = f"{REPO_URL}/releases/download/v{app['latest']}/"
    dl = Path(tempfile.mkdtemp(prefix=".update-", dir=str(BASE)))
    try:
        script, sums = dl / u.SCRIPT_ASSET, dl / u.SUMS_ASSET
        say(f"Downloading v{app['latest']}...")
        fetch(base + u.SCRIPT_ASSET, script, timeout=300)
        fetch(base + u.SUMS_ASSET, sums, timeout=60)
        if u.verify_sum(str(sums), str(script), u.SCRIPT_ASSET) != 0:
            raise Fail("The download doesn't match the release's checksum: nothing was installed.")
        LOGS.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Its own session: installing restarts the manager, and launchd stops the manager's process group.
        with open(LOGS / "update.log", "wb") as log:
            subprocess.Popen(["/bin/sh", "-c", '/bin/bash "$1"; rm -rf "$2"', "sh", str(script), str(dl)],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    except BaseException:
        shutil.rmtree(dl, ignore_errors=True)
        raise
    say(f"Installing v{app['latest']}. This page reconnects in a moment; devices keep running. Details: {LOGS / 'update.log'}")


# ---------------------------------------------------------------- command line
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aemu", description="android-emu for macOS (per user, no admin).")
    add = p.add_argument
    add("--install", action="store_true", help="install or repair: SDK, manager, adb server")
    add("--accept-licenses", action="store_true", help="accept the Android SDK licenses without asking (read them first)")
    add("--licenses", action="store_true", help="show and accept Google's Android SDK licenses")
    add("--no-image", action="store_true", help="skip the Android system image (CI)")
    add("--web-ui-ip"), add("--web-ui-port")
    add("--list", action="store_true"), add("--json", action="store_true")
    add("--device", choices=sorted(KINDS)), add("--name"), add("--data-size"), add("--cores"), add("--memory", metavar="GB", help="for a Chromebook")
    add("--android-apps", choices=ON_OFF, help="Android and the Play Store on a Chromebook; with --device chromebook, --name or --reset")
    add("--apps", metavar="NAME", help="a Chromebook's Android apps"), add("--open-app", metavar="NAME"), add("--package", help="with --open-app")
    add("--install-apk", metavar="NAME", help="an app for a Chromebook's Android, on stdin"), add("--apk-sizes", metavar="BYTES[,BYTES...]")
    add("--net-profile", choices=NET_PROFILES, help="what a device can reach; with --device or --set-profile")
    add("--set-profile", metavar="NAME")
    add("--android", metavar="API", help="Android version for --device and --upgrade, for example 37.2 (default: the newest)")
    add("--android-versions", action="store_true"), add("--upgrade", metavar="NAME")
    add("--snapshot", metavar="NAME"), add("--restore", metavar="NAME"), add("--delete-snapshot", metavar="NAME")
    add("--snapshot-name"), add("--clone", metavar="NAME"), add("--rename", metavar="NAME"), add("--new-name", help="with --clone or --rename")
    for verb in ("start", "stop", "restart"):
        add(f"--{verb}", metavar="NAME|all")
    add("--reset"), add("--remove"), add("--purge", action="store_true"), add("--yes", action="store_true")
    add("--cleanup", action="store_true"), add("--uninstall", action="store_true")
    add("--keyboard-on"), add("--keyboard-off"), add("--animations-on"), add("--animations-off")
    add("--rotate", metavar="NAME"), add("--display"), add("--display-density"), add("--display-size")
    add("--save-as", metavar="LABEL", help="with an extension to install or lock: keeps it in your list for other devices")
    add("--saved-extensions", action="store_true"), add("--forget-extension", metavar="ID")
    add("--remove-extension", metavar="NAME", help="with --extension-id, for a Chromebook"), add("--install-extension", metavar="NAME"), add("--extension-id", default="")
    add("--lock-extension", metavar="NAME", help="with --extension-id, and --update-url if it isn't in the Web Store")
    add("--unlock-extension", metavar="NAME"), add("--extensions", metavar="NAME"), add("--update-url")
    add("--autostart-on", metavar="NAME", help="start this device when you log in to the Mac"), add("--autostart-off", metavar="NAME")
    add("--autostart-run", action="store_true", help=argparse.SUPPRESS)
    add("--logs"), add("--lines", default="200"), add("--diagnostics", action="store_true")
    add("--tz"), add("--restart-devices", action="store_true")
    add("--check-updates", action="store_true"), add("--update-app", action="store_true"), add("--update-sdk", action="store_true")
    add("--update-linux", metavar="NAME", help="a Chromebook's Linux packages"), add("--update-chromeos", metavar="NAME", help="a Chromebook's ChromeOS")
    add("--dns", choices=DNS_MODES, help="DNS servers devices use: the Mac's, or only those your network's DHCP hands out")
    add("--open", action="store_true", help="start the manager if needed, and open this Mac's own page")
    add("--shortcut", choices=ON_OFF, help="an icon on the Desktop that does the same")
    add("--login", choices=ON_OFF, help="start the manager when you log in to this Mac")
    add("--notify", choices=ON_OFF, help="tell this Mac when a new version is out")
    add("--tell-update", metavar="VERSION", help=argparse.SUPPRESS)
    add("--windows", choices=WINDOWS, help="how device windows start on this Mac")
    add("--set-address", action="store_true", help="move the manager to --web-ui-ip and/or --web-ui-port")
    add("--restart-manager", action="store_true"), add("--restart-manager-soon", action="store_true", help=argparse.SUPPRESS), add("--delay", action="store_true", help=argparse.SUPPRESS)
    add("--break-glass", action="store_true", help="locked out? opens a one-time page on this Mac to reset the password or 2FA")
    add("--run", help=argparse.SUPPRESS), add("--version", action="store_true")
    return p


def need_yes(a: argparse.Namespace, what: str) -> None:
    if not a.yes:
        raise Fail(f"{what} can't be undone: add --yes to confirm.")


# Options that name a device and only make sense for Android.
ANDROID_ONLY = ("keyboard_on", "keyboard_off", "animations_on", "animations_off", "rotate", "display", "lock_extension", "unlock_extension",
                "upgrade")


def dispatch(a: argparse.Namespace) -> int:
    simple: list[tuple[Any, Any]] = [
        (a.version, lambda: say(f"android-emu {VERSION} (macOS) {REPO_URL}")),
        (a.android_versions, lambda: cmd_versions(a.device, a.json)),   # before --device, which only narrows it
        (a.install, lambda: cmd_install(a)),
        (a.licenses, lambda: cmd_licenses(a.accept_licenses)),
        (a.list, lambda: cmd_list(a.json)),
        (a.logs, lambda: cmd_logs(a.logs, a.lines)),
        (a.diagnostics, cmd_diagnostics),
        (a.keyboard_on, lambda: cmd_keyboard(a.keyboard_on, True)),
        (a.keyboard_off, lambda: cmd_keyboard(a.keyboard_off, False)),
        (a.animations_on, lambda: cmd_animations(a.animations_on, True)),
        (a.animations_off, lambda: cmd_animations(a.animations_off, False)),
        (a.autostart_on, lambda: cmd_autostart(a.autostart_on, True)),
        (a.autostart_off, lambda: cmd_autostart(a.autostart_off, False)),
        (a.autostart_run, cmd_autostart_run),
        (a.rotate, lambda: cmd_rotate(a.rotate)),
        (a.display, lambda: cmd_display(a.display, a.display_density, a.display_size)),
        (a.lock_extension, lambda: cmd_lock_extension(a.lock_extension, a.extension_id, a.update_url)),
        (a.unlock_extension, lambda: cmd_unlock_extension(a.unlock_extension, a.extension_id)),
        (a.extensions, lambda: cmd_extensions(a.extensions, a.json)),
        (a.install_extension, lambda: cmd_extension(a.install_extension, a.extension_id, a.update_url)),
        (a.saved_extensions, lambda: cmd_saved_extensions(a.json)),
        (a.forget_extension, lambda: cmd_forget_extension(a.forget_extension)),
        (a.remove_extension, lambda: cmd_remove_extension(a.remove_extension, a.extension_id)),
        (a.set_address, lambda: cmd_address(a.web_ui_ip, a.web_ui_port)),
        (a.restart_manager, lambda: cmd_restart_manager(a.delay)),
        (a.restart_manager_soon, restart_manager_later),
        (a.break_glass, cmd_break_glass),
        (a.open, cmd_open),
        (a.shortcut, lambda: cmd_shortcut(a.shortcut == "on")),
        (a.login, lambda: cmd_login(a.login == "on")),
        (a.tell_update, lambda: cmd_tell_update(a.tell_update)),
        (a.tz or a.windows or a.dns or a.notify, lambda: cmd_settings(a.tz, a.windows, a.dns, a.restart == "all", a.notify)),
        (a.start or a.stop or a.restart, lambda: cmd_service(
            "start" if a.start else "stop" if a.stop else "restart", a.start or a.stop or a.restart)),
        (a.apps, lambda: cmd_apps(a.apps, a.json)),
        (a.open_app, lambda: cmd_open_app(a.open_app, a.package)),
        (a.install_apk, lambda: cmd_install_apk(a.install_apk, a.apk_sizes)),
        (a.device, lambda: cmd_add(a.device, a)),
        (a.reset, lambda: (need_yes(a, "A factory reset"), cmd_reset(a.reset, a.data_size, a.android_apps))),
        (a.remove, lambda: (a.purge and need_yes(a, "Deleting a device's data"), cmd_remove(a.remove, a.purge))),
        (a.cleanup, lambda: (need_yes(a, "Clean up"), cmd_cleanup())),
        (a.uninstall, lambda: (need_yes(a, "Uninstall"), cmd_uninstall())),
        (a.check_updates, lambda: cmd_check_updates(a.json)),
        (a.update_app, cmd_update_app),
        (a.update_linux, lambda: cmd_update_linux(a.update_linux)),
        (a.update_chromeos, lambda: cmd_update_chromeos(a.update_chromeos)),
        (a.update_sdk, lambda: cmd_update_sdk(a.restart_devices)),
        (a.set_profile, lambda: cmd_profile(a.set_profile, a.net_profile)),
        (a.upgrade, lambda: cmd_upgrade(a.upgrade, a.android)),
        (a.snapshot, lambda: cmd_snapshot(a.snapshot, a.snapshot_name)),
        (a.restore, lambda: (need_yes(a, "Restoring over the device's current state"), cmd_restore(a.restore, a.snapshot_name))),
        (a.delete_snapshot, lambda: (need_yes(a, "Deleting a snapshot"), cmd_delete_snapshot(a.delete_snapshot, a.snapshot_name))),
        (a.clone, lambda: cmd_clone(a.clone, a.new_name)),
        (a.rename, lambda: cmd_rename(a.rename, a.new_name)),
        (a.name, lambda: cmd_change(a)),
    ]
    if a.run:
        return cmd_run(a.run)
    for option in ANDROID_ONLY:
        if (name := getattr(a, option)) and is_chromebook(find_device(name)):
            raise Fail(f"{name} is a Chromebook: --{option.replace('_', '-')} is for Android devices.")
    if a.save_as is not None:   # before installing: a failed install can then be tried again from the list
        save_extension(a.extension_id, a.update_url, a.save_as)
    for cond, fn in simple:
        if cond:
            fn()
            return 0
    parser().print_help()
    return 0


def main(argv: list[str]) -> int:
    try:
        return dispatch(parser().parse_args(argv))
    except Fail as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired as e:
        print(f"Error: {Path(str(e.cmd[0])).name} timed out.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
