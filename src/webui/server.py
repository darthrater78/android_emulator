#!/usr/bin/python3
"""Web manager for the Android emulators on this Mac.

Installed by setup-android-emu-macos.sh and run as the user's own LaunchAgent. Every
change it makes goes through the backend (aemu.py). It also relays a WebSocket, after
sign-in: /ws/adb to the private adb server's socket, for the Video view.

It always listens on 127.0.0.1, and on the LAN address if one is set. Two things exist on 127.0.0.1 only:
/local, settings and troubleshooting without a sign-in, and /rescue, which needs a one-time link that only
'aemu --break-glass' makes.

Run with 'admin ...' it manages the sign-in data instead; aemu.py does that for you.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import selectors
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any, Callable
from urllib.parse import parse_qs, quote, urlparse

VERSION = "@@VERSION@@"
REPO_URL = "@@REPO_URL@@"

SETUP = os.environ.get("AEMU_SETUP", "")      # the backend's command; aemu.py sets all of these
WEB_DIR = Path(os.environ.get("WEBUI_DIR", "web-ui"))
STATE_DIR = Path(os.environ.get("WEBUI_STATE", "state"))
KEY_KEYCHAIN = os.environ.get("WEBUI_KEY_KEYCHAIN", "")   # the login-keychain item that holds the key
KEY_FILE = Path(os.environ.get("WEBUI_KEY_FILE", "web-ui.key"))   # used instead when no item is named (the tests)
ADB_SOCKET = os.environ.get("ADB_SOCKET", "adb.sock")
BIND_IP = os.environ.get("WEBUI_IP", "127.0.0.1")
BIND_PORT = int(os.environ.get("WEBUI_PORT", "8443"))
CERT = os.environ.get("WEBUI_CERT", "web-ui.crt")
CERT_KEY = os.environ.get("WEBUI_CERT_KEY", "web-ui-cert.key")
SCRCPY_SERVER = WEB_DIR / "scrcpy-server"
AUTH_FILE = STATE_DIR / "auth.json"
RESCUE_FILE = STATE_DIR / "rescue.json"   # the hash of the one-time break-glass link
RUN_DIR = Path(ADB_SOCKET).parent         # aemu.py notes the running devices here
UPDATES_FILE = STATE_DIR / "updates.json"

SESSION_TTL = 12 * 3600
SESSION_CHECK = 3.0
PENDING_TTL = 300
TRUST_TTL = 30 * 24 * 3600
UPDATE_INTERVAL = 24 * 3600
LOCK_WINDOW = 900
LOCK_PER_IP = 8
LOCK_GLOBAL = 30
SESSION_COOKIE = "aemu_session"
TRUST_COOKIE = "aemu_trust"
RESCUE_COOKIE = "aemu_rescue"
RESCUE_TTL = 15 * 60

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}\Z")
TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}\Z")
SIZE_RE = re.compile(r"^([0-9]{3,4})x([0-9]{3,4})\Z")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_BODY = 65536
MAX_APK = 8 * 1024 ** 3   # all files of one app together
APK_TIME = 900   # s, for sending and installing it together. The VM gives up by itself a little earlier
MAX_WS_MESSAGE = 16 * 1024 * 1024
MAX_WS_BUFFER = 32 * 1024 * 1024

lock = threading.Lock()
auth_lock = threading.Lock()
apk_busy: set[str] = set()   # Chromebooks an app is on its way to, one at a time each. Guarded by lock
guess_lock = threading.Lock()   # password and code checks run one at a time, so parallel guesses can't outrun the limit
sessions: dict[str, dict[str, Any]] = {}          # token -> {"exp": t, "full": bool}
rescues: dict[str, float] = {}                    # break-glass cookie -> when it ends
failures: dict[str, list[float]] = {}          # ip -> [timestamps]
global_failures: list[float] = []   # timestamps
job: dict[str, Any] = {"id": 0, "title": "", "running": False, "output": "", "code": None, "started": 0, "ended": 0}
status_cache: dict[str, Any] = {"t": 0.0, "data": None, "err": None}
updates_lock = threading.Lock()
updates_state: dict[str, Any] = {"data": None, "checking": False, "error": None}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- secrets and auth data
def read_key_text() -> str:
    if not KEY_KEYCHAIN:
        return KEY_FILE.read_text(encoding="utf-8")
    import pwd
    account = pwd.getpwuid(os.getuid()).pw_name   # the same name the installer stored the item under
    p = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", account, "-s", KEY_KEYCHAIN, "-w"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise SystemExit(f"Couldn't read the manager key from the login keychain ({KEY_KEYCHAIN}).")
    return p.stdout


def load_key() -> bytes:
    raw = base64.b64decode(read_key_text().strip())
    if len(raw) < 32:
        raise SystemExit(f"{KEY_KEYCHAIN or KEY_FILE} holds a key that is too short")
    return raw


def subkey(key: bytes, label: str) -> bytes:
    return hmac.new(key, label.encode(), hashlib.sha256).digest()


def fernet(key: bytes) -> Any:
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(subkey(key, "totp-secret")))


def load_auth() -> dict[str, Any]:
    try:
        return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write_json_atomic(path: Path, data: Any, indent: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(data, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_auth(data: dict[str, Any]) -> None:
    write_json_atomic(AUTH_FILE, data, indent=1)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt$15$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2 ** int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def totp_at(secret: bytes, counter: int) -> str:
    mac = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_secret(key: bytes, auth: dict[str, Any]) -> bytes | None:
    token = auth.get("totp", {}).get("secret_enc")
    if not token or not isinstance(token, str):
        return None
    from cryptography.fernet import InvalidToken
    try:
        return fernet(key).decrypt(token.encode())
    except (InvalidToken, ValueError, TypeError):
        return None


def check_totp(key: bytes, auth: dict[str, Any], code: str) -> int | None:
    """Returns the matched time step, or None. Allows one step of clock drift."""
    secret = totp_secret(key, auth)
    if not secret or not re.fullmatch(r"\d{6}", code or ""):
        return None
    now = int(time.time()) // 30
    last = auth.get("totp", {}).get("last_step", 0)
    for step in (now - 1, now, now + 1):
        if step > last and hmac.compare_digest(totp_at(secret, step), code):
            return step
    return None


def recovery_hash(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").lower().encode()).hexdigest()


def new_recovery_codes() -> list[str]:
    codes = []
    for _ in range(10):
        raw = base64.b32encode(secrets.token_bytes(10)).decode().lower()  # 80 bits
        codes.append("-".join(raw[i:i + 4] for i in range(0, 16, 4)))
    return codes


def trust_sign(key: bytes, payload: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(subkey(key, "trust-cookie"), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def trust_verify(key: bytes, auth: dict[str, Any], token: str) -> str | None:
    try:
        body, sig = token.split(".")
        want = hmac.new(subkey(key, "trust-cookie"), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, want):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        return None
    if payload.get("epoch") != auth.get("epoch", 0) or exp < time.time():
        return None
    if payload.get("id") not in {d["id"] for d in auth.get("devices", [])}:
        return None
    return str(payload["id"])


# ---------------------------------------------------------------- backend calls
def clean(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "")


def setup(args: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        p = subprocess.run([SETUP] + args, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.returncode, clean(p.stdout), clean(p.stderr)
    except subprocess.TimeoutExpired:
        return 124, "", "Timed out"


def get_status(force: bool = False) -> tuple[dict[str, Any] | None, str | None]:
    with lock:
        if not force and status_cache["data"] is not None and time.time() - status_cache["t"] < 2:
            return status_cache["data"], None
    code, out, err = setup(["--list", "--json"], timeout=30)
    data, error = None, None
    if code == 0:
        try:
            data = json.loads(out)
        except ValueError:
            error = "The backend returned something that isn't JSON."
    else:
        error = (err or out).strip() or f"exit {code}"
    with lock:
        if data is not None:
            status_cache.update(t=time.time(), data=data, err=None)
    return data, error


def run_job(args: list[str]) -> None:
    code = 1
    try:
        p = subprocess.Popen([SETUP] + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, bufsize=1, errors="replace")
        for line in p.stdout or []:
            with lock:
                job["output"] = (job["output"] + clean(line))[-300_000:]
        code = p.wait()
    except OSError as e:
        with lock:
            job["output"] += f"\n{e}\n"
    with lock:
        job.update(running=False, code=code, ended=time.time())
        status_cache["t"] = 0
    # Not after --update-app: this is still the old version then. The new one checks when it starts (for_this_version).
    if code == 0 and args and args[0] in ("--update-sdk", "--upgrade", "--update-linux", "--update-chromeos"):
        threading.Thread(target=run_update_check, daemon=True).start()


def load_updates_file() -> dict[str, Any] | None:
    try:
        raw = json.loads(UPDATES_FILE.read_text(encoding="utf-8"))
        return for_this_version(raw) if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def for_this_version(data: dict[str, Any]) -> dict[str, Any]:
    """The last check as it applies to the manager that runs now. One made by an earlier version would still offer the
    update that has just been installed; without its time, a new check runs at once."""
    app, sdk = data.get("app"), data.get("sdk")
    if not isinstance(app, dict) or app.get("current") == VERSION:
        return data
    return {**data, "app": {**app, "current": VERSION, "available": False, "error": None}, "checked_at": 0,
            "available_count": int(isinstance(sdk, dict) and bool(sdk.get("available")))}


def save_updates_file(data: dict[str, Any]) -> None:
    try:
        write_json_atomic(UPDATES_FILE, data)
    except OSError as e:
        log(f"[updates] couldn't save cache: {e}")


def run_update_check() -> tuple[dict[str, Any] | None, str | None, bool]:
    """A read-only check. Returns (data, error, busy)."""
    with updates_lock:
        if updates_state["checking"]:
            return updates_state["data"], None, True
        updates_state["checking"] = True
    data: dict[str, Any] | None = None
    err: str | None = None
    try:
        p = subprocess.run(
            [SETUP, "--check-updates", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if p.returncode == 0:
            parsed = json.loads(p.stdout)
            if isinstance(parsed, dict):
                data = parsed
            else:
                err = "Unexpected update check output."
        else:
            err = (p.stderr or p.stdout).strip() or f"exit {p.returncode}"
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        err = f"Update check failed: {e}"
    with updates_lock:
        if data is not None:
            updates_state["data"] = data
            updates_state["error"] = None
            save_updates_file(data)
        else:
            updates_state["error"] = err
        updates_state["checking"] = False
    return data, err, False


def new_version(data: Any) -> str | None:
    """The newer version of this app that the last check found."""
    app = data.get("app") if isinstance(data, dict) else None
    return str(app["latest"]) if isinstance(app, dict) and app.get("available") and app.get("latest") else None


def tell_this_mac(data: Any) -> None:
    """aemu.py shows it once for each version, if Settings allows it. The page has a banner of its own."""
    if not (version := new_version(data)):
        return
    try:
        p = subprocess.run([SETUP, "--tell-update", version], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False)
        if p.returncode != 0:
            log(f"[updates] notification: {(p.stderr or p.stdout).strip()[:300]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"[updates] notification: {e}")


def updates_summary() -> dict[str, Any]:
    with updates_lock:
        if updates_state["data"] is None:
            updates_state["data"] = load_updates_file()
        data = updates_state["data"]
        checking = updates_state["checking"]
    return {
        "available": int(data.get("available_count") or 0) if isinstance(data, dict) else 0,
        "version": new_version(data),
        "checked_at": data.get("checked_at") if isinstance(data, dict) else None,
        "checking": checking,
    }


def first_choice(option: str, on: bool) -> None:
    """One of the two options beside the first password."""
    code, out, err = setup([option, "on" if on else "off"], timeout=300)
    if code != 0:
        log(f"[setup] {option}: {(err or out).strip()[:300]}")
    with lock:
        status_cache["t"] = 0


def update_checker_loop() -> None:
    """Checks for updates once a day in the background. Never installs anything."""
    with updates_lock:
        if updates_state["data"] is None:
            updates_state["data"] = load_updates_file()
        just_updated = isinstance(updates_state["data"], dict) and not updates_state["data"].get("checked_at")
    time.sleep(2 if just_updated else 60)
    retry_at = 0.0
    while True:
        with updates_lock:
            data = updates_state["data"]
            last = int(data.get("checked_at") or 0) if isinstance(data, dict) else 0
        if time.time() - last >= UPDATE_INTERVAL and time.time() >= retry_at:
            found, err, _ = run_update_check()
            tell_this_mac(found)
            if err:
                retry_at = time.time() + 3600   # not every five minutes
                log(f"[updates] daily check: {err}")
        time.sleep(300)


def start_job(title: str, args: list[str]) -> bool:
    with lock:
        if job["running"]:
            return False
        job.update(id=job["id"] + 1, title=title, running=True, output="", code=None, started=time.time(), ended=0)
    threading.Thread(target=run_job, args=(args,), daemon=True).start()
    return True


def unguarded_devices() -> list[str]:
    """Running devices whose emulator doesn't (yet) keep Android away from this manager's loopback port, such as those
    started by an older version. While there is one, /local stays shut: an app in it could use the page too."""
    out = []
    for f in RUN_DIR.glob("*.json"):
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
            os.kill(int(info["pid"]), 0)
            if info.get("guard") is True and f.with_suffix(".filter").exists():
                continue
        except (FileNotFoundError, ProcessLookupError):
            continue   # it has just stopped
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass       # can't tell: shut
        out.append(f.stem)
    return sorted(out)


class Req:
    """One request from the page. Every field is checked against an allow-list
    before it becomes a backend argument; anything else raises ValueError."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def name(self) -> str:
        n = str(self.data.get("name") or "").strip()
        if not NAME_RE.match(n):
            raise ValueError("Names are lowercase letters, digits and dashes.")
        return n

    def opt_name(self) -> str | None:
        return self.name() if str(self.data.get("name") or "").strip() else None

    def opt_int(self, key: str, lo: int, hi: int, label: str) -> str | None:
        v = self.data.get(key)
        if v in (None, ""):
            return None
        if isinstance(v, (bool, float)):
            raise ValueError(f"{label} must be a whole number.")
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a whole number.")
        if not lo <= n <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi}.")
        return str(n)

    def opt_switch(self, key: str, label: str) -> str | None:
        v = self.data.get(key)
        if v is None:
            return None
        if not isinstance(v, bool):
            raise ValueError(f"{label} can only be on or off.")
        return "on" if v else "off"

    def opt_other_name(self, key: str) -> str | None:
        v = str(self.data.get(key) or "").strip()
        if v and not NAME_RE.match(v):
            raise ValueError("Names are lowercase letters, digits and dashes.")
        return v or None

    def opt_version(self) -> str | None:
        v = str(self.data.get("android") or "").strip()
        if v and not VERSION_RE.match(v):
            raise ValueError("Pick an Android version from the list.")
        return v or None

    def confirmed(self, expected: str, message: str) -> None:
        if self.data.get("confirm") != expected:
            raise ValueError(message)

    def device_options(self) -> list[str]:
        """--data-size, --cores and (Chromebooks) --memory and --android-apps, for add and change."""
        pairs = [("--data-size", self.opt_int("size", 2, 512, "Storage")),
                 ("--cores", self.opt_int("cores", 1, os.cpu_count() or 1, "CPU cores")),
                 ("--memory", self.opt_int("memory", 3, 64, "Memory")), ("--android-apps", self.opt_switch("android_apps", "Android apps"))]
        return [x for flag, value in pairs if value for x in (flag, value)]


