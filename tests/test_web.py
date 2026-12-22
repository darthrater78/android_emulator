"""The web manager under attack: runs a real copy on localhost with throwaway sign-in data. Python's standard library
and openssl only."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PW = secrets.token_hex(12)


class Manager(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(dir="/tmp")   # short: Unix socket paths are limited to ~100 characters
        d = Path(cls.tmp.name)
        fake = d / "setup"
        fake.write_text(
            '#!/bin/sh\n'
            'd=$(dirname "$0")\n'
            '[ "$1" = --restart ] && echo "$*" >> "$d/calls"\n'
            '[ "$1" = --check-updates ] && echo "$*" >> "$d/checks"\n'
            'if [ "$1" = --install-apk ]; then\n'
            '  [ "$2" = refuses ] && { echo "Error: Failure [INSTALL_FAILED_OLDER_SDK]"; exit 1; }\n'
            '  if [ "$2" = slow ]; then\n'
            '    touch "$d/slow.ready"\n'
            '    n=$(wc -c)\n'
            '    echo "$*" $n > "$d/apk-slow"\n'
            '    i=0; while [ ! -e "$d/release" ] && [ "$i" -lt 200 ]; do sleep 0.05; i=$((i+1)); done\n'
            '    exit 0\n'
            '  fi\n'
            '  echo "$*" $(wc -c) > "$d/apk"\n'
            '  exit 0\n'
            'fi\n'
            'echo \'{"instances":[]}\'\n',
            encoding="utf-8",
        )
        fake.chmod(0o700)
        (d / "key").write_text(base64.b64encode(secrets.token_bytes(32)).decode(), encoding="utf-8")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=t",
                        "-keyout", str(d / "k.pem"), "-out", str(d / "c.pem")], check=True, capture_output=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.host = f"127.0.0.1:{cls.port}"
        cls.origin = {"Origin": f"https://{cls.host}"}
        cls.sock = str(d / "adb.sock")
        cls.env = {**os.environ, "AEMU_SETUP": str(fake), "WEBUI_DIR": str(ROOT / "src/webui"),
                   "WEBUI_STATE": str(d / "state"), "WEBUI_KEY_FILE": str(d / "key"), "WEBUI_KEY_KEYCHAIN": "", "WEBUI_IP": "127.0.0.1",
                   "WEBUI_PORT": str(cls.port), "WEBUI_CERT": str(d / "c.pem"), "WEBUI_CERT_KEY": str(d / "k.pem"), "ADB_SOCKET": cls.sock}
        cls.srv = [sys.executable, "-I", str(ROOT / "src/webui/server.py")]
        cls.start()

    @classmethod
    def start(cls) -> None:
        """A fresh manager: open for setup, no failed sign-ins on record."""
        subprocess.run([*cls.srv, "admin", "open-setup"], env=cls.env, check=True, capture_output=True)
        cls.has_password = False
        cls.proc = subprocess.Popen(cls.srv, env=cls.env, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("the manager didn't start")

    @classmethod
    def stop(cls) -> None:
        cls.proc.kill()
        cls.proc.wait()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.stop()
        cls.tmp.cleanup()

    def conn(self) -> ssl.SSLSocket:
        s = ssl._create_unverified_context().wrap_socket(socket.create_connection(("127.0.0.1", self.port), timeout=20))
        self.addCleanup(s.close)
        return s

    def send(self, s: ssl.SSLSocket, method: str, path: str, headers: dict[str, str], body: str = "") -> None:
        h = {"Host": self.host, **({"Content-Length": str(len(body))} if body else {}), **headers}
        s.sendall((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n" + body).encode())

    def read(self, s: ssl.SSLSocket, quiet: float = 0.6) -> str:
        data = b""
        s.settimeout(20)
        try:
            while chunk := s.recv(65536):
                data += chunk
                s.settimeout(quiet)
        except (TimeoutError, OSError):
            pass
        return data.decode(errors="replace")

    def ask(self, method: str, path: str, headers: dict[str, str], body: str = "", keep: bool = False) -> str:
        s = self.conn()
        self.send(s, method, path, headers if keep else {"Connection": "close", **headers}, body)
        return self.read(s)

    def sign_in(self) -> dict[str, str]:
        """Sets the password on a fresh manager, signs in on one already set up."""
        path, body = ("/login", f"password={PW}") if self.has_password else ("/setup", f"password={PW}&confirm={PW}")
        r = self.ask("POST", path, self.origin, body)
        type(self).has_password = True
        m = re.search(r"aemu_session=([^;]+)", r)
        self.assertIsNotNone(m, r[:300])
        return {"Cookie": f"aemu_session={m[1]}"}

    def test_refused_body_is_not_the_next_request(self) -> None:
        hidden = "GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n"
        for path, headers in (("/x", {"Origin": "https://evil.example"}), ("/api/action", self.origin)):
            r = self.ask("POST", path, headers, hidden, keep=True)
            self.assertEqual(r.count("HTTP/1.1 "), 1, r)
        for headers in ({"Transfer-Encoding": "chunked"}, {"Content-Length": "-1"}, {"Content-Length": "1e3"}):
            r = self.ask("POST", "/login", {**self.origin, **headers}, "", keep=True)
            self.assertTrue(r.startswith("HTTP/1.1 400"), (headers, r[:80]))
        for raw_te in ("Transfer-Encoding: \r\nTransfer-Encoding: chunked\r\n", "Transfer-Encoding: \r\n"):
            s = self.conn()
            s.sendall((f"POST /login HTTP/1.1\r\nHost: {self.host}\r\nOrigin: https://{self.host}\r\n{raw_te}\r\n").encode())
            r = self.read(s)
            self.assertTrue(r.startswith("HTTP/1.1 400"), (raw_te, r[:80]))
            self.assertIn("Connection: close", r)
        big = self.ask("POST", "/x", {"Origin": "https://evil.example", "Content-Length": "9999999"}, keep=True)
        self.assertIn("Connection: close", big)

    def test_signing_out_ends_device_connections(self) -> None:
        cookie = self.sign_in()
        up = socket.socket(socket.AF_UNIX)
        self.addCleanup(up.close)
        Path(self.sock).unlink(missing_ok=True)
        up.bind(self.sock)
        up.listen()

        def echo() -> None:
            c, _ = up.accept()
            with c:
                while d := c.recv(999):
                    c.sendall(d)
        threading.Thread(target=echo, daemon=True).start()
        ws = self.conn()
        self.send(ws, "GET", "/ws/adb", {**self.origin, **cookie, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "x" * 16})
        self.assertIn(b"101", ws.recv(4096))
        frame = bytes([0x82, 0x82, 0, 0, 0, 0]) + b"hi"
        ws.sendall(frame)
        self.assertEqual(ws.recv(99)[-2:], b"hi")
        self.ask("POST", "/logout", {**self.origin, **cookie}, "a=b")
        time.sleep(4)
        try:
            ws.sendall(frame)
            left = ws.recv(99)
        except OSError:
            left = b""
        self.assertNotIn(b"hi", left)

    def test_a_chromebooks_screen_and_nothing_else(self) -> None:
        cookie, run = self.sign_in(), Path(self.sock).parent
        for name in ("screen-cb.sock", "other.sock"):
            srv = socket.socket(socket.AF_UNIX)
            self.addCleanup(srv.close)
            self.addCleanup((run / name).unlink, missing_ok=True)
            srv.bind(str(run / name))
            srv.listen()
            if name == "screen-cb.sock":
                threading.Thread(target=lambda s=srv: s.accept()[0].sendall(b"RFB 003.008\n"), daemon=True).start()
        up = {**self.origin, **cookie, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "x" * 16}
        for path, want in (("/ws/screen/", 404), ("/ws/screen/../other", 404), ("/ws/screen/%2e%2e%2fother", 404), ("/ws/screen/CB", 404),
                           ("/ws/screen/cb/x", 404), ("/ws/other", 404), ("/ws/screen/gone", 502)):
            self.assertEqual(self.status(self.ask("GET", path, up)), want, path)
        self.assertEqual(self.status(self.ask("GET", "/ws/screen/cb", {**up, "Origin": "https://evil.example"})), 403)
        self.assertIn("RFB 003.008", self.ask("GET", "/ws/screen/cb", up))

    def test_cross_site_and_signed_out_are_refused(self) -> None:
        cookie = self.sign_in()
        js = {"Content-Type": "application/json", "X-Requested-With": "aemu"}
        self.assertIn(" 403 ", self.ask("POST", "/api/action", {**js, **cookie, "Origin": "https://evil.example"}, "{}")[:20])
        self.assertIn(" 401 ", self.ask("POST", "/api/action", {**js, **self.origin}, "{}")[:20])
        self.assertIn(" 401 ", self.ask("GET", "/api/status", {})[:20])
        self.assertIn(" 200 ", self.ask("GET", "/api/status", cookie)[:20])
        self.assertIn(" 403 ", self.ask("GET", "/ws/adb", {**cookie, "Upgrade": "websocket", "Origin": "https://evil.example"})[:20])

    def test_first_password_only_at_our_own_address(self) -> None:
        self.stop()
        self.start()
        self.assertIn('id="confirm"', self.ask("GET", "/login", {}))
        self.assertNotIn('id="confirm"', self.ask("GET", "/login", {"Host": f"evil.example:{self.port}"}))
        r = self.ask("POST", "/setup", {"Host": f"evil.example:{self.port}", "Origin": f"https://evil.example:{self.port}"}, f"password={PW}&confirm={PW}")
        self.assertNotIn("aemu_session=", r)

    def test_first_password_only_once(self) -> None:
        self.sign_in()
        self.assertNotIn("aemu_session=", self.ask("POST", "/setup", self.origin, "password=another-one-123&confirm=another-one-123"))

    def test_parallel_guesses_hit_the_limit(self) -> None:
        self.stop()
        self.start()   # no failures on record yet
        self.addCleanup(self.start)
        self.addCleanup(self.stop)   # and forget the lockout for the other tests (cleanups run in reverse)
        self.sign_in()
        socks, checked, gate = [self.conn() for _ in range(30)], [], threading.Barrier(30)

        def guess(s: ssl.SSLSocket) -> None:
            gate.wait()
            self.send(s, "POST", "/login", self.origin, "password=wrong-password")
            checked.append("Wrong password" in self.read(s))
        threads = [threading.Thread(target=guess, args=(s,)) for s in socks]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(checked), 8)

    JS = {"Content-Type": "application/json", "X-Requested-With": "aemu"}

    def status(self, r: str) -> int:
        return int(r.split(" ", 2)[1])

    def test_local_page_only_on_this_mac(self) -> None:
        self.assertEqual(self.status(self.ask("GET", "/local", {})), 200)
        self.assertIn('"local": true', self.ask("GET", "/local/api/status", {}))
        self.assertEqual(self.status(self.ask("GET", "/local/api/status", {"Host": f"localhost:{self.port}"})), 200)
        for host in (f"evil.example:{self.port}", "127.0.0.1", f"192.0.2.93:{self.port}", ""):   # DNS rebinding, LAN name
            for path in ("/local", "/local/api/status", "/local/api/diagnostics", "/rescue"):
                self.assertEqual(self.status(self.ask("GET", path, {"Host": host})), 403, (host, path))
        self.assertEqual(self.status(self.ask("GET", "/api/status", {})), 401)   # the manager page still needs a sign-in
        self.assertEqual(self.status(self.ask("GET", "/local/api/account", {})), 404)

    def test_local_page_from_another_address_of_this_mac(self) -> None:
        """A connection that doesn't arrive on loopback is refused even with the right Host header."""
        code = ("import importlib.util,sys;s=importlib.util.spec_from_file_location('s',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)\n"
                "class C:\n def __init__(s,a): s.a=a\n def getsockname(s): return (s.a,1)\n"
                "for mine,peer in (('127.0.0.1','127.0.0.1'),('192.0.2.93','192.0.2.93'),('192.0.2.93','127.0.0.1'),('127.0.0.1','10.0.0.5')):\n"
                " h=m.Handler.__new__(m.Handler);h.connection=C(mine);h.client_address=(peer,2);h.headers={'Host':f'127.0.0.1:{m.BIND_PORT}'};print(h.is_local())")
        out = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "src/webui/server.py")], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, ["True", "False", "False", "False"])

    def test_local_page_cannot_delete_or_be_used_by_other_sites(self) -> None:
        def act(body: dict[str, object], headers: dict[str, str]) -> int:
            return self.status(self.ask("POST", "/local/api/action", headers, json.dumps(body)))
        ok = {**self.JS, **self.origin}
        self.assertEqual(act({"action": "restart", "name": "a"}, ok), 200)
        self.assertEqual(act({"action": "restart", "name": "a"}, {**self.JS, "Origin": "https://evil.example"}), 403)
        self.assertEqual(act({"action": "restart", "name": "a"}, self.JS), 403)       # no Origin at all
        self.assertEqual(act({"action": "restart", "name": "a"}, self.origin), 403)   # a plain form post
        for action in ("reset", "remove", "restore", "delete-snapshot", "cleanup", "uninstall", "clone", "add", "snapshot", "extension", "upgrade"):
            self.assertEqual(act({"action": action, "name": "a", "confirm": "a", "snapshot": "s", "type": "phone"}, ok), 400, action)
        self.assertEqual(act({"action": "address", "ip": "10.0.0.1;id", "port": 8443}, ok), 400)
        ws = {**self.origin, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "x" * 16}
        for path in ("/ws/adb", "/ws/screen/cb", "/local/ws/adb"):
            self.assertEqual(self.status(self.ask("GET", path, ws)), 403)

    def test_local_page_is_shut_while_a_device_could_reach_it(self) -> None:
        run = Path(self.sock).parent
        info, mark = run / "old.json", run / "old.filter"
        self.addCleanup(mark.unlink, missing_ok=True)
        self.addCleanup(info.unlink, missing_ok=True)
        for text, marked, want in ((json.dumps({"pid": os.getpid()}), True, 409), (json.dumps({"pid": os.getpid(), "guard": True}), False, 409),
                                   ("{", True, 409), (json.dumps({"pid": os.getpid(), "guard": True}), True, 200)):
            info.write_text(text, encoding="utf-8")
            mark.touch() if marked else mark.unlink(missing_ok=True)
            self.assertEqual(self.status(self.ask("GET", "/local/api/status", {})), want, text)
            self.assertEqual(self.status(self.ask("POST", "/local/api/action", {**self.JS, **self.origin}, '{"action":"stop","name":"a"}')), want, text)

    def test_unlock_only_restarts_the_devices_in_the_way(self) -> None:
        run, calls = Path(self.sock).parent, Path(self.sock).parent / "calls"
        info = run / "old2.json"
        self.addCleanup(info.unlink, missing_ok=True)
        info.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        calls.unlink(missing_ok=True)
        for headers in (self.JS, {**self.JS, "Origin": "https://evil.example"}, self.origin):
            self.assertEqual(self.status(self.ask("POST", "/local/api/unlock", headers, "{}")), 403)
        self.assertFalse(calls.exists())
        self.assertEqual(self.status(self.ask("POST", "/local/api/unlock", {**self.JS, **self.origin}, '{"name":"other"}')), 200)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["--restart old2"])

    def test_plain_http_is_sent_to_https(self) -> None:
        def plain(request: str) -> str:
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(request.encode())
                data = b""
                try:
                    while d := s.recv(4096):
                        data += d
                except ConnectionResetError:
                    pass
            return data.decode()
        r = plain(f"GET /local HTTP/1.1\r\nHost: localhost:{self.port}\r\n\r\n")
        self.assertIn(f"Location: https://localhost:{self.port}/local\r\n", r)
        self.assertEqual(plain(f"GET / HTTP/1.1\r\nHost: evil.example:{self.port}\r\n\r\n"), "")
        self.assertEqual(plain(f"POST /login HTTP/1.1\r\nHost: localhost:{self.port}\r\n\r\n"), "")
        self.assertEqual(plain("junk"), "")

    def test_break_glass(self) -> None:
        def token() -> str:
            return subprocess.run([*self.srv, "admin", "break-glass"], env=self.env, check=True, capture_output=True, text=True).stdout.strip()

        def post(body: str, headers: dict[str, str] | None = None) -> str:
            return self.ask("POST", "/rescue", {**self.origin, **(headers or {})}, body)
        self.stop()
        self.start()
        self.addCleanup(self.start)   # other tests expect the usual password
        self.addCleanup(self.stop)
        old_session = self.sign_in()
        self.assertNotIn("aemu_rescue=", post(f"op=open&token={'x' * 43}"))
        self.assertIn("has ended", post("op=password&password=new-password-1&confirm=new-password-1"))   # no access yet
        first, second = token(), token()
        self.assertNotIn(second, (Path(self.env["WEBUI_STATE"]) / "rescue.json").read_text(encoding="utf-8"))
        self.assertIn("Continue", self.ask("GET", f"/rescue?token={second}", {}))   # looking at the link doesn't use it up
        self.assertNotIn('"><script>', self.ask("GET", "/rescue?token=%22%3E%3Cscript%3E", {}))
        self.assertNotIn("aemu_rescue=", post(f"op=open&token={first}"))            # only the newest counts
        self.assertNotIn("aemu_rescue=", self.ask("POST", "/rescue", {"Origin": "https://evil.example"}, f"op=open&token={second}"))
        lan = f"192.0.2.93:{self.port}"
        self.assertEqual(self.status(self.ask("POST", "/rescue", {"Host": lan, "Origin": f"https://{lan}"}, f"op=open&token={second}")), 403)
        m = re.search(r"aemu_rescue=([^;]+)", post(f"op=open&token={second}"))
        self.assertIsNotNone(m)
        self.assertNotIn("aemu_rescue=", post(f"op=open&token={second}"))           # once
        glass = {"Cookie": f"aemu_rescue={m[1]}"}
        self.assertEqual(self.status(self.ask("GET", "/api/status", glass)), 401)   # resets the sign-in, isn't one
        self.assertIn("don't match", post("op=password&password=new-password-1&confirm=other", glass))
        self.assertIn("Password changed", post("op=password&password=new-password-1&confirm=new-password-1&twofa_off=1", glass))
        self.assertEqual(self.status(self.ask("GET", "/api/status", old_session)), 401)
        self.assertNotIn("aemu_session=", self.ask("POST", "/login", self.origin, f"password={PW}"))
        s = re.search(r"aemu_session=([^;]+)", self.ask("POST", "/login", self.origin, "password=new-password-1"))
        cookie = {"Cookie": f"aemu_session={s[1]}"}
        self.assertIn("Password changed and 2FA turned off", self.ask("GET", "/api/status", cookie))   # shown to whoever signs in
        self.assertNotIn("Password changed", self.ask("GET", "/local/api/status", {}))
        self.ask("POST", "/api/rescue-seen", {**self.JS, **self.origin, **cookie}, "{}")
        self.assertNotIn("Password changed", self.ask("GET", "/api/status", cookie))

    def test_an_installed_update_is_no_longer_offered(self) -> None:
        d, version = Path(self.tmp.name), "@@VERSION@@"
        for current, want in ((version, 2), ("2026.01.01", 1)):   # checked by this version; by the one before the update
            self.stop()
            (d / "checks").unlink(missing_ok=True)
            (d / "state/updates.json").write_text(json.dumps({"checked_at": int(time.time()), "available_count": 2, "sdk": {"available": True},
                                                              "app": {"current": current, "latest": version, "available": True}}), encoding="utf-8")
            self.start()
            self.assertIn(f'"available": {want}', self.ask("GET", "/local/api/status", {}))
            self.assertIn(f'"current": "{version}"', self.ask("GET", "/local/api/updates", {}))
        for _ in range(60):   # and the new version checks again by itself
            if (d / "checks").exists():
                return
            time.sleep(0.1)
        self.fail("no new check")

    def test_an_apk_goes_straight_through(self) -> None:
        d = Path(self.tmp.name)
        got, me = d / "apk", self.origin | self.sign_in()
        good = me | {"X-Requested-With": "aemu", "Content-Type": "application/octet-stream"}
        small = "PK"
        for path, headers, want in (("name=b&sizes=2", {**good, "Cookie": ""}, " 401 "), ("name=b&sizes=2", {**good, "Origin": "https://evil.example"}, " 403 "),
                                    ("name=b&sizes=2", me, " 403 "), ("name=b&sizes=1", good, " 400 "), ("name=b&sizes=2,0", good, " 400 "),
                                    ("name=b;id&sizes=2", good, " 400 "), ("name=b", good, " 400 ")):
            self.assertIn(want, self.ask("POST", f"/api/apk?{path}", headers, small)[:20], path)
        body = "PK" * 100_000   # more than any other request may bring
        self.assertIn('"Signed out"', self.ask("POST", "/api/apk?name=b&sizes=200000", {**good, "Cookie": ""}, body))   # the browser gets to read it
        self.assertFalse(got.exists())
        self.assertIn(" 200 ", self.ask("POST", "/api/apk?name=b&sizes=150000,50000", good, body)[:20])
        self.assertEqual(got.read_text(encoding="utf-8").split(), ["--install-apk", "b", "--apk-sizes", "150000,50000", "200000"])
        r = self.ask("POST", "/api/apk?name=refuses&sizes=200000", good, body)   # it answers before it has read everything
        self.assertIn(" 502 ", r[:20])
        self.assertIn('"Failure [INSTALL_FAILED_OLDER_SDK]"', r)
        # Oversized upload still returns 413 with its reason instead of trying to drain 8 GiB.
        too_big = 8 * 1024 ** 3 + 1
        s = self.conn()
        s.sendall((f"POST /api/apk?name=b&sizes={too_big} HTTP/1.1\r\nHost: {self.host}\r\n"
                   + "".join(f"{k}: {v}\r\n" for k, v in good.items()) + f"Content-Length: {too_big}\r\n\r\nPK").encode())
        r413 = self.read(s)
        self.assertIn(" 413 ", r413[:20])
        self.assertIn("That app is too large.", r413)
        # Per-device busy tracking: same Chromebook gets 409 with reason; another Chromebook succeeds.
        for f in ("slow.ready", "release", "apk-slow"):
            (d / f).unlink(missing_ok=True)
        first: list[str] = []
        t = threading.Thread(target=lambda: first.append(self.ask("POST", "/api/apk?name=slow&sizes=200000", good, body)))
        t.start()
        for _ in range(100):
            if (d / "slow.ready").exists():
                break
            time.sleep(0.05)
        self.assertTrue((d / "slow.ready").exists())
        r409 = self.ask("POST", "/api/apk?name=slow&sizes=200000", good, body)
        self.assertIn(" 409 ", r409[:20])
        self.assertIn("Another app is being installed", r409)
        self.assertIn(" 200 ", self.ask("POST", "/api/apk?name=b&sizes=200000", good, body)[:20])
        (d / "release").touch()
        t.join(timeout=10)
        self.assertIn(" 200 ", first[0][:20])
        # A browser that leaves after sending all of it: Android goes on, and the Chromebook stays busy until it is done
        for f in ("slow.ready", "release", "apk-slow"):
            (d / f).unlink(missing_ok=True)
        left = self.conn()
        self.send(left, "POST", "/api/apk?name=slow&sizes=200", good, "PK" * 100)
        for _ in range(100):
            if (d / "apk-slow").exists():
                break
            time.sleep(0.05)
        left.close()
        time.sleep(0.5)
        self.assertIn(" 409 ", self.ask("POST", "/api/apk?name=slow&sizes=2", good, small)[:20])
        (d / "release").touch()
        for _ in range(100):
            if " 409 " not in (r := self.ask("POST", "/api/apk?name=slow&sizes=2", good, small))[:20]:
                break
            time.sleep(0.05)
        self.assertIn(" 200 ", r[:20])
        got.unlink()
        s = self.conn()   # a browser that goes away in the middle doesn't block the next one
        s.sendall("\r\n".join(["POST /api/apk?name=b&sizes=200000 HTTP/1.1", f"Host: {self.host}", *(f"{k}: {v}" for k, v in good.items()), "Content-Length: 200000", "", "PK"]).encode())
        s.close()
        for _ in range(100):
            if got.exists() and got.read_text(encoding="utf-8").endswith(" 2\n"):
                break
            time.sleep(0.05)
        self.assertIn(" 200 ", self.ask("POST", "/api/apk?name=b&sizes=200000", good, body)[:20])

    def test_an_apk_that_hangs_is_ended(self) -> None:
        code = """import importlib.util, os, socket, sys, time
spec = importlib.util.spec_from_file_location("srv", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.APK_TIME = 0.5
a, b = socket.socketpair(); b.sendall(b"x" * 2000)
h = m.Handler.__new__(m.Handler); h.connection = a; h.rfile = a.makefile("rb"); h.unread = 2000
code, said = h.pass_on(["/bin/sh", "-c", f"sleep 60 & echo $! > {sys.argv[2]}; wait"])
print(code, said); time.sleep(0.2)
try: os.kill(int(open(sys.argv[2]).read()), 0); print("still there")
except ProcessLookupError: print("gone")
"""
        p = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "src/webui/server.py"), str(Path(self.tmp.name) / "hang.pid")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout.splitlines(), ["124 Android didn't finish installing it in time.", "gone"], p.stderr)

    def test_page_input_is_checked(self) -> None:
        code = ("import importlib.util,json,sys;s=importlib.util.spec_from_file_location('s',sys.argv[1]);m=importlib.util.module_from_spec(s);"
                "s.loader.exec_module(m)\nfor d in json.load(sys.stdin):\n try: print(json.dumps(m.build_action(d)[1]))\n except ValueError: print('refused')")
        ext = "ddkjiahejlhfcafbddmgiahcphecmpfh"
        cases = [({"action": "profile", "name": "a", "profile": "outside"}, ["--set-profile", "a", "--net-profile", "outside"]),
                 ({"action": "profile", "name": "a", "profile": "x"}, None), ({"action": "stop", "name": "a;id"}, None),
                 ({"action": "add", "type": "chromebook", "name": "c", "size": "20", "cores": 1, "memory": "4", "android": "37", "profile": "offline"},
                  ["--device", "chromebook", "--name", "c", "--data-size", "20", "--cores", "1", "--memory", "4", "--net-profile", "offline"]),
                 ({"action": "add", "type": "chromebook", "android_apps": True}, ["--device", "chromebook", "--android-apps", "on"]), ({"action": "add", "type": "chromebook", "android_apps": "on"}, None),
                 ({"action": "change", "name": "a", "android_apps": False}, ["--name", "a", "--android-apps", "off"]),
                 ({"action": "reset", "name": "a", "confirm": "a", "android_apps": True}, ["--reset", "a", "--yes", "--android-apps", "on"]),
                 ({"action": "open-app", "name": "a", "package": "com.android.vending"}, ["--open-app", "a", "--package", "com.android.vending"]),
                 ({"action": "open-app", "name": "a", "package": "--yes"}, None), ({"action": "open-app", "name": "a", "package": "a.b;id"}, None), ({"action": "open-app", "name": "a"}, None),
                 ({"action": "add", "type": "chromebook", "memory": "4;id"}, None), ({"action": "add", "type": "toaster"}, None),
                 ({"action": "upgrade", "name": "a", "android": "37.2"}, ["--upgrade", "a", "--android", "37.2"]), ({"action": "upgrade", "name": "a", "android": "37;id"}, None),
                 ({"action": "clone", "name": "a", "new_name": "--yes"}, None), ({"action": "rename", "name": "a", "new_name": "b"}, ["--rename", "a", "--new-name", "b"]),
                 ({"action": "rename", "name": "a"}, None), ({"action": "rename", "name": "a", "new_name": "../b"}, None), ({"action": "restore", "name": "a", "snapshot": "s"}, None),
                 ({"action": "restore", "name": "a", "snapshot": "../b", "confirm": "a"}, None),
                 ({"action": "extension", "name": "a", "extension": f"https://chromewebstore.google.com/detail/x/{ext}?hl=en"},
                  ["--install-extension", "a", "--extension-id", ext]),
                 ({"action": "extension", "name": "a", "extension": f"https://evil.example/detail/{ext}"}, None),
                 ({"action": "extension", "name": "a", "extension": ext, "lock": True}, ["--lock-extension", "a", "--extension-id", ext]),
                 ({"action": "extension", "name": "a", "extension": f"{ext};https://a.example/u.xml", "lock": True}, ["--lock-extension", "a", "--extension-id", ext, "--update-url", "https://a.example/u.xml"]),
                 ({"action": "extension", "name": "a", "extension": f"{ext};https://a.example/u.xml"}, None),
                 ({"action": "extension", "name": "a", "extension": ext, "lock": True, "url": "https://a.example/'; reboot; '"}, None),
                 ({"action": "extension", "name": "a", "extension": ext, "lock": True, "url": "http://a.example/u.xml"}, None),
                 ({"action": "unlock-extension", "name": "a", "extension": ext}, ["--unlock-extension", "a", "--extension-id", ext]),
                 ({"action": "unlock-extension", "name": "a", "extension": "x"}, None),
                 ({"action": "book-extension", "name": "a", "extension": ext, "url": "https://a.example/u.xml?a=b"},
                  ["--install-extension", "a", "--extension-id", ext, "--update-url", "https://a.example/u.xml?a=b"]),
                 ({"action": "book-extension", "name": "a", "extension": ext, "url": "https://a.example/$(id)"}, None),
                 ({"action": "book-extension", "name": "a", "extension": ext, "save_as": " --purge é "}, ["--install-extension", "a", "--extension-id", ext, "--save-as=--purge é"]),
                 ({"action": "book-extension", "name": "a", "extension": ext, "save_as": "x" * 41}, None), ({"action": "book-extension", "name": "a", "extension": ext, "save_as": "a\nb"}, None),
                 ({"action": "settings", "tz": "UTC", "dns": "network"}, ["--tz", "UTC", "--dns", "network"]), ({"action": "settings", "tz": "UTC", "dns": "8"}, None), ({"action": "settings", "tz": "UTC", "notify": "off"}, ["--tz", "UTC", "--notify", "off"]), ({"action": "settings", "tz": "UTC", "notify": "x"}, None),
                 ({"action": "dns", "dns": "network"}, ["--dns", "network"]), ({"action": "dns", "dns": "mac"}, ["--dns", "mac"]), ({"action": "dns"}, None), ({"action": "login", "on": False}, None), ({"action": "dns", "dns": "--yes"}, None),
                 ({"action": "update-linux", "name": "a"}, ["--update-linux", "a"]), ({"action": "update-chromeos", "name": "--all"}, None),
                 ({"action": "forget-extension", "extension": ext}, ["--forget-extension", ext]), ({"action": "forget-extension", "extension": "../x"}, None),
                 ({"action": "remove-extension", "name": "a", "extension": ext}, ["--remove-extension", "a", "--extension-id", ext]),
                 ({"action": "remove-extension", "name": "a", "extension": "../x"}, None)]
        out = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "src/webui/server.py")], input=json.dumps([c[0] for c in cases]),
                             capture_output=True, text=True, check=True).stdout.splitlines()
        for (data, want), got in zip(cases, out):
            self.assertEqual(got, "refused" if want is None else json.dumps(want), data)


if __name__ == "__main__":
    unittest.main()