EXTENSION_RE = re.compile(r"^(?:https://chromewebstore\.google\.com/detail/(?:[^/?#\s]+/)?)?([a-p]{32})(?:[/?#]\S*)?\Z")
UPDATE_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?/[A-Za-z0-9._~/?=&%+-]{0,300}\Z")   # as in src/macos/aemu.py
LABEL_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,40}\Z")   # as in src/macos/aemu.py
STORE_UPDATES = "https://clients2.google.com/service/update2/crx"
PACKAGE_RE = re.compile(r"^(?=.{3,200}\Z)[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+\Z")   # as in src/macos/aemu.py
APK_SIZES_RE = re.compile(r"^[1-9]\d{0,10}(?:,[1-9]\d{0,10}){0,63}\Z")                     # as in src/macos/aemu.py
VERSION_RE = re.compile(r"^\d{2,3}(?:\.\d{1,2})?\Z")   # an Android API level, such as 37.2
NET_PROFILES = ("home", "outside", "restricted", "offline")   # as in src/macos/aemu.py
WINDOWS = ("minimized", "hidden", "normal")                   # as in src/macos/aemu.py
DNS_MODES = ("mac", "network")                                # as in src/macos/aemu.py
Action = tuple[str, list[str], str]   # ("quick" or "job", backend arguments, title)


def act_service(r: Req, verb: str) -> Action:
    target = "all" if r.data.get("name") == "all" else r.name()
    return "quick", [f"--{verb}", target], f"{verb.capitalize()} {target}"


def act_keyboard(r: Req) -> Action:
    n, show = r.name(), r.data.get("show")
    if not isinstance(show, bool):
        raise ValueError("Say whether the on-screen keyboard should be on or off.")
    return "quick", ["--keyboard-on" if show else "--keyboard-off", n], f"On-screen keyboard {'on' if show else 'off'} {n}"


def act_animations(r: Req) -> Action:
    n, on = r.name(), r.data.get("on")
    if not isinstance(on, bool):
        raise ValueError("Say whether animations should be on or off.")
    return "quick", ["--animations-on" if on else "--animations-off", n], f"Animations {'on' if on else 'off'} {n}"


def act_autostart(r: Req) -> Action:
    n, on = r.name(), r.data.get("on")
    if not isinstance(on, bool):
        raise ValueError("Say whether the device should start with this Mac.")
    return "quick", ["--autostart-on" if on else "--autostart-off", n], f"Start {n} with this Mac: {'on' if on else 'off'}"


def act_display(r: Req) -> Action:
    n = r.name()
    args = ["--display", n]
    raw_d, raw_s = r.data.get("density"), r.data.get("size")
    if raw_d not in (None, ""):
        if str(raw_d).strip() == "reset":
            args += ["--display-density", "reset"]
        else:
            d = r.opt_int("density", 120, 640, "Display density")
            args += ["--display-density", d or "reset"]
    if raw_s not in (None, ""):
        s = raw_s.strip(" ") if isinstance(raw_s, str) else ""
        if s != "reset":
            m = SIZE_RE.match(s)
            if not m or not (480 <= int(m.group(1)) <= 3840 and 480 <= int(m.group(2)) <= 3840):
                raise ValueError("Display size must be WxH (480-3840 each) or reset.")
        args += ["--display-size", s]
    if len(args) == 2:
        raise ValueError("Choose a UI scale (DPI) or resolution to apply.")
    return "quick", args, f"Display {n}"


def asked_extension(r: Req) -> tuple[str, str]:
    """(ID, update URL or nothing) from a Web Store link, an ID, or ID;update URL."""
    raw, url = str(r.data.get("extension") or "").strip(), str(r.data.get("url") or "").strip()
    if re.match(r"[a-p]{32};", raw):   # "ID;update URL", as in Chrome's own policy
        raw, url = raw.split(";", 1)
    m = EXTENSION_RE.match(raw)
    if not m:
        raise ValueError("Paste the extension's Chrome Web Store link, its 32-letter ID, or ID;update URL.")
    if url and not UPDATE_URL_RE.match(url):
        raise ValueError("The update URL has to start with https:// and can't have spaces, quotes or semicolons.")
    return m.group(1), url


def save_as(r: Req) -> list[str]:
    """--save-as, when it should also go into the user's own list."""
    label = str(r.data.get("save_as") or "").strip()
    if label and not LABEL_RE.match(label):
        raise ValueError("Use a name of up to 40 characters.")
    return [f"--save-as={label}"] if label else []   # one argument, so a name can't pass for an option


def act_forget_extension(r: Req) -> Action:
    m = EXTENSION_RE.match(str(r.data.get("extension") or ""))
    if not m:
        raise ValueError("Choose an extension.")
    return "quick", ["--forget-extension", m.group(1)], "Forget a saved extension"


def act_book_extension(r: Req) -> Action:
    n, (ext, url) = r.name(), asked_extension(r)
    return "job", ["--install-extension", n, "--extension-id", ext] + (["--update-url", url] if url else []) + save_as(r), f"Add extension to {n}"


def act_remove_extension(r: Req) -> Action:
    n, m = r.name(), EXTENSION_RE.match(str(r.data.get("extension") or ""))
    if not m:
        raise ValueError("Choose an extension.")
    return "job", ["--remove-extension", n, "--extension-id", m.group(1)], f"Remove extension from {n}"


def act_extension(r: Req) -> Action:
    n, (ext, url) = r.name(), asked_extension(r)
    if r.data.get("lock"):
        return "job", ["--lock-extension", n, "--extension-id", ext] + (["--update-url", url] if url else []) + save_as(r), f"Lock extension on {n}"
    if url and url != STORE_UPDATES:
        raise ValueError("An extension from another update URL can only be installed locked.")
    return "job", ["--install-extension", n, "--extension-id", ext] + save_as(r), f"Install extension on {n}"


def act_unlock_extension(r: Req) -> Action:
    n, m = r.name(), EXTENSION_RE.match(str(r.data.get("extension") or ""))
    if not m:
        raise ValueError("Choose an extension.")
    return "job", ["--unlock-extension", n, "--extension-id", m.group(1)], f"Unlock extension on {n}"


def act_add(r: Req) -> Action:
    kind = r.data.get("type")
    if kind not in ("phone", "tablet", "desktop", "chromebook"):
        raise ValueError("Pick phone, tablet, desktop or chromebook.")
    new_name = r.opt_name()
    args = ["--device", kind] + (["--name", new_name] if new_name else []) + r.device_options()
    if kind != "chromebook" and (version := r.opt_version()):
        args += ["--android", version]
    if r.data.get("profile") in NET_PROFILES[1:]:
        args += ["--net-profile", r.data["profile"]]
    return "job", args, f"Add {kind} {new_name or ''}".strip()


def act_change(r: Req) -> Action:
    n = r.name()
    return "job", ["--name", n] + r.device_options(), f"Change {n}"


def act_reset(r: Req) -> Action:
    n = r.name()
    r.confirmed(n, "Type the device's name to confirm.")
    size, android = r.opt_int("size", 2, 512, "Storage"), r.opt_switch("android_apps", "Android apps")
    return "job", ["--reset", n, "--yes"] + (["--data-size", size] if size else []) + (["--android-apps", android] if android else []), f"Factory reset {n}"


def act_open_app(r: Req) -> Action:
    n, package = r.name(), str(r.data.get("package") or "")
    if not PACKAGE_RE.match(package):
        raise ValueError("Choose an app from the list.")
    return "quick", ["--open-app", n, "--package", package], f"Open {package} on {n}"


def act_remove(r: Req) -> Action:
    n = r.name()
    args = ["--remove", n]
    if r.data.get("purge"):
        r.confirmed(n, "Type the device's name to confirm deleting its data.")
        args += ["--purge", "--yes"]
    return "job", args, f"Remove {n}"


def act_profile(r: Req) -> Action:
    n, p = r.name(), r.data.get("profile")
    if p not in NET_PROFILES:
        raise ValueError("Pick one of the network profiles.")
    return "quick", ["--set-profile", n, "--net-profile", p], f"Network profile {p} on {n}"


def act_upgrade(r: Req) -> Action:
    n, version = r.name(), r.opt_version()
    return "job", ["--upgrade", n] + (["--android", version] if version else []), f"Upgrade Android on {n}"


def act_snapshot(r: Req) -> Action:
    n, snap = r.name(), r.opt_other_name("snapshot")
    return "job", ["--snapshot", n] + (["--snapshot-name", snap] if snap else []), f"Snapshot {n}"


def existing_snapshot(r: Req) -> str:
    snap = r.opt_other_name("snapshot")
    if not snap:
        raise ValueError("Choose a snapshot.")
    return snap


def act_restore(r: Req) -> Action:
    n, snap = r.name(), existing_snapshot(r)
    r.confirmed(n, "Type the device's name to confirm.")
    return "job", ["--restore", n, "--snapshot-name", snap, "--yes"], f"Restore {n} to {snap}"


def act_delete_snapshot(r: Req) -> Action:
    n, snap = r.name(), existing_snapshot(r)
    return "job", ["--delete-snapshot", n, "--snapshot-name", snap, "--yes"], f"Delete snapshot {snap} of {n}"


def act_clone(r: Req) -> Action:
    n, new = r.name(), r.opt_other_name("new_name")
    return "job", ["--clone", n] + (["--new-name", new] if new else []), f"Clone {n}"


def act_rename(r: Req) -> Action:
    n, new = r.name(), r.opt_other_name("new_name")
    if not new:
        raise ValueError("Type the new name.")
    return "job", ["--rename", n, "--new-name", new], f"Rename {n} to {new}"


def act_settings(r: Req) -> Action:
    tz = str(r.data.get("tz") or "").strip()
    if not TZ_RE.match(tz):
        raise ValueError("That isn't a time zone name (for example America/New_York).")
    args, windows = ["--tz", tz], r.data.get("windows")
    if windows not in (None, ""):
        if windows not in WINDOWS:
            raise ValueError("Pick how device windows start.")
        args += ["--windows", windows]
    if (dns := r.data.get("dns")) not in (None, ""):
        if dns not in DNS_MODES:
            raise ValueError("Pick which DNS servers devices use.")
        args += ["--dns", dns]
    if (notify := r.data.get("notify")) not in (None, ""):
        if notify not in ("on", "off"):
            raise ValueError("Notifications are on or off.")
        args += ["--notify", notify]
    return "job", args + (["--restart", "all"] if r.data.get("restart") else []), "Save settings"


def act_dns(r: Req) -> Action:
    if (dns := r.data.get("dns")) not in DNS_MODES:
        raise ValueError("Pick which DNS servers devices use.")
    return "quick", ["--dns", dns], f"Force internal DNS: {'on' if dns == 'network' else 'off'}"


def act_login(r: Req) -> Action:
    on = r.data.get("on")
    if not isinstance(on, bool):
        raise ValueError("Pick on or off.")
    return "quick", ["--login", "on" if on else "off"], f"Start the manager at login: {'on' if on else 'off'}"


def act_shortcut(r: Req) -> Action:
    on = r.data.get("on")
    if not isinstance(on, bool):
        raise ValueError("Pick on or off.")
    return "quick", ["--shortcut", "on" if on else "off"], f"Shortcut on the Desktop: {'on' if on else 'off'}"


def act_address(r: Req) -> Action:
    ip, port = str(r.data.get("ip") or "").strip(), r.opt_int("port", 1024, 65535, "Port")
    try:
        ip = str(ipaddress.IPv4Address(ip))
    except ValueError:
        raise ValueError("Pick one of this Mac's addresses.") from None
    return "quick", ["--set-address", "--web-ui-ip", ip] + (["--web-ui-port", port] if port else []), "Move the manager"


def act_uninstall(r: Req) -> Action:
    r.confirmed("uninstall", "Type uninstall to confirm.")
    return "job", ["--uninstall", "--yes"], "Uninstall everything"


def act_update_sdk(r: Req) -> Action:
    args = ["--update-sdk"] + (["--restart-devices"] if r.data.get("restart") else [])
    return "job", args, "Update Android SDK"


def act_update_book(r: Req, what: str) -> Action:
    n = r.name()
    return "job", [f"--update-{what}", n], f"Update {'Linux' if what == 'linux' else 'ChromeOS'} on {n}"


ACTIONS = {
    "start": lambda r: act_service(r, "start"),
    "stop": lambda r: act_service(r, "stop"),
    "restart": lambda r: act_service(r, "restart"),
    "keyboard": act_keyboard,
    "animations": act_animations,
    "autostart": act_autostart,
    "display": act_display,
    "rotate": lambda r: ("quick", ["--rotate", r.name()], "Rotate"),
    "extension": act_extension,
    "unlock-extension": act_unlock_extension,
    "book-extension": act_book_extension,
    "remove-extension": act_remove_extension,
    "forget-extension": act_forget_extension,
    "open-app": act_open_app,
    "profile": act_profile,
    "upgrade": act_upgrade,
    "snapshot": act_snapshot,
    "restore": act_restore,
    "delete-snapshot": act_delete_snapshot,
    "clone": act_clone,
    "rename": act_rename,
    "add": act_add,
    "change": act_change,
    "reset": act_reset,
    "remove": act_remove,
    "cleanup": lambda r: ("job", ["--cleanup", "--yes"], "Clean up leftovers"),
    "settings": act_settings,
    "dns": act_dns,
    "uninstall": act_uninstall,
    "update-app": lambda r: ("job", ["--update-app"], "Update manager"),
    "update-sdk": act_update_sdk,
    "update-linux": lambda r: act_update_book(r, "linux"),
    "update-chromeos": lambda r: act_update_book(r, "chromeos"),
}
# What /local may do without a sign-in: settings and troubleshooting. Nothing here deletes data or shows a screen.
# The last two exist only there: from elsewhere, a wrong address would cut you off.
LOCAL_ACTIONS = {k: ACTIONS[k] for k in ("start", "stop", "restart", "keyboard", "animations", "autostart", "display", "profile", "change",
                                         "settings", "update-app", "update-sdk")} | {
    "address": act_address,
    "login": act_login,
    "shortcut": act_shortcut,
    "restart-manager": lambda r: ("quick", ["--restart-manager-soon"], "Restart the manager"),
}


def build_action(data: dict[str, Any], allowed: dict[str, Callable[[Req], Action]] = ACTIONS) -> Action:
    """Validate a request from the page and turn it into backend arguments."""
    handler = allowed.get(str(data.get("action")))
    if handler is None:
        raise ValueError("Unknown action.")
    return handler(Req(data))


# ---------------------------------------------------------------- WebSocket (RFC 6455) relay
def ws_encode(opcode: int, payload: bytes = b"") -> bytes:
    n = len(payload)
    if n < 126:
        header = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return header + payload


class WsParser:
    """Incremental RFC 6455 client-frame parser enforcing size, masking, control, and fragmentation rules."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._frag_op: int | None = None
        self._frag_buf = bytearray()

    def feed(self, chunk: bytes) -> list[tuple[int, bytes]]:
        if chunk:
            self._buf.extend(chunk)
        messages: list[tuple[int, bytes]] = []
        while True:
            frame = self._next_frame()
            if frame is None:
                return messages
            msg = self._handle_frame(*frame)
            if msg is not None:
                messages.append(msg)

    def _next_frame(self) -> tuple[bool, int, bytes] | None:
        buf = self._buf
        if len(buf) < 2:
            return None
        b1, b2 = buf[0], buf[1]
        fin, opcode, masked, n = bool(b1 & 0x80), b1 & 0x0F, bool(b2 & 0x80), b2 & 0x7F
        if not masked:
            raise ConnectionError("unmasked client frame")
        pos = 2
        if n == 126:
            if len(buf) < 4:
                return None
            n, pos = struct.unpack("!H", buf[2:4])[0], 4
        elif n == 127:
            if len(buf) < 10:
                return None
            n, pos = struct.unpack("!Q", buf[2:10])[0], 10
        if opcode >= 0x8:
            if not fin or n > 125:
                raise ConnectionError("invalid control frame")
        elif opcode == 0x0:
            if self._frag_op is None:
                raise ConnectionError("unexpected continuation frame")
        elif opcode in (0x1, 0x2):
            if self._frag_op is not None:
                raise ConnectionError("interleaved data frame")
        else:
            raise ConnectionError("unsupported opcode")
        if n > MAX_WS_MESSAGE or (opcode < 0x8 and len(self._frag_buf) + n > MAX_WS_MESSAGE):
            raise ConnectionError("message too large")
        total = pos + 4 + n
        if len(buf) < total:
            return None
        mask = bytes(buf[pos:pos + 4])
        raw = bytes(buf[pos + 4:total])
        del buf[:total]
        if n == 0:
            return fin, opcode, b""
        full_mask = (mask * (n // 4 + 1))[:n]
        data = (int.from_bytes(raw, "little") ^ int.from_bytes(full_mask, "little")).to_bytes(n, "little")
        return fin, opcode, data

    def _handle_frame(self, fin: bool, opcode: int, data: bytes) -> tuple[int, bytes] | None:
        if opcode >= 0x8:
            return opcode, data
        if self._frag_op is None:
            if fin:
                return opcode, data
            self._frag_op = opcode
            self._frag_buf.extend(data)
            return None
        self._frag_buf.extend(data)
        if not fin:
            return None
        msg = (self._frag_op, bytes(self._frag_buf))
        self._frag_op = None
        self._frag_buf.clear()
        return msg


def _sync_reg(sel: selectors.BaseSelector, sock: socket.socket, tag: str, cur: int, want: int) -> int:
    if want == cur:
        return cur
    if cur and want:
        sel.modify(sock, want, tag)
    elif want:
        sel.register(sock, want, tag)
    else:
        sel.unregister(sock)
    return want


class _WsRelay:
    """Single-threaded non-blocking selector loop bridging a WebSocket client and a raw upstream socket."""

    def __init__(self, client: socket.socket, upstream: socket.socket, allowed: Callable[[], bool]) -> None:
        self.allowed = allowed          # asked every SESSION_CHECK seconds: signing out also ends open device connections
        self.next_check = time.monotonic() + SESSION_CHECK
        self.client = client
        self.upstream = upstream
        self.parser = WsParser()
        self.to_client = bytearray()
        self.to_upstream = bytearray()
        self.client_r_ev = selectors.EVENT_READ
        self.client_w_ev = 0
        self.closing = False
        self.client_dead = False
        self.upstream_dead = False
        self.close_deadline = 0.0

    def _client_pending(self) -> int:
        pending_fn = getattr(self.client, "pending", None)
        return int(pending_fn()) if callable(pending_fn) else 0

    def queue_client(self, data: bytes) -> None:
        if self.client_dead:
            return
        if len(self.to_client) + len(data) > MAX_WS_BUFFER:
            raise ConnectionError("client write buffer overflow")
        self.to_client.extend(data)
        if not self.client_w_ev:
            self.client_w_ev = selectors.EVENT_WRITE

    def queue_upstream(self, data: bytes) -> None:
        if self.upstream_dead:
            return
        if len(self.to_upstream) + len(data) > MAX_WS_BUFFER:
            raise ConnectionError("upstream write buffer overflow")
        self.to_upstream.extend(data)

    def start_close(self, code: int | None = None) -> None:
        if self.closing:
            return
        self.closing = True
        self.close_deadline = time.monotonic() + 1.0
        if code is not None and not self.client_dead:
            try:
                self.queue_client(ws_encode(0x8, struct.pack("!H", code)))
            except ConnectionError:
                self.to_client.clear()
                self.client_dead = True

    def process_client(self, chunk: bytes) -> None:
        for opcode, payload in self.parser.feed(chunk):
            if opcode == 0x8:
                self.start_close(1000)
                return
            if opcode == 0x9:
                self.queue_client(ws_encode(0xA, payload))
            elif opcode in (0x1, 0x2):
                self.queue_upstream(payload)

    def read_client(self) -> None:
        while not self.closing and not self.client_dead and len(self.to_upstream) < MAX_WS_BUFFER // 2:
            try:
                chunk = self.client.recv(65536)
            except ssl.SSLWantReadError:
                self.client_r_ev = selectors.EVENT_READ
                return
            except ssl.SSLWantWriteError:
                self.client_r_ev = selectors.EVENT_WRITE
                return
            except BlockingIOError:
                self.client_r_ev = selectors.EVENT_READ
                return
            if not chunk:
                self.client_dead = True
                self.to_client.clear()
                self.start_close()
                return
            self.client_r_ev = selectors.EVENT_READ
            self.process_client(chunk)
            if not self._client_pending():
                return

    def flush_client(self) -> None:
        while self.to_client and not self.client_dead:
            try:
                sent = self.client.send(self.to_client)
            except ssl.SSLWantWriteError:
                self.client_w_ev = selectors.EVENT_WRITE
                return
            except ssl.SSLWantReadError:
                self.client_w_ev = selectors.EVENT_READ
                return
            except BlockingIOError:
                self.client_w_ev = selectors.EVENT_WRITE
                return
            if sent <= 0:
                self.client_dead = True
                self.to_client.clear()
                self.start_close()
                return
            del self.to_client[:sent]
        self.client_w_ev = 0

    def read_upstream(self) -> None:
        if self.closing or self.upstream_dead or len(self.to_client) >= MAX_WS_BUFFER // 2:
            return
        try:
            chunk = self.upstream.recv(65536)
        except BlockingIOError:
            return
        if not chunk:
            self.upstream_dead = True
            self.to_upstream.clear()
            self.start_close(1000)
            return
        self.queue_client(ws_encode(0x2, chunk))

    def flush_upstream(self) -> None:
        while self.to_upstream and not self.upstream_dead:
            try:
                sent = self.upstream.send(self.to_upstream)
            except BlockingIOError:
                return
            if sent <= 0:
                self.upstream_dead = True
                self.to_upstream.clear()
                self.start_close(1000)
                return
            del self.to_upstream[:sent]

    def _desired_events(self) -> tuple[int, int]:
        c_ev = 0
        if not self.closing and not self.client_dead and len(self.to_upstream) < MAX_WS_BUFFER // 2:
            c_ev |= self.client_r_ev
        if self.to_client and not self.client_dead:
            c_ev |= self.client_w_ev or selectors.EVENT_WRITE
        u_ev = 0
        if not self.closing and not self.upstream_dead and len(self.to_client) < MAX_WS_BUFFER // 2:
            u_ev |= selectors.EVENT_READ
        if self.to_upstream and not self.upstream_dead:
            u_ev |= selectors.EVENT_WRITE
        return c_ev, u_ev

    def _dispatch(self, tag: str, mask: int) -> None:
        if tag == "client":
            if self.to_client and not self.client_dead and (mask & (self.client_w_ev or selectors.EVENT_WRITE)):
                self.flush_client()
            if not self.closing and not self.client_dead and (mask & self.client_r_ev):
                self.read_client()
        else:
            if self.to_upstream and not self.upstream_dead and (mask & selectors.EVENT_WRITE):
                self.flush_upstream()
            if not self.closing and not self.upstream_dead and (mask & selectors.EVENT_READ):
                self.read_upstream()

    def run(self, initial_client_bytes: bytes = b"") -> None:
        self.client.setblocking(False)
        self.upstream.setblocking(False)
        with selectors.DefaultSelector() as sel:
            c_reg, u_reg = 0, 0
            if initial_client_bytes:
                self.process_client(initial_client_bytes)
            while True:
                if self._client_pending() and not self.closing and not self.client_dead and len(self.to_upstream) < MAX_WS_BUFFER // 2:
                    self.read_client()
                if self.closing and not self.to_client and not self.to_upstream:
                    break
                c_ev, u_ev = self._desired_events()
                if c_ev == 0 and u_ev == 0:
                    break
                c_reg = _sync_reg(sel, self.client, "client", c_reg, c_ev)
                u_reg = _sync_reg(sel, self.upstream, "upstream", u_reg, u_ev)
                if not self.closing and time.monotonic() >= self.next_check:
                    self.next_check = time.monotonic() + SESSION_CHECK
                    if not self.allowed():
                        self.start_close(1008)
                        continue
                timeout = SESSION_CHECK
                if self.closing:
                    timeout = self.close_deadline - time.monotonic()
                    if timeout <= 0:
                        break
                for key, mask in sel.select(timeout):
                    self._dispatch(str(key.data), mask)


def drain_rfile(rfile: Any, sock: socket.socket) -> bytes:
    """Drain bytes already buffered in rfile without blocking on sock."""
    sock.setblocking(False)
    read1 = getattr(rfile, "read1", None)
    if not callable(read1):
        return b""
    try:
        chunk = read1(65536)
    except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError, OSError):
        return b""
    return bytes(chunk) if chunk else b""


def relay(client: socket.socket, upstream: socket.socket, allowed: Callable[[], bool], initial_client_bytes: bytes = b"") -> None:
    """Pumps bytes both ways using a single-threaded non-blocking selector until either side closes."""
    try:
        _WsRelay(client, upstream, allowed).run(initial_client_bytes)
    except (OSError, ConnectionError):
        pass
    finally:
        try:
            client.settimeout(5)
        except OSError:
            pass
        try:
            upstream.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        upstream.close()


# ---------------------------------------------------------------- HTTP
CSP_APP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
           "connect-src 'self'; worker-src 'self' blob:; base-uri 'none'; "
           "form-action 'self'; frame-ancestors 'none'")
STATIC = {"/app.js": "app.js", "/viewer.js": "viewer.js", "/chromebook.js": "chromebook.js"}
PUBLIC = {"/app.css": ("app.css", "text/css"), "/common.js": ("common.js", "text/javascript"), "/local.js": ("local.js", "text/javascript"),
          "/lock.js": ("lock.js", "text/javascript"), "/art.svg": ("art.svg", "image/svg+xml"),
          "/font.woff2": ("font/google-sans-flex.woff2", "font/woff2")}   # hold nothing private
ROBOT_CREDIT = ("The Android robot is reproduced or modified from work created and shared by Google and u"
                "sed according to terms described in the Creative Commons 3.0 Attribution License.")


class Handler(BaseHTTPRequestHandler):
    server_version = "android-emu-web"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(60)

    def parse_request(self) -> bool:
        """Notes the size of the request's body. Whatever a handler leaves unread must never be taken for the next
        request on this connection: another site could hide one in a request we refuse."""
        self.unread = 0
        if not super().parse_request():
            return False
        lengths = self.headers.get_all("Content-Length") or []
        n = lengths[0].strip() if lengths else "0"
        if "Transfer-Encoding" in self.headers or len(lengths) > 1 or not (n.isascii() and n.isdigit()):
            self.close_connection = True
            self.send(400, {"error": "Bad request"})
            return False
        self.unread = int(n)
        return True

    def discard_body(self) -> None:
        if self.unread > MAX_BODY:
            self.close_connection = True
        elif self.unread:
            self.rfile.read(self.unread)
        self.unread = 0

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # requests aren't logged; sign-in events are

    # ---- helpers
    def ip(self) -> str:
        return self.client_address[0]

    def cookies(self) -> dict[str, str]:
        out = {}
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k:
                out[k] = v
        return out

    def session(self) -> tuple[str | None, dict[str, Any] | None]:
        token = self.cookies().get(SESSION_COOKIE)
        if not token:
            return None, None
        cur_epoch = load_auth().get("epoch", 0)
        with lock:
            s = sessions.get(token)
            if s and s["exp"] > time.time() and s.get("epoch") == cur_epoch:
                return token, s
            sessions.pop(token, None)
        return None, None

    def full_session(self) -> str | None:
        token, s = self.session()
        return token if s and s["full"] else None

    def is_local(self) -> bool:
        """A browser on this Mac, at the manager's loopback address, and not another website that points its own name
        there (DNS rebinding)."""
        here = self.connection.getsockname()[0] == "127.0.0.1" and self.ip() == "127.0.0.1"
        return here and self.headers.get("Host", "") in (f"127.0.0.1:{BIND_PORT}", f"localhost:{BIND_PORT}")

    def same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin is not None:
            return bool(host) and origin == f"https://{host}"
        return self.headers.get("Sec-Fetch-Site") == "same-origin"

    def send(self, code: int, body: Any = b"", ctype: str = "application/json",
             headers: list[tuple[str, str]] | None = None) -> None:
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.discard_body()
        self.send_response(code)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", ctype if ";" in ctype or ctype.startswith(("image/", "font/", "application/octet")) else ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # same-origin, not no-referrer: browsers send "Origin: null" on form posts under no-referrer
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP_APP)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, to: str, headers: list[tuple[str, str]] | None = None) -> None:
        self.send(303, b"", "text/plain", [("Location", to)] + (headers or []))

    def read_body(self, limit: int = MAX_BODY) -> bytes:
        n = self.unread
        if n > limit:
            raise ValueError("Request too large.")
        self.unread = 0
        return self.rfile.read(n) if n else b""

    def send_file(self, path: Path, ctype: str) -> None:
        try:
            data = path.read_bytes()
        except OSError:
            return self.send(404, "Not found", "text/plain")
        self.send(200, data, ctype)

    def cookie(self, name: str, value: str, max_age: int) -> tuple[str, str]:
        return ("Set-Cookie", f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; Secure; SameSite=Strict")

    # ---- routing
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if self.headers.get("Upgrade", "").lower() == "websocket":
            return self.websocket(path)
        if path == "/login":
            return self.login_page()
        if path == "/healthz":
            return self.send(200, "ok", "text/plain")
        if path in PUBLIC:
            name, ctype = PUBLIC[path]
            return self.send_file(WEB_DIR / name, ctype)
        if path in ("/local", "/local/"):
            return self.send_file(WEB_DIR / "local.html", "text/html") if self.is_local() else self.not_this_mac()
        if path.startswith("/local/"):
            return self.local_route(self.LOCAL_GET_ROUTES.get(path.removeprefix("/local")))
        if path == "/rescue":
            return self.rescue_page()
        if not self.full_session():
            if path.startswith("/api/"):
                return self.send(401, {"error": "Signed out"})
            return self.redirect("/login")
        route = self.GET_ROUTES.get(path)
        if route is None:
            return self.send(404, {"error": "Not found"})
        return route(self)

    # ---- signed-in GET routes
    def get_app(self) -> None:
        self.send_file(WEB_DIR / "app.html", "text/html")

    def get_static(self) -> None:
        name = STATIC[urlparse(self.path).path]
        self.send_file(WEB_DIR / name, "text/css" if name.endswith(".css") else "text/javascript")

    def get_scrcpy_server(self) -> None:
        self.send_file(SCRCPY_SERVER, "application/octet-stream")

    # ---- this Mac only, no sign-in
    def not_this_mac(self) -> None:
        self.plain_page("This Mac only", f"""<p>This page opens only in a browser on the Mac that runs the devices, at
<code>https://127.0.0.1:{BIND_PORT}/local</code></p><p><a href="/">Go to the devices</a></p>""", 403)

    def local_route(self, route: Any) -> None:
        if not self.is_local():
            return self.send(403, {"error": "Only on the Mac itself."})
        if route is None:
            return self.send(404, {"error": "Not found"})
        if stuck := unguarded_devices():
            return self.send(409, {"error": f"{', '.join(stuck)} started before this page existed. Until it restarts, an app in it could use this page too, so the page stays closed.",
                                   "unguarded": stuck})
        return route(self)

    def post_local_unlock(self) -> None:
        """Restarts the devices that keep /local shut. The one thing allowed while it is: it takes no input, and an app
        in such a device could only restart its own device with it."""
        if not self.is_local():
            return self.send(403, {"error": "Only on the Mac itself."})
        for name in unguarded_devices():
            code, out, err = setup(["--restart", name], timeout=120)
            if code != 0:
                return self.send(502, {"error": (err or out).strip() or f"exit {code}"})
        with lock:
            status_cache["t"] = 0
        return self.send(200, {"ok": True})

    def post_local_action(self) -> None:
        self.post_action(LOCAL_ACTIONS)

    def get_status(self) -> None:
        data, err = get_status()
        if data is None:
            return self.send(502, {"error": err})
        data = dict(data)   # the cached copy is shared with other requests
        with lock:
            data["job"] = {k: job[k] for k in ("id", "title", "running", "code", "started", "ended")}
        data["manager"] = {"version": VERSION, "repo": REPO_URL}
        data["updates"] = updates_summary()
        data["local"] = self.is_local()
        if not self.path.startswith("/local/"):
            data["rescue_log"] = load_auth().get("rescue_log", [])
        return self.send(200, data)

    def get_job(self) -> None:
        with lock:
            snapshot = dict(job)
        self.send(200, snapshot)

    def get_logs(self) -> None:
        q = parse_qs(urlparse(self.path).query)
        n = (q.get("name") or [""])[0]
        lines = (q.get("lines") or ["200"])[0]
        if not NAME_RE.match(n) or not lines.isascii() or not lines.isdigit() or not 1 <= int(lines) <= 2000:
            return self.send(400, {"error": "Bad request"})
        code, out, err = setup(["--logs", n, "--lines", lines], timeout=30)
        return self.send(200 if code == 0 else 502, {"output": out if code == 0 else (err or out)})

    def get_extensions(self) -> None:
        n = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
        if not NAME_RE.match(n):
            return self.send(400, {"error": "Bad request"})
        code, out, err = setup(["--extensions", n, "--json"], timeout=60)
        return self.send(200 if code == 0 else 502, json.loads(out) if code == 0 else {"error": (err or out).strip()})

    def get_android_apps(self) -> None:
        n = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
        if not NAME_RE.match(n):
            return self.send(400, {"error": "Bad request"})
        code, out, err = setup(["--apps", n, "--json"], timeout=120)
        return self.send(200 if code == 0 else 502, json.loads(out) if code == 0 else {"error": (err or out).strip().removeprefix("Error: ")})

    def get_saved_extensions(self) -> None:
        code, out, err = setup(["--saved-extensions", "--json"])
        self.send(200 if code == 0 else 502, json.loads(out) if code == 0 else {"error": (err or out).strip()})

    def get_versions(self) -> None:
        code, out, err = setup(["--android-versions", "--json"], timeout=90)
        self.send(200 if code == 0 else 502, json.loads(out) if code == 0 else {"error": (err or out).strip()})

    def get_diagnostics(self) -> None:
        code, out, err = setup(["--diagnostics"], timeout=90)
        self.send(200 if code == 0 else 502, {"output": out if code == 0 else (err or out)})

    def get_account(self) -> None:
        self.send(200, account_summary(load_auth()))

    def get_updates(self) -> None:
        with updates_lock:
            if updates_state["data"] is None:
                updates_state["data"] = load_updates_file()
            snapshot = {"data": updates_state["data"], "checking": updates_state["checking"], "error": updates_state["error"]}
        self.send(200, snapshot)

    GET_ROUTES: dict[str, Any] = {
        "/": get_app, "/app.js": get_static, "/viewer.js": get_static, "/chromebook.js": get_static, "/scrcpy-server": get_scrcpy_server,
        "/api/status": get_status, "/api/job": get_job, "/api/logs": get_logs,
        "/api/versions": get_versions, "/api/extensions": get_extensions, "/api/android-apps": get_android_apps, "/api/saved-extensions": get_saved_extensions, "/api/diagnostics": get_diagnostics, "/api/account": get_account, "/api/updates": get_updates,
    }
    LOCAL_GET_ROUTES: dict[str, Any] = {
        "/api/status": get_status, "/api/job": get_job, "/api/logs": get_logs, "/api/diagnostics": get_diagnostics, "/api/updates": get_updates,
    }

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if not self.same_origin():
            return self.send(403, {"error": "Cross-origin request refused"})
        try:
            return self._dispatch_post(path)
        except ValueError as e:
            return self.send(400, {"error": str(e)})

    def _dispatch_post(self, path: str) -> None:
        if path == "/login":
            return self.login_password()
        if path == "/login/2fa":
            return self.login_totp()
        if path == "/setup":
            return self.setup_submit()
        if path == "/logout":
            return self.post_logout()
        if path == "/rescue":
            return self.rescue_submit()
        local = path.startswith("/local/")
        if not local and not self.full_session():
            return self.refuse_apk(401, "Signed out") if path == "/api/apk" else self.send(401, {"error": "Signed out"})
        if path == "/api/apk":
            return self.post_apk()
        if self.headers.get("X-Requested-With") != "aemu" or "application/json" not in self.headers.get("Content-Type", ""):
            return self.send(403, {"error": "Refused"})
        if path == "/local/api/unlock":
            return self.post_local_unlock()
        if local:
            return self.local_route({"/local/api/action": Handler.post_local_action,
                                     "/local/api/updates/check": Handler.post_updates_check}.get(path))
        if path == "/api/action":
            return self.post_action()
        if path == "/api/rescue-seen":
            return self.post_rescue_seen()
        if path == "/api/updates/check":
            return self.post_updates_check()
        if path == "/api/account":
            return self.account_change()
        if path == "/api/devices/revoke":
            return self.post_devices_revoke()
        return self.send(404, {"error": "Not found"})

    def post_logout(self) -> None:
        token = self.cookies().get(SESSION_COOKIE, "")
        with lock:
            sessions.pop(token, None)
        self.redirect("/login", [self.cookie(SESSION_COOKIE, "", 0)])

    def post_action(self, allowed: dict[str, Callable[[Req], Action]] = ACTIONS) -> None:
        body = json.loads(self.read_body() or b"{}")
        if not isinstance(body, dict):
            raise ValueError("Bad request.")
        kind, args, title = build_action(body, allowed)
        if kind == "quick":
            code, out, err = setup(args, timeout=120)
            with lock:
                status_cache["t"] = 0
            if code != 0:
                return self.send(502, {"error": (err or out).strip() or f"exit {code}"})
            return self.send(200, {"ok": True, "output": out})
        if not start_job(title, args):
            return self.send(409, {"error": "Another job is still running. Wait for it to finish."})
        return self.send(202, {"ok": True, "job": True})

    def post_apk(self) -> None:
        """An app for a Chromebook's Android: the body is its APK files, one after another. It goes straight through to
        Android's installer in the VM, a piece at a time: nothing of it is stored on the Mac."""
        if self.headers.get("X-Requested-With") != "aemu" or self.headers.get("Content-Type") != "application/octet-stream":
            return self.send(403, {"error": "Refused"})
        q = parse_qs(urlparse(self.path).query)
        n, sizes = (q.get("name") or [""])[0], (q.get("sizes") or [""])[0]
        if not NAME_RE.match(n) or not APK_SIZES_RE.match(sizes) or sum(int(x) for x in sizes.split(",")) != self.unread:
            return self.send(400, {"error": "Bad request"})
        if self.unread > MAX_APK:
            return self.refuse_apk(413, "That app is too large.")
        with lock:
            busy = n in apk_busy
            apk_busy.add(n)
        if busy:
            return self.refuse_apk(409, "Another app is being installed there. Wait for it to finish.")
        try:
            code, said = self.pass_on([SETUP, "--install-apk", n, "--apk-sizes", sizes])
        finally:
            with lock:
                apk_busy.discard(n)
        if code is None:   # the browser broke off: nobody is listening any more
            self.close_connection = True
            return None
        return self.send(200, {"ok": True}) if code == 0 else self.refuse_apk(502, said.removeprefix("Error: ") or f"exit {code}")

    def refuse_apk(self, code: int, error: str) -> None:
        """Answers before all of the app has arrived. A browser that is still sending only sees the answer if some more is read."""
        left, self.unread, self.close_connection = self.unread, 0, True
        self.send(code, {"error": error})
        end = time.monotonic() + 2
        with contextlib.suppress(OSError):
            while left > 0 and (rest := end - time.monotonic()) > 0:
                self.connection.settimeout(rest)
                part = self.rfile.read1(min(65536, left))
                if not part:
                    break
                left -= len(part)

    def pass_on(self, cmd: list[str]) -> tuple[int | None, str]:
        """Runs cmd with the request's body as its input. Its answer, or None if the browser broke off before the end:
        then cmd is stopped."""
        with tempfile.TemporaryFile() as answer:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=answer, stderr=subprocess.STDOUT, start_new_session=True)
            assert p.stdin is not None

            def end() -> None:   # with the programs it started. Breaks its pipe too, which may be what this waits for
                with contextlib.suppress(OSError):
                    os.killpg(p.pid, signal.SIGKILL)
            late = threading.Timer(APK_TIME, end)
            late.start()
            try:
                gone = not self.feed(p.stdin)
                with contextlib.suppress(OSError):
                    p.stdin.close()   # an app that broke off: Android is told, and gets a moment to forget it
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(timeout=5 if gone else None)   # with all of it, Android goes on, whether or not the browser stays
            finally:
                late.cancel()
                if p.poll() is None:
                    end()
                p.wait()
            if gone:
                return None, ""
            if p.returncode == -signal.SIGKILL:
                return 124, "Android didn't finish installing it in time."
            answer.seek(0)
            return p.returncode, clean(answer.read(65536).decode(errors="replace")).strip()

    def feed(self, pipe: IO[bytes]) -> bool:
        """The request's body into the pipe, until its reader has had enough. False if the browser broke off."""
        while self.unread:
            try:
                part = self.rfile.read1(min(65536, self.unread))
            except OSError:
                return False
            if not part:
                return False
            self.unread -= len(part)
            try:
                pipe.write(part)
                pipe.flush()
            except OSError:
                return True
        return True

    def post_updates_check(self) -> None:
        data, err, is_busy = run_update_check()
        if is_busy:
            return self.send(409, {"error": "An update check is already running."})
        if err and data is None:
            return self.send(502, {"error": err})
        self.send(200, {"data": data, "checking": False, "error": err})

    def post_devices_revoke(self) -> None:
        with auth_lock:
            auth = load_auth()
            auth["devices"] = []
            auth["epoch"] = auth.get("epoch", 0) + 1
            new_epoch = int(auth["epoch"])
            save_auth(auth)
        self.keep_only_this_session(new_epoch)
        log(f"[auth] all trusted devices revoked from {self.ip()}")
        self.send(200, {"ok": True})

    # ---- sign-in
    def locked_out(self) -> bool:
        now = time.time()
        with lock:
            if len(failures) > 1000:   # forget old entries so the map can't grow without bound
                for ip in [ip for ip, ts in failures.items() if not ts or now - ts[-1] >= LOCK_WINDOW]:
                    failures.pop(ip, None)
            recent = [t for t in failures.get(self.ip(), []) if now - t < LOCK_WINDOW]
            failures[self.ip()] = recent
            global_failures[:] = [t for t in global_failures if now - t < LOCK_WINDOW]
            return len(recent) >= LOCK_PER_IP or len(global_failures) >= LOCK_GLOBAL

    def failed(self, what: str) -> None:
        now = time.time()
        with lock:
            failures.setdefault(self.ip(), []).append(now)
            global_failures.append(now)
        log(f"[auth] failed {what} from {self.ip()}")

    def plain_page(self, title: str, inner: str, code: int = 200) -> None:
        """Sign-in style page; inner is trusted markup built here (no user input in it)."""
        links = ""
        if REPO_URL:
            links = (f'<p class="login-links"><a href="{REPO_URL}">Repo</a> · '
                     f'<a href="{REPO_URL}/releases/tag/v{VERSION}">Release notes v{VERSION}</a></p>')
        html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Android emulators</title><link rel="stylesheet" href="/app.css"><script src="/lock.js" defer></script></head>
<body class="lock"><svg class="shapes" aria-hidden="true"><use href="/art.svg#lock-shapes"/></svg><svg class="lock-robot" aria-hidden="true"><use href="/art.svg#robot-big"/></svg>
<main class="lock-side"><div aria-hidden="true"><div class="clock"><span id="clock-h"></span><span id="clock-m"></span></div><p class="clock-day" id="clock-day"></p></div>
<div class="lock-card"><h1>{title}</h1>{inner}</div>{links}<p class="credit">{ROBOT_CREDIT}</p></main></body></html>"""
        self.send(code, html, "text/html")

    def setup_form(self, error: str = "") -> None:
        err = f'<p class="login-error" role="alert">{error}</p>' if error else ""
        now = ((get_status()[0] or {}).get("webui") or {})   # not new after a sign-in reset
        login = "" if now.get("login") is False else " checked"
        self.plain_page("Choose a password", f"""<form method="post" action="/setup" class="login-form">
<p>It protects your devices on the network. You can turn on 2FA right after, under Account.</p>
<label for="password">New password (at least 12 characters)</label>
<input id="password" name="password" type="password" autocomplete="new-password" minlength="12" required autofocus>
<label for="confirm">Again</label>
<input id="confirm" name="confirm" type="password" autocomplete="new-password" minlength="12" required>
<input type="hidden" name="choices" value="1">
<label class="check"><input type="checkbox" name="login" value="1"{login}> Start when I log in to the Mac</label>
<label class="check"><input type="checkbox" name="desktop" value="1" checked> Put a shortcut on the Mac's Desktop</label>
<p class="small muted">The shortcut starts it if needed, and opens settings and troubleshooting. You can change both later, on the Mac.</p>
{err}<button class="btn btn-primary" type="submit">Set password</button></form>""")

    def setup_closed(self) -> None:
        self.plain_page("Setup is closed", """<p>Setup is closed: a password is already set, or the time to choose one has passed.</p>
<p class="small muted">To choose a new one, run this in Terminal on the Mac:<br>
<code>"$HOME/Library/Application Support/android-emu/bin/aemu" --break-glass</code></p>
<p><a href="/login">Go to sign-in</a></p>""")

    def setup_open(self, auth: dict[str, Any]) -> bool:
        """True while this visitor may choose the first password: only until one is set, in the 24 hours after an
        install or a sign-in reset, from a private address, and at this manager's own address (no DNS rebinding)."""
        if auth.get("password") or auth.get("setup_until", 0) < time.time():
            return False
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        return ipaddress.ip_address(self.ip()).is_private and host in (BIND_IP, "localhost", "127.0.0.1")

    def setup_submit(self) -> None:
        f = self.form()
        pw, wrong = f.get("password", ""), ""
        with auth_lock:
            auth = load_auth()
            if not self.setup_open(auth):
                return self.setup_closed()
            if pw != f.get("confirm", ""):
                wrong = "The two passwords don't match."
            else:
                try:
                    set_password(auth, pw)
                    save_auth(auth)
                except ValueError as e:
                    wrong = str(e)
        if wrong:   # without the lock: the form asks for the state of things first
            return self.setup_form(wrong)
        log(f"[auth] first password set from {self.ip()}")
        if f.get("choices"):
            first_choice("--login", bool(f.get("login")))   # before the page opens, whose first action could get in its way
            # In the background: macOS may ask on the Mac whether the Desktop is allowed.
            threading.Thread(target=first_choice, args=("--shortcut", bool(f.get("desktop"))), daemon=True).start()
        return self.redirect("/", [self.new_session(True)])

    def login_page(self, error: str = "", step: str | None = None) -> None:
        token, s = self.session()
        if step is None:
            step = "2fa" if s and not s["full"] else "password"
        if s and s["full"]:
            return self.redirect("/")
        auth = load_auth()
        if not auth.get("password"):
            return self.setup_form() if self.setup_open(auth) else self.setup_closed()
        err = f'<p class="login-error" role="alert">{error}</p>' if error else ""
        if step == "2fa":
            form = f"""<form method="post" action="/login/2fa" class="login-form">
<label for="code">Code from your authenticator app, or a recovery code</label>
<input id="code" name="code" autocomplete="one-time-code" inputmode="text" required autofocus>
<label class="check"><input type="checkbox" name="trust" value="1"> Trust this browser for 30 days</label>
{err}<button class="btn btn-primary" type="submit">Verify</button></form>"""
        else:
            form = f"""<form method="post" action="/login" class="login-form">
<label for="password">Manager password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
{err}<button class="btn btn-primary" type="submit">Unlock</button></form>"""
        if self.is_local():
            form += '<p class="small"><a href="/local">Settings and troubleshooting</a> (this Mac only, no sign-in)</p>'
        self.plain_page("Enter your code" if step == "2fa" else "Unlock your Android devices", form)

    def form(self) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(self.read_body(4096).decode(errors="replace")).items()}

    def new_session(self, full: bool) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        epoch = load_auth().get("epoch", 0)
        with lock:
            now = time.time()
            for t in [t for t, s in sessions.items() if s["exp"] < now]:
                sessions.pop(t, None)
            sessions[token] = {"exp": now + (SESSION_TTL if full else PENDING_TTL), "full": full, "epoch": epoch}
        return self.cookie(SESSION_COOKIE, token, SESSION_TTL if full else PENDING_TTL)

    def login_password(self) -> None:
        pw = self.form().get("password", "")
        with guess_lock:
            if self.locked_out():
                return self.login_page("Too many failed attempts. Try again in 15 minutes.", "password")
            auth = load_auth()
            ok = bool(auth.get("password")) and check_password(pw, auth["password"])
            if not ok:
                self.failed("password")
        if not ok:
            time.sleep(1)
            return self.login_page("Wrong password.", "password")
        if auth.get("totp", {}).get("enabled"):
            key = load_key()
            device = trust_verify(key, auth, self.cookies().get(TRUST_COOKIE, ""))
            if not device:
                return self.redirect("/login", [self.new_session(False)])
            with auth_lock:
                auth = load_auth()
                for d in auth.get("devices", []):
                    if d["id"] == device:
                        d["last_used"] = int(time.time())
                save_auth(auth)
            log(f"[auth] sign-in from {self.ip()} (trusted device {device[:8]})")
        else:
            log(f"[auth] sign-in from {self.ip()}")
        return self.redirect("/", [self.new_session(True)])

    def login_totp(self) -> None:
        token, s = self.session()
        if not s or s["full"]:
            return self.redirect("/login")
        f = self.form()
        code = re.sub(r"\s", "", f.get("code", ""))
        key = load_key()
        with guess_lock, auth_lock:
            if self.locked_out():
                return self.login_page("Too many failed attempts. Try again in 15 minutes.", "2fa")
            auth = load_auth()
            step = check_totp(key, auth, code)
            used = None
            if step is not None:
                auth["totp"]["last_step"] = step
            else:
                h = recovery_hash(code)
                if h in auth.get("recovery", []):
                    auth["recovery"].remove(h)
                    used = len(auth["recovery"])
            ok = step is not None or used is not None
            headers = []
            if ok and f.get("trust") == "1":
                dev = secrets.token_hex(16)
                auth.setdefault("devices", []).append({
                    "id": dev, "created": int(time.time()), "last_used": int(time.time()),
                    "ip": self.ip(), "agent": self.headers.get("User-Agent", "")[:120]})
                headers.append(self.cookie(TRUST_COOKIE, trust_sign(key, {
                    "id": dev, "exp": int(time.time()) + TRUST_TTL, "epoch": auth.get("epoch", 0)}), TRUST_TTL))
            if ok:
                save_auth(auth)
            else:
                self.failed("2FA code")
        if not ok:
            time.sleep(1)
            return self.login_page("That code didn't work.", "2fa")
        with lock:
            sessions.pop(token or "", None)
        log(f"[auth] sign-in with {'recovery code (' + str(used) + ' left)' if used is not None else '2FA'} from {self.ip()}")
        return self.redirect("/", headers + [self.new_session(True)])

    # ---- break-glass: a forgotten password or a lost 2FA phone, from this Mac's own account
    def rescued(self) -> bool:
        with lock:
            return self.is_local() and rescues.get(self.cookies().get(RESCUE_COOKIE, ""), 0) > time.time()

    def rescue_page(self, message: str = "", error: str = "") -> None:
        if not self.is_local():
            return self.not_this_mac()
        note = f'<p role="status">{message}</p>' if message else ""
        note += f'<p class="login-error" role="alert">{error}</p>' if error else ""
        token = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
        if self.rescued():
            twofa = """<form method="post" action="/rescue" class="login-form"><input type="hidden" name="op" value="2fa-off">
<button class="btn btn-danger" type="submit">Only turn off 2FA</button></form>""" if load_auth().get("totp", {}).get("enabled") else ""
            return self.plain_page("Break-glass access", f"""{note}<p>For 15 minutes you can get back in here. Devices and their data aren't touched.
Everything done here is logged and shown at the next sign-in.</p>
<form method="post" action="/rescue" class="login-form"><input type="hidden" name="op" value="password">
<label for="password">New password (at least 12 characters)</label>
<input id="password" name="password" type="password" autocomplete="new-password" minlength="12" required autofocus>
<label for="confirm">Again</label>
<input id="confirm" name="confirm" type="password" autocomplete="new-password" minlength="12" required>
<label class="check"><input type="checkbox" name="twofa_off" value="1"> Also turn off 2FA (lost phone and recovery codes)</label>
<button class="btn btn-primary" type="submit">Set password</button></form>{twofa}
<form method="post" action="/rescue" class="login-form"><input type="hidden" name="op" value="sign-out">
<button class="btn" type="submit">Sign out every browser</button></form>
<p class="small"><a href="/local">Change the address, read logs, restart things</a> · <a href="/login">Go to sign-in</a></p>""")
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):   # used up by the button, not by a browser that loads links ahead
            return self.plain_page("Break-glass access", f"""<p>This opens emergency access to the manager on this Mac, once.</p>
<form method="post" action="/rescue" class="login-form"><input type="hidden" name="op" value="open">
<input type="hidden" name="token" value="{token}"><button class="btn btn-primary" type="submit" autofocus>Continue</button></form>""")
        return self.plain_page("Break-glass access", f"""{note}<p>Locked out? In Terminal on this Mac, run this. It opens a page that works
once, for 15 minutes:</p><p><code>"$HOME/Library/Application Support/android-emu/bin/aemu" --break-glass</code></p>""")

    def rescue_submit(self) -> None:
        if not self.is_local():
            return self.send(403, {"error": "Only on the Mac itself."})
        f = self.form()
        op = f.get("op", "")
        if op == "open":
            return self.rescue_open(f.get("token", ""))
        if not self.rescued():
            return self.rescue_page(error="That access has ended.")
        with guess_lock, auth_lock:
            auth = load_auth()
            if op == "password":
                if f.get("password", "") != f.get("confirm", ""):
                    return self.rescue_page(error="The two passwords don't match.")
                try:
                    set_password(auth, f.get("password", ""))
                except ValueError as e:
                    return self.rescue_page(error=str(e))
                done = "Password changed"
                if f.get("twofa_off") == "1":
                    totp_disable(auth)
                    done += " and 2FA turned off"
            elif op == "2fa-off":
                totp_disable(auth)
                done = "2FA turned off"
            elif op == "sign-out":
                signed_out_everywhere(auth)
                done = "Every browser signed out"
            else:
                raise ValueError("Unknown request.")
            note_rescue(auth, done)
            save_auth(auth)
        with lock:
            sessions.clear()
            failures.clear()   # whoever was locked out by failed tries can sign in now
            global_failures.clear()
        return self.rescue_page(f"{done}.")

    def rescue_open(self, token: str) -> None:
        with guess_lock, auth_lock:
            if not use_rescue_token(token):
                return self.rescue_page(error="That link has expired or was used already.")
            auth = load_auth()
            note_rescue(auth, "Break-glass access opened")
            save_auth(auth)
        cookie = secrets.token_urlsafe(32)
        with lock:
            rescues.clear()    # one at a time
            rescues[cookie] = time.time() + RESCUE_TTL
        self.redirect("/rescue", [self.cookie(RESCUE_COOKIE, cookie, RESCUE_TTL)])

    def post_rescue_seen(self) -> None:
        with auth_lock:
            auth = load_auth()
            auth.pop("rescue_log", None)
            save_auth(auth)
        self.send(200, {"ok": True})

    # ---- account (Settings → Account in the page)
    def account_change(self) -> None:
        body = json.loads(self.read_body() or b"{}")
        if not isinstance(body, dict):
            raise ValueError("Bad request.")
        op = body.get("op")
        key = load_key()
        with guess_lock, auth_lock:
            if self.locked_out():
                return self.send(429, {"error": "Too many failed attempts. Try again in 15 minutes."})
            auth = load_auth()
            if op != "2fa-confirm" and not check_password(str(body.get("password") or ""), auth.get("password", "")):
                self.failed("password (account change)")
                return self.send(403, {"error": "That isn't the current password."})
            result = self.apply_account_op(op, body, key, auth)
            new_epoch = int(auth.get("epoch", 0))
            save_auth(auth)
        log(f"[auth] account change '{op}' from {self.ip()}")
        if op in ("password", "2fa-confirm", "2fa-disable"):
            self.keep_only_this_session(new_epoch)
        return self.send(200, {"ok": True, **result})

    def apply_account_op(self, op: Any, body: dict[str, Any], key: bytes, auth: dict[str, Any]) -> dict[str, Any]:
        if op == "password":
            new = str(body.get("new") or "")
            if new != str(body.get("confirm") or ""):
                raise ValueError("The two new passwords don't match.")
            set_password(auth, new)
            return {}
        if op == "2fa-begin":
            uri, b32 = totp_begin(key, auth)
            return {"uri": uri, "secret": b32}
        if op == "2fa-confirm":
            return {"codes": totp_confirm(key, auth, str(body.get("code") or ""))}
        if op == "2fa-disable":
            totp_disable(auth)
            return {}
        if op == "recovery-codes":
            if not auth.get("totp", {}).get("enabled"):
                raise ValueError("2FA is off, so there are no recovery codes.")
            return {"codes": new_codes(auth)}
        raise ValueError("Unknown request.")

    def keep_only_this_session(self, epoch: int) -> None:
        """After a password or 2FA change, every other browser has to sign in again."""
        token = self.cookies().get(SESSION_COOKIE, "")
        with lock:
            for t in [t for t in sessions if t != token]:
                sessions.pop(t, None)
            if token in sessions:
                sessions[token]["epoch"] = epoch

    # ---- WebSocket relay
    def websocket(self, path: str) -> None:
        if not self.full_session() or not self.same_origin() or self.headers.get("Origin") is None:
            return self.send(403, {"error": "Refused"})
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key:
            return self.send(400, {"error": "Bad request"})
        name = path.removeprefix("/ws/screen/")
        if path == "/ws/adb":
            target = ADB_SOCKET
        elif name != path and NAME_RE.match(name):
            target = str(RUN_DIR / f"screen-{name}.sock")   # a Chromebook's screen
        else:
            return self.send(404, {"error": "Not found"})
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(target)
        except OSError as e:
            upstream.close()
            return self.send(502, {"error": f"Couldn't reach the devices: {e}"})
        upstream.settimeout(None)
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode(), usedforsecurity=False).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        if "binary" in [p.strip() for p in self.headers.get("Sec-WebSocket-Protocol", "").split(",")]:
            self.send_header("Sec-WebSocket-Protocol", "binary")
        self.end_headers()
        self.wfile.flush()
        initial_client_bytes = drain_rfile(self.rfile, self.connection)
        relay(self.connection, upstream, lambda: self.full_session() is not None, initial_client_bytes)
        self.close_connection = True


class TLSServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, addr: tuple[str, int], handler: type[BaseHTTPRequestHandler], context: ssl.SSLContext) -> None:
        self.context = context
        super().__init__(addr, handler)

    def finish_request(self, request: Any, client_address: Any) -> None:
        try:
            request.settimeout(15)
            if request.recv(1, socket.MSG_PEEK) != b"\x16":   # not TLS: someone typed the address without https://
                return self.to_https(request)
            tls = self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
        except OSError:
            return
        try:
            tls.do_handshake()
            super().finish_request(tls, client_address)
        except ssl.SSLError:
            pass
        finally:
            self.shutdown_request(tls)

    def to_https(self, sock: socket.socket) -> None:
        """Sends a plain-HTTP visitor to the same page over HTTPS, at our own addresses only. Nothing else is served."""
        lines = sock.recv(4096).decode("latin-1").split("\r\n")
        m = re.fullmatch(r"(?:GET|HEAD) (/[!-~]*) HTTP/1\.[01]", lines[0])
        host = next((x[5:].strip().lower() for x in lines[1:] if x.lower().startswith("host:")), "")
        if m and host in [f"{h}:{BIND_PORT}" for h in ("localhost", "127.0.0.1", BIND_IP)]:
            sock.sendall(f"HTTP/1.1 307 Temporary Redirect\r\nLocation: https://{host}{m[1]}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode("latin-1"))


def serve_lan(ctx: ssl.SSLContext) -> None:
    """The LAN address can be missing (Wi-Fi off, another network): keeps trying, while this Mac's own page works."""
    said = False
    while True:
        try:
            srv = TLSServer((BIND_IP, BIND_PORT), Handler, ctx)
        except OSError as e:
            if not said:
                log(f"[web] can't listen on {BIND_IP}:{BIND_PORT} yet ({e.strerror}); trying again every 15 seconds")
            said = True
            time.sleep(15)
            continue
        log(f"[web] also on https://{BIND_IP}:{BIND_PORT}")
        return srv.serve_forever()


def serve() -> None:
    files = (AUTH_FILE, Path(CERT), Path(CERT_KEY), WEB_DIR / "app.html") + (() if KEY_KEYCHAIN else (KEY_FILE,))
    for path in files:
        if not path.exists():
            raise SystemExit(f"Missing {path}: run the installer again.")
    if KEY_KEYCHAIN:
        load_key()   # fail at start, not at the first sign-in, if the keychain item is missing or locked
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(CERT, CERT_KEY)
    srv = TLSServer(("127.0.0.1", BIND_PORT), Handler, ctx)
    if BIND_IP != "127.0.0.1":
        threading.Thread(target=serve_lan, args=(ctx,), daemon=True).start()
    threading.Thread(target=update_checker_loop, daemon=True).start()
    if os.environ.get("WEBUI_KEEP_AWAKE"):   # page open to the LAN: no idle sleep on AC power while we run
        subprocess.Popen(["/usr/bin/caffeinate", "-s", "-w", str(os.getpid())], stdin=subprocess.DEVNULL)
    log(f"[web] android-emu web manager {VERSION} on https://127.0.0.1:{BIND_PORT}")
    srv.serve_forever()


# ---------------------------------------------------------------- account changes
SETUP_TTL = 24 * 3600


def signed_out_everywhere(auth: dict[str, Any]) -> None:
    """Invalidates every trust cookie: used whenever the password or 2FA changes."""
    auth["epoch"] = auth.get("epoch", 0) + 1
    auth["devices"] = []


def set_password(auth: dict[str, Any], pw: str) -> None:
    if len(pw) < 12:
        raise ValueError("The password must be at least 12 characters.")
    if len(pw) > 256:
        raise ValueError("That password is too long.")
    auth["password"] = hash_password(pw)
    auth.pop("setup_until", None)
    signed_out_everywhere(auth)


def totp_begin(key: bytes, auth: dict[str, Any]) -> tuple[str, str]:
    """Starts 2FA setup: returns (otpauth URI, base32 key). Not on until confirmed."""
    secret = secrets.token_bytes(20)
    auth["totp_pending"] = fernet(key).encrypt(secret).decode()
    b32 = base64.b32encode(secret).decode().rstrip("=")
    label = quote("Android emulators")
    return f"otpauth://totp/{label}:admin?secret={b32}&issuer={label}&period=30&digits=6", b32


def new_codes(auth: dict[str, Any]) -> list[str]:
    codes = new_recovery_codes()
    auth["recovery"] = [recovery_hash(c) for c in codes]
    return codes


def totp_confirm(key: bytes, auth: dict[str, Any], code: str) -> list[str]:
    """Turns 2FA on if the code matches the pending key; returns new recovery codes."""
    pending = auth.get("totp_pending")
    if not pending:
        raise ValueError("Start 2FA setup first.")
    step = check_totp(key, {"totp": {"secret_enc": pending}}, re.sub(r"\s", "", code))
    if step is None:
        raise ValueError("That code didn't match. Check the phone's clock and try again.")
    auth["totp"] = {"enabled": True, "secret_enc": pending, "last_step": step}
    auth.pop("totp_pending", None)
    signed_out_everywhere(auth)
    return new_codes(auth)


def totp_disable(auth: dict[str, Any]) -> None:
    auth.pop("totp", None)
    auth.pop("totp_pending", None)
    auth["recovery"] = []
    signed_out_everywhere(auth)


def account_summary(auth: dict[str, Any]) -> dict[str, Any]:
    return {
        "twofa": bool(auth.get("totp", {}).get("enabled")),
        "recovery_left": len(auth.get("recovery", [])),
        "devices": [{"id": d["id"][:8], "created": d["created"], "last_used": d["last_used"], "ip": d["ip"],
                     "agent": d.get("agent", "")} for d in auth.get("devices", [])],
    }


def note_rescue(auth: dict[str, Any], what: str) -> None:
    log(f"[auth] break-glass: {what}")
    auth["rescue_log"] = [*auth.get("rescue_log", []), {"t": int(time.time()), "what": what}][-20:]


def use_rescue_token(token: str) -> bool:
    """True once, for the newest link, within its 15 minutes."""
    try:
        want = json.loads(RESCUE_FILE.read_text(encoding="utf-8"))
        good = time.time() < want["until"] and hmac.compare_digest(want["hash"], hashlib.sha256(token.encode()).hexdigest())
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if good:
        RESCUE_FILE.unlink()   # if this fails the link isn't accepted either
    return good


# ---------------------------------------------------------------- admin (run by aemu.py)
def admin(cmd: str) -> None:
    auth = load_auth()
    if cmd == "status":
        print(f"Password set: {'yes' if auth.get('password') else 'no'}")
    elif cmd == "open-setup":   # clears the password and 2FA: the page lets the next visitor choose (see setup_open)
        auth.pop("password", None)
        totp_disable(auth)
        auth["setup_until"] = int(time.time()) + SETUP_TTL
        save_auth(auth)
    elif cmd == "break-glass":   # prints a one-time token; only its hash is stored
        token = secrets.token_urlsafe(32)
        write_json_atomic(RESCUE_FILE, {"hash": hashlib.sha256(token.encode()).hexdigest(), "until": int(time.time()) + RESCUE_TTL})
        print(token)
    else:
        raise SystemExit(f"Unknown admin command: {cmd}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "admin":
        admin(sys.argv[2])
    else:
        serve()
