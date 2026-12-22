"""The macOS backend without a Mac's services: state files, package choice, updates, snapshots, the network filter."""
from __future__ import annotations

import argparse
import contextlib
import http.server
import importlib.util
import json
import os
import plistlib
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"


def load(base: Path) -> Any:
    with mock.patch.dict(os.environ, {"AEMU_BASE": str(base), "AEMU_LOGS": str(base / "logs"), "AEMU_AGENTS": str(base / "la"), "AEMU_APPLICATIONS": str(base / "Applications"),
                                      "AEMU_DESKTOP": str(base / "Desktop")}):
        spec = importlib.util.spec_from_file_location("aemu", ROOT / "src/macos/aemu.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    m.say = lambda msg: None
    m.agent_state = lambda label: {"loaded": False, "pid": None, "exit": None}
    return m


class Backend(unittest.TestCase):
    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.m = load(self.base)
        self.dev = {"name": "phone-1", "type": "phone", "slot": 1, "size": 6, "cores": 4}

    def test_damaged_device_list_stops_everything(self) -> None:
        self.assertEqual(self.m.devices(), [])
        (self.base / "devices/phone-1").mkdir(parents=True)
        for bad in ("", "{", "{}", "[1]", '[{"name":"phone-1"}]'):
            self.m.DEVICES_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.m.DEVICES_FILE.write_text(bad, encoding="utf-8")
            for action in (self.m.devices, self.m.cmd_cleanup):
                with self.assertRaises(self.m.Fail):
                    action()
        self.assertTrue((self.base / "devices/phone-1").exists())
        self.m.save_devices([self.dev])
        self.assertEqual(self.m.devices(), [self.dev])

    def index(self, channel: str) -> Path:
        x = self.base / "i.xml"
        x.write_text(f'''<r><license id="L">text</license>{"".join(f"""<remotePackage path="p"><revision><major>{v}</major></revision>
          <uses-license ref="L"/><channelRef ref="{c}"/><archives><archive><complete><url>{v}.zip</url><checksum type="sha1">{"a" * 40}</checksum>
          </complete></archive></archives></remotePackage>""" for v, c in ((1, "channel-0"), (2, channel)))}</r>''', encoding="utf-8")
        return x

    def test_beta_packages_only_when_asked(self) -> None:
        self.assertEqual(self.m.pick_package(self.index("channel-1"), "p")["rev"], (1,))
        self.assertEqual(self.m.pick_package(self.index("channel-1"), "p", self.m.CHANNELS[self.m.DESKTOP])["rev"], (2,))
        self.assertEqual(self.m.pick_package(self.index("channel-3"), "p", self.m.CHANNELS[self.m.DESKTOP])["rev"], (1,))

    def test_android_versions_come_from_googles_list(self) -> None:
        play, play16, desk = self.m.PLAYSTORE, self.m.PLAYSTORE_16K, self.m.DESKTOP
        packages = [("33", play, 0), ("34", play, 0), ("34-ext8", play, 0), ("36.1", play, 0), ("36.1", play16, 0), ("38", play16, 0),
                    ("39.0-beta1", play16, 0), ("39", play, 2), ("canary-20261209", play16, 0), ("34", desk, 0), ("37.1", desk, 1), ("38", desk, 2)]

        def index(tag: str, tmp: Path) -> Path:
            x = self.base / "v.xml"
            x.write_text("<r>" + "".join(f'<remotePackage path="system-images;android-{v};{t};arm64-v8a"><channelRef ref="channel-{c}"/></remotePackage>'
                                         for v, t, c in packages) + "</r>", encoding="utf-8")
            return x
        with mock.patch.object(self.m, "image_index", index):
            self.assertEqual(self.m.offered_images("tablet"), [f"38/{play16}", f"36.1/{play}", f"34/{play}"])
            self.assertEqual(self.m.offered_images("desktop"), [f"37.1/{desk}"])
            self.assertEqual(self.m.pick_image("phone", None), f"38/{play16}")
            for bad in ("33", "39", "34;id", "../34", ""):
                with self.assertRaises(self.m.Fail):
                    self.m.pick_image("phone", bad)

    def upgradable(self) -> None:
        self.m.save_devices([self.dev])   # made before devices remembered their image: Android 14
        for image in (f"34/{self.m.PLAYSTORE}", f"37.2/{self.m.PLAYSTORE}"):
            img = self.m.SDK / self.m.image_rel(image)
            img.mkdir(parents=True)
            (img / "system.img").touch()
        avd = self.m.avd_dir("phone-1")
        avd.mkdir(parents=True)
        (avd / "config.ini").write_text("image.sysdir.1=old\n", encoding="utf-8")
        (avd / "userdata-qemu.img").write_text("mine", encoding="utf-8")

    @unittest.skipUnless(MAC, "APFS clones")
    def test_failed_upgrade_goes_back_with_the_data(self) -> None:
        self.upgradable()

        def spoil(d: dict[str, Any]) -> bool:
            (self.m.avd_dir("phone-1") / "userdata-qemu.img").write_text("half converted", encoding="utf-8")
            return False
        with mock.patch.object(self.m, "pick_image", return_value=f"37.2/{self.m.PLAYSTORE}"), mock.patch.object(self.m, "start") as start, \
                mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "booted", spoil):
            with self.assertRaisesRegex(self.m.Fail, "back on Android 14"):
                self.m.cmd_upgrade("phone-1", None)
            self.assertEqual(start.call_count, 2)   # the new version, then the old one again
        self.assertEqual(self.m.image_of(self.m.devices()[0]), f"34/{self.m.PLAYSTORE}")
        self.assertEqual((self.m.avd_dir("phone-1") / "userdata-qemu.img").read_text(encoding="utf-8"), "mine")
        self.assertIn("android-34/", (self.m.avd_dir("phone-1") / "config.ini").read_text(encoding="utf-8"))

    @unittest.skipUnless(MAC, "APFS clones")
    def test_upgrade_keeps_data_and_the_old_image_for_its_snapshot(self) -> None:
        self.upgradable()
        with mock.patch.object(self.m, "pick_image", return_value=f"37.2/{self.m.PLAYSTORE}"), mock.patch.object(self.m, "start"), \
                mock.patch.object(self.m, "booted", return_value=True):
            self.m.cmd_upgrade("phone-1", "37.2")
            with self.assertRaisesRegex(self.m.Fail, "can't go back"):
                self.m.cmd_upgrade("phone-1", "37.2")
        self.assertIn("android-37.2/", (self.m.avd_dir("phone-1") / "config.ini").read_text(encoding="utf-8"))
        self.assertEqual(self.m.leftovers_json(), [])   # Android 14 is still needed to restore the snapshot
        snap = self.m.snapshots("phone-1")[0]
        self.m.cmd_restore("phone-1", snap["name"])
        self.assertEqual(self.m.image_of(self.m.devices()[0]), f"34/{self.m.PLAYSTORE}")
        self.assertEqual(len(self.m.leftovers_json()), 1)

    def chromebook(self, **more: Any) -> dict[str, Any]:
        d = {"name": "book", "type": "chromebook", "slot": 2, "size": 20, "cores": 4, "memory": 4, "vm": "cb1", **more}
        (self.m.VMS / "cb1").mkdir(parents=True)
        (self.m.VMS / "cb1/lima.yaml").write_text("{}", encoding="utf-8")
        self.m.save_devices([self.dev, d])
        return d

    def test_chromebook_shares_nothing_with_the_mac(self) -> None:
        c = self.m.vm_config(self.chromebook(), ["10.0.0.53"])
        self.assertEqual((c["mounts"], c["dns"], c["hostResolver"], c["memory"]), ([], ["10.0.0.53"], {"enabled": False}, "4GiB"))
        self.assertEqual(c["portForwards"][0], {"guestSocket": "/run/aemu/screen.sock", "hostSocket": str(self.m.RUN / "screen-book.sock")})
        self.assertEqual(c["portForwards"][1:], [{"guestIP": "0.0.0.0", "guestPortRange": [1, 65535], "proto": "any", "ignore": True}])
        self.assertFalse(c["ssh"]["forwardAgent"] or c["ssh"]["loadDotSSHPubKeys"])

    def test_chromebook_runs_behind_the_filter_until_asked_to_stop(self) -> None:
        d = self.chromebook()
        self.assertEqual(self.m.run_chromebook(d), 0)   # no filter: it doesn't start
        self.m.APP.mkdir(parents=True)
        self.m.NETFILTER.touch()
        child = mock.Mock(pid=1, returncode=0, **{"poll.side_effect": [None, 0]})
        with mock.patch.object(self.m.subprocess, "Popen", return_value=child) as popen, mock.patch.object(self.m, "device_dns", return_value=[]), \
                mock.patch.object(self.m, "require_filter"), mock.patch.object(self.m.signal, "signal"), mock.patch.object(self.m, "bring_up_chromebook"):
            self.assertEqual(self.m.run_chromebook(d), 1)   # it ended by itself
        env = popen.call_args.kwargs["env"]
        self.assertEqual((env["DYLD_INSERT_LIBRARIES"], env["AEMU_PORT_FILE"]), (str(self.m.NETFILTER), str(self.m.PORT_FILE)))
        self.assertEqual(list(self.m.RUN.glob("book*")), [])

    def test_chromebook_is_running_only_once_its_screen_is(self) -> None:
        d = self.chromebook()
        self.m.agent_state = lambda label: {"loaded": True, "pid": 5, "exit": None}
        self.assertEqual(self.m.device_state(d), "activating")
        for info, want in (({"pid": 1, "ready": False}, "activating"), ({"pid": 1, "ready": True}, "active"), ({"pid": 1}, "active")):
            self.m.write_json(self.m.RUN / "book.json", info)
            self.assertEqual(self.m.device_state(d), want)

    def test_chromebook_with_a_black_screen_is_still_starting(self) -> None:
        d, asked, failed = self.chromebook(), self.m.threading.Event(), self.m.threading.Event()
        up = iter([False, False, True])   # the screen answers from the start, ChromeOS only the third time
        answers = lambda d, cmd: True if cmd[-1] == "/run/lima-boot-done" else next(up)   # Lima has finished
        with mock.patch.object(self.m, "screen_answers", return_value=True), mock.patch.object(self.m, "vm_answers", answers), \
                mock.patch.object(self.m, "set_up_vm"), mock.patch.object(self.m, "apply_extensions"), mock.patch.object(asked, "wait", return_value=False) as waited:
            self.m.bring_up_chromebook(d, {"pid": 1, "ready": False}, asked, failed)
            self.assertEqual(waited.call_count, 2)
            self.assertTrue(self.m.read_json(self.m.RUN / "book.json", {})["ready"])
            self.m.set_up_vm.side_effect = self.m.Fail("no network")
            self.m.bring_up_chromebook(d, {"pid": 1, "ready": False}, asked, failed)
        self.assertTrue(asked.is_set() and failed.is_set())   # the runner then stops the VM and reports a failure
        asked.clear()
        self.m.vm_log(d).write_text('"vm state change: `VirtualMachineStateError`"', encoding="utf-8")   # Lima itself would wait on
        with mock.patch.object(self.m, "vm_answers", return_value=False), mock.patch.object(self.m, "say") as said:
            self.m.bring_up_chromebook(d, {"pid": 1, "ready": False}, asked, failed)
        self.assertIn("virtualization crashed", said.call_args.args[0])

    def test_chromebook_extensions(self) -> None:
        ext, url = "ddkjiahejlhfcafbddmgiahcphecmpfh", "https://a.example/u.xml?a=b%20c&d=e"
        self.chromebook()
        self.m.cmd_extension("book", ext, url)   # it is off: kept for its next start
        d = self.m.find_device("book")
        self.assertEqual(d["extensions"], {ext: url})
        self.assertNotIn("a.example", json.dumps(self.m.status_json()))   # the page gets the address only in the dialog
        bad = {**d, "extensions": {ext: url, "../x": url, "b" * 32: "https://a/$(id)"}}
        self.assertEqual(self.m.chromebook_extensions(bad), {ext: url})
        root, sent = self.base / "extensions", []

        def in_vm(d: Any, cmd: list[str], timeout: int = 0, stdin: Any = None) -> Any:   # really runs it, in a folder here
            script = stdin.read().replace("systemctl", "true ")
            sent.append(script)
            return subprocess.run(["bash", "-s"], input=script, capture_output=True, text=True)
        with mock.patch.object(self.m, "EXTENSION_DIR", str(root)), mock.patch.object(self.m, "in_vm", in_vm):
            self.assertTrue(self.m.apply_extensions(bad))
            self.assertEqual([p.name for p in root.iterdir()], [f"{ext}.json"])
            self.assertEqual(json.loads((root / f"{ext}.json").read_text(encoding="utf-8"))["external_update_url"], url)
            self.assertFalse(self.m.apply_extensions(bad))   # nothing changed: ChromeOS isn't reopened
            self.m.cmd_remove_extension("book", ext)
            self.assertTrue(self.m.apply_extensions(self.m.find_device("book")))
            self.assertEqual(list(root.iterdir()), [])
        for args in (("book", "x" * 32), ("book", ext, "http://a.example/u.xml"), ("phone-1", ext, url)):
            with self.assertRaises(self.m.Fail):
                self.m.cmd_extension(*args)
        with self.assertRaisesRegex(self.m.Fail, "isn't on the list"):
            self.m.cmd_remove_extension("book", ext)

    def test_saved_extensions_outlive_the_device(self) -> None:
        ext, url = "ddkjiahejlhfcafbddmgiahcphecmpfh", "https://a.example/u.xml?a=b"
        self.chromebook()
        go = lambda *args: self.m.dispatch(self.m.parser().parse_args(args))
        go("--install-extension", "book", "--extension-id", ext, "--update-url", url, "--save-as=--mine")
        go("--install-extension", "book", "--extension-id", "b" * 32, "--save-as=Other")
        self.assertEqual(self.m.saved_extensions(), [{"id": ext, "url": url, "name": "--mine"}, {"id": "b" * 32, "url": self.m.STORE_UPDATES, "name": "Other"}])
        self.assertEqual(self.m.SAVED_EXTENSIONS_FILE.stat().st_mode & 0o777, 0o600)
        go("--remove", "book", "--purge", "--yes")
        self.assertEqual(len(self.m.saved_extensions()), 2)
        self.m.save_extension(ext, None, "Renamed")   # the same extension: changed, not listed twice
        self.assertEqual([x["name"] for x in self.m.saved_extensions()], ["Other", "Renamed"])
        go("--forget-extension", ext)
        self.assertEqual([x["name"] for x in self.m.saved_extensions()], ["Other"])
        for args in ((ext, "http://a.example", "x"), ("x", url, "x"), (ext, url, " "), (ext, url, "y" * 41)):
            with self.assertRaises(self.m.Fail):
                self.m.save_extension(*args)
        with self.assertRaises(self.m.Fail):
            go("--forget-extension", ext)

    def test_chromebook_keeps_its_chromeos_until_asked(self) -> None:
        d, sent = self.chromebook(), []
        self.m.APP.mkdir(parents=True, exist_ok=True)
        self.m.CHROMEOS.mkdir(parents=True, exist_ok=True)
        self.m.CHROMEBOOK_SETUP.write_text("setup", encoding="utf-8")
        self.m.CHROMEOS_ZIP.touch()
        inside = {"/opt/chromeos/.build": "", "/var/lib/aemu-setup": "", "/etc/os-release": "NAME=Ubuntu\nID=ubuntu\nID_LIKE=debian"}

        def in_vm(d: Any, cmd: list[str], **kw: Any) -> Any:
            if cmd[-1] == self.m.VM_STATUS:
                linux = next((x for x in inside["/etc/os-release"].splitlines() if x.startswith("ID=")), "")
                return mock.Mock(stdout=f"{linux}\nBUILD={inside['/opt/chromeos/.build']}\nSETUP={inside['/var/lib/aemu-setup']}\n" if linux else "")
            if cmd[0] == "cat":
                return mock.Mock(stdout=inside[cmd[1]] + "\n")
            sent.append(cmd[1])
            if cmd[1] == "bash":
                inside.update({"/opt/chromeos/.build": cmd[4], "/var/lib/aemu-setup": cmd[7]})
            return mock.Mock(stdout="", stderr="", returncode=0)
        with mock.patch.object(self.m, "in_vm", in_vm):
            self.m.set_up_vm(d)
            self.assertEqual((sent, self.m.vm_info(d)["build"], self.m.vm_info(d)["os"]), (["dd", "bash"], self.m.CHROMEOS_BUILD, "ubuntu"))
            self.assertIsNone(self.m.chromebook_updates(d)["chromeos_new"])
            self.m.set_up_vm(d)
            self.assertEqual(len(sent), 2)       # nothing to do
            old, self.m.CHROMEOS_BUILD, self.m.CHROMEOS_VERSION = self.m.CHROMEOS_BUILD, "1999999", "170.0.1.0"
            self.m.set_up_vm(d)
            self.assertEqual(len(sent), 2)       # this app knows a newer one: offered, not installed
            self.assertEqual(self.m.chromebook_updates(d)["chromeos_new"], "170.0.1.0")
            self.m.CHROMEBOOK_SETUP.write_text("setup 2", encoding="utf-8")
            self.m.set_up_vm(d)                  # a new setup script runs, with the ChromeOS that is there
            self.assertEqual((sent[2:], inside["/opt/chromeos/.build"]), (["bash"], old))
            self.m.set_up_vm(d, update=True)
            self.assertEqual((sent[3:], inside["/opt/chromeos/.build"]), (["dd", "bash"], "1999999"))
            self.assertIsNone(self.m.chromebook_updates(d)["chromeos_new"])
            self.m.CHROMEOS_BUILD = old          # an older app: never offers the way back
            self.assertIsNone(self.m.chromebook_updates(d)["chromeos_new"])

    def test_chromebook_gets_android_once_and_only_on_ubuntu(self) -> None:
        d, ran, piped = self.chromebook(android_apps=True, memory=8), [], []
        for folder in (self.m.APP, self.m.CHROMEOS):
            folder.mkdir(parents=True, exist_ok=True)
        self.m.CHROMEBOOK_SETUP.write_text("setup", encoding="utf-8")
        for f in (self.m.CHROMEOS_ZIP, *(self.m.android_file(deb) for deb in self.m.WAYDROID_DEBS)):
            f.touch()
        for image, (url, _) in self.m.ANDROID_IMAGES.items():
            with zipfile.ZipFile(self.m.android_file(url.rsplit("/", 1)[1]), "w") as z:
                z.writestr(image, f"this is {image}")
        inside = {"/opt/chromeos/.build": "", "/var/lib/aemu-setup": "", "/etc/os-release": "ID=ubuntu", "/etc/waydroid-extra/images/.build": ""}

        def in_vm(d: Any, cmd: list[str], **kw: Any) -> Any:
            if cmd[-1] == self.m.VM_STATUS:
                linux = next((x for x in inside["/etc/os-release"].splitlines() if x.startswith("ID=")), "")
                return mock.Mock(stdout=f"{linux}\nBUILD={inside['/opt/chromeos/.build']}\nSETUP={inside['/var/lib/aemu-setup']}\n" if linux else "")
            if cmd[0] == "cat":
                return mock.Mock(stdout=inside[cmd[1]] + "\n")
            if cmd[1] == "dd" and ".img" in cmd[2]:
                piped.append((cmd[2].rsplit("/", 1)[1], kw["stdin"].read()))
            if cmd[1] == "bash" and "--" in cmd:
                ran.append(cmd[-1])
                inside.update({"/opt/chromeos/.build": cmd[4], "/var/lib/aemu-setup": cmd[7]})
            return mock.Mock(stdout="", stderr="", returncode=0)
        with mock.patch.object(self.m, "in_vm", in_vm), mock.patch.object(self.m, "in_vm_script") as script:
            self.m.set_up_vm(d)
            self.assertEqual((ran, piped), (["on"], [("system.img.new", b"this is system.img"), ("vendor.img.new", b"this is vendor.img")]))
            self.assertIn("mv system.img.new system.img", script.call_args.args[1])
            inside["/etc/waydroid-extra/images/.build"] = self.m.ANDROID_BUILD
            self.m.set_up_vm(d)
            self.assertEqual(len(ran), 1)                        # nothing to do
            self.m.set_up_vm({**d, "android_apps": False})
            self.m.set_up_vm(d)
            self.assertEqual((ran, len(piped)), (["on", "off", "on"], 2))   # off and on again: nothing is copied twice
            inside["/etc/os-release"] = ""                       # a lost connection says nothing about its Linux
            with self.assertRaisesRegex(self.m.Fail, "didn't say what it is"):
                self.m.set_up_vm(d)
            self.assertEqual(self.m.vm_info(d)["os"], "ubuntu")
            inside["/etc/os-release"] = "ID=debian"
            self.m.set_up_vm(d)
            self.assertEqual((ran[3:], self.m.vm_info(d)["os"], self.m.runs_debian(d)), (["off"], "debian", True))
            inside["/etc/waydroid-extra/images/.build"], inside["/etc/os-release"], inside["/var/lib/aemu-setup"] = "", "ID=ubuntu", ""
            self.m.android_file(self.m.ANDROID_IMAGES["vendor.img"][0].rsplit("/", 1)[1]).write_bytes(b"torn")
            with self.assertRaisesRegex(self.m.Fail, "unpack vendor.img"):
                self.m.set_up_vm(d)
            self.assertEqual(len(ran), 4)

    def test_chromebook_starts_with_what_it_has(self) -> None:
        d = self.chromebook()
        (self.m.VMS / d["vm"]).mkdir(parents=True, exist_ok=True)
        (self.m.VMS / d["vm"] / "lima.yaml").touch()
        self.m.NETFILTER.parent.mkdir(parents=True, exist_ok=True)
        self.m.NETFILTER.touch()
        with mock.patch.object(self.m, "install_part") as part, mock.patch.object(self.m, "device_agent"), mock.patch.object(self.m, "agent_load"), \
                mock.patch.object(self.m, "agent_state", return_value={"pid": 1}):
            self.m.start({**d, "android_apps": True})
        self.assertEqual([c.args[3] for c in part.call_args_list], [self.m.LIMA])

    def test_a_profile_counts_while_a_chromebook_still_starts(self) -> None:
        self.chromebook()
        self.m.NETFILTER.parent.mkdir(parents=True, exist_ok=True)
        self.m.NETFILTER.touch()
        self.m.RUN.mkdir(parents=True, exist_ok=True)
        self.m.filter_mark("book").touch()
        for answers in (False, True):
            with mock.patch.object(self.m, "device_state", return_value="activating"), mock.patch.object(self.m, "vm_answers", return_value=answers), \
                    mock.patch.object(self.m, "cut_connections") as cut:
                with contextlib.nullcontext() if answers else self.assertRaisesRegex(self.m.Fail, "couldn't be cut off"):
                    self.m.cmd_profile("book", "offline")
            self.assertEqual((self.m.profile_file("book").stat().st_size, cut.called), (self.m.NET_PROFILES.index("offline"), answers))
        self.m.filter_mark("book").unlink()
        with mock.patch.object(self.m, "device_state", return_value="activating"), self.assertRaisesRegex(self.m.Fail, "only just starting"):
            self.m.cmd_profile("book", "offline")

    def test_chromebook_android_option(self) -> None:
        go = lambda *args: self.m.dispatch(self.m.parser().parse_args(args))   # noqa: E731
        book = lambda: self.m.device_json(self.m.find_device("book"))          # noqa: E731
        d = self.chromebook()
        with mock.patch.object(self.m, "install_chromebook_parts") as parts, mock.patch.object(self.m, "install_android") as images, \
                mock.patch.object(self.m, "create_vm"), mock.patch.object(self.m, "stop"):
            self.m.note_vm_info(d, build="1", version="1.0")     # as the versions with Debian left it
            with self.assertRaisesRegex(self.m.Fail, "older Linux"):
                go("--name", "book", "--android-apps", "on")
            self.assertEqual((book()["android_apps"], book()["debian"]), (False, True))
            with self.assertRaisesRegex(self.m.Fail, "at least 16 GB"):
                go("--reset", "book", "--yes", "--data-size", "12", "--android-apps", "on")
            self.assertEqual(book()["size_gb"], 20)
            go("--reset", "book", "--yes", "--android-apps", "on")
            parts.assert_called_with(True)
            self.assertEqual((book()["android_apps"], book()["memory_gb"]), (True, 8))
            go("--name", "book", "--android-apps", "off", "--memory", "4")
            self.m.note_vm_info(d, os="ubuntu")
            with self.assertRaisesRegex(self.m.Fail, "at least 6 GB"):
                go("--name", "book", "--android-apps", "on", "--memory", "5")
            images.reset_mock()
            self.m.NETFILTER.parent.mkdir(parents=True, exist_ok=True)
            self.m.NETFILTER.touch()
            go("--set-profile", "book", "--net-profile", "offline")
            with self.assertRaisesRegex(self.m.Fail, "is Offline"):
                go("--name", "book", "--android-apps", "on")
            go("--name", "book", "--cores", "2")                 # needs nothing from the internet
            images.assert_not_called()
            go("--set-profile", "book", "--net-profile", "home")
            go("--name", "book", "--android-apps", "on")
            self.assertEqual((book()["android_apps"], book()["memory_gb"], book()["debian"]), (True, 8, False))
            go("--name", "book", "--cores", "1")                  # says nothing about Android, so it stays
            self.assertTrue(book()["android_apps"])
        with self.assertRaisesRegex(self.m.Fail, "for Chromebooks"):
            go("--name", "phone-1", "--android-apps", "on")
        self.m.CHROMEOS.mkdir(parents=True, exist_ok=True)
        kept = next(iter(self.m.android_files()))
        kept.touch()
        self.assertEqual(self.m.leftovers_json(), [])
        self.m.save_devices([{**d, "android_apps": False}])
        self.assertEqual([x["path"] for x in self.m.leftovers_json() if "android-" in x["path"]], [str(kept)])

    def test_chromebook_android_apps(self) -> None:
        self.assertEqual(self.m.parse_apps("Name: Zed\npackageName: org.zed\ncategories:\n\tx\nName: a\x1b[31m\npackageName: org.a\nName: bad\npackageName: org.b;id\nName: \npackageName: org.c\n"),
                         [{"package": "org.a", "name": "a[31m"}, {"package": "org.c", "name": "org.c"}, {"package": "org.zed", "name": "Zed"}])
        self.chromebook()
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "in_vm", return_value=mock.Mock(returncode=0, stdout="")) as inside:
            with self.assertRaisesRegex(self.m.Fail, "doesn't have Android apps"):
                self.m.cmd_apps("book", False)
            self.m.save_devices([self.m.find_device("book") | {"android_apps": True}])
            for bad in (None, "", "x", "-rf.x", "org.x;id", "org.x\n", "org..x", "a." + "b" * 200):
                with self.assertRaisesRegex(self.m.Fail, "Name the app"):
                    self.m.cmd_open_app("book", bad)
            for bad in (None, "", "0", "1,", "1;2", "-1", ",".join(["1"] * 65)):
                with self.assertRaisesRegex(self.m.Fail, "--apk-sizes"):
                    self.m.cmd_install_apk("book", bad)
            inside.assert_not_called()
            self.m.cmd_open_app("book", "com.android.vending")
            self.assertEqual(inside.call_args.args[1][-2:], ["open", "com.android.vending"])
            with mock.patch.object(self.m, "say") as said:
                inside.return_value = mock.Mock(returncode=0, stdout="already open\n")
                self.m.cmd_open_app("book", "org.x")
                self.assertIn("already open", said.call_args.args[0])       # the page then shows all windows
            inside.return_value = mock.Mock(returncode=1, stdout="Failure [INSTALL_FAILED_OLDER_SDK]\n", stderr="")
            with mock.patch.object(self.m.sys, "stdin"), self.assertRaisesRegex(self.m.Fail, "OLDER_SDK"):
                self.m.cmd_install_apk("book", "10,20")
            self.assertEqual(inside.call_args.args[1][-3:], ["install", "10", "20"])

    def test_chromebook_linux_updates(self) -> None:
        d, scripts = self.chromebook(), []
        with self.assertRaisesRegex(self.m.Fail, "Start book first"):
            self.m.cmd_update_linux("book")
        waiting = iter(["Inst a\nInst b\nConf a\n", "done", "", "Inst c\n"])
        with mock.patch.object(self.m, "in_vm_script", lambda d, script, timeout: scripts.append(script) or next(waiting)), \
                mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "stop") as stop, mock.patch.object(self.m, "start") as start:
            self.m.cmd_update_linux("book")
            self.assertEqual((len(scripts), stop.call_count, start.call_count), (3, 1, 1))
            self.assertEqual(self.m.device_json(d)["linux_updates"], 0)
            self.assertEqual(self.m.check_chromebooks()[0]["linux_updates"], 1)

    def test_chromebook_network_profile(self) -> None:
        self.chromebook()
        self.m.RUN.mkdir(parents=True, exist_ok=True)
        self.m.APP.mkdir(parents=True, exist_ok=True)
        self.m.NETFILTER.touch()
        self.m.filter_mark("book").touch()
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "in_vm_script") as inside, mock.patch.object(self.m, "adb_out") as adb:
            self.m.cmd_profile("book", "restricted")
            self.assertEqual(self.m.profile_file("book").stat().st_size, 2)   # what the filter reads
            self.assertEqual(inside.call_args.args[1].count("ss -K"), 2)      # open connections are cut, Android's too
            adb.assert_not_called()
            self.m.cmd_profile("book", "offline")
            self.assertEqual(self.m.device_json(self.m.find_device("book"))["profile"], "offline")
            inside.reset_mock()
            for refused in (lambda: self.m.cmd_update_linux("book"), lambda: self.m.cmd_extension("book", "b" * 32)):
                with self.assertRaisesRegex(self.m.Fail, "is Offline"):
                    refused()
            self.m.check_chromebooks()
            inside.assert_not_called()

    def test_chromebook_refuses_what_only_android_has(self) -> None:
        self.chromebook()
        for args in (["--upgrade", "book"], ["--rotate", "book"], ["--keyboard-on", "book"]):
            with self.assertRaisesRegex(self.m.Fail, "is a Chromebook"):
                self.m.dispatch(self.m.parser().parse_args(args))
        with self.assertRaisesRegex(self.m.Fail, "only change with a reset"):
            self.m.dispatch(self.m.parser().parse_args(["--name", "book", "--data-size", "30"]))
        self.assertEqual(self.m.images_in_use(), {f"34/{self.m.PLAYSTORE}"})

    def test_chromebook_downloads_are_checked_and_kept_while_needed(self) -> None:
        with mock.patch.object(self.m, "fetch", lambda url, dest, timeout=0: dest.write_bytes(b"other")), self.assertRaisesRegex(self.m.Fail, "checksum"):
            self.m.install_chromebook_parts()
        self.assertEqual(list(self.m.CHROMEOS.iterdir()), [])
        self.m.LIMA.mkdir()
        self.m.LINUX.touch()
        old = self.m.CHROMEOS / "chromeos-1.zip"
        old.touch()
        d = self.chromebook()
        self.assertEqual([x["path"] for x in self.m.leftovers_json()], [str(old)])
        self.m.save_devices([])   # removed without its data
        self.assertEqual({x["path"] for x in self.m.leftovers_json()}, {str(self.m.VMS / d["vm"]), str(old), str(self.m.LIMA), str(self.m.LINUX)})
        self.m.cmd_cleanup()
        self.assertEqual(self.m.leftovers_json(), [])

    def test_chromebook_says_when_rosetta_is_missing(self) -> None:
        a = self.m.parser().parse_args(["--device", "chromebook", "--name", "b"])
        with mock.patch.object(self.m, "RUN", Path("/tmp/r")), mock.patch.object(self.m, "VMS", Path("/tmp/v")), \
                mock.patch.object(self.m, "LINUX_ROSETTA", self.base / "none"), mock.patch.object(self.m, "install_chromebook_parts") as parts:
            with self.assertRaisesRegex(self.m.Fail, "--install-rosetta"):
                self.m.dispatch(a)
            parts.assert_not_called()

    def test_chromebook_name_must_fit_a_socket_path(self) -> None:
        a = self.m.parser().parse_args(["--device", "chromebook", "--name", "a" * 31])
        with mock.patch.object(self.m, "RUN", Path("/" + "x" * 70)), mock.patch.object(self.m, "install_chromebook_parts") as parts:
            with self.assertRaisesRegex(self.m.Fail, "shorter name"):
                self.m.dispatch(a)
            parts.assert_not_called()

    def test_forced_internal_dns_is_a_choice(self) -> None:
        said = "resolver #1\n  nameserver[0] : 192.0.2.8\n  nameserver[1] : 2001:db8::1\nresolver #2\n  nameserver[0] : 192.0.2.9\n"
        with mock.patch.object(self.m, "run", return_value=mock.Mock(stdout=said, returncode=0)), mock.patch.object(self.m, "dhcp_dns", return_value=["192.0.2.1"]):
            self.assertEqual((self.m.settings()["dns"], self.m.device_dns()), ("mac", ["192.0.2.8"]))   # a new install follows the Mac
            self.m.write_json(self.m.SETTINGS_FILE, {"tz": "UTC"})
            self.assertEqual((self.m.settings()["dns"], self.m.device_dns()), ("network", ["192.0.2.1"]))   # an older one stays as it was
            self.m.cmd_settings(None, None, "mac", False)
            self.assertEqual(self.m.device_dns(), ["192.0.2.8"])
            self.m.cmd_settings("UTC", None, None, False)
            self.assertEqual(self.m.settings()["dns"], "mac")
        c = self.m.vm_config({"name": "b", "vm": "cb1", "size": 20}, ["127.0.0.1"])
        self.assertEqual((c["dns"], c["hostResolver"]), ([], {"enabled": True}))

    def test_unknown_profile_closes_the_network(self) -> None:
        self.assertEqual(self.m.profile_of({}), "home")
        self.assertEqual(self.m.profile_of({"profile": "typo"}), "offline")

    def test_update_refuses_a_bad_checksum(self) -> None:
        self.m.APP.mkdir(parents=True)
        (self.m.APP / "updates.py").write_bytes((ROOT / "src/updates.py").read_bytes())
        self.m.VERSION, self.m.REPO_URL = "2026.01.01", "https://github.com/o/r"
        rel = {"tag_name": "v2026.02.02", "assets": [{"name": n, "browser_download_url": f"https://github.com/o/r/releases/download/v2026.02.02/{n}"}
                                                     for n in ("setup-android-emu-macos.sh", "SHA256SUMS.txt")]}
        script = b"echo hi\n"

        def fetch(url: str, dest: Path, timeout: int = 0) -> None:
            dest.write_bytes(script if url.endswith(".sh") else f"{digest}  setup-android-emu-macos.sh\n".encode())
        u = self.m.updates_module()
        with mock.patch.object(u, "gh_json", return_value=(rel, None)), mock.patch.object(self.m, "fetch", fetch), \
                mock.patch.object(self.m.subprocess, "Popen") as started:
            digest = "0" * 64
            with self.assertRaises(self.m.Fail):
                self.m.cmd_update_app()
            started.assert_not_called()
            self.assertEqual(list(self.base.glob(".update-*")), [])
            digest = self.m.hashlib.sha256(script).hexdigest()
            self.m.cmd_update_app()
            started.assert_called_once()
            self.assertTrue(started.call_args.kwargs["start_new_session"])

    def test_update_check_brings_the_release_notes(self) -> None:
        self.m.APP.mkdir(parents=True)
        (self.m.APP / "updates.py").write_bytes((ROOT / "src/updates.py").read_bytes())
        u = self.m.updates_module()
        for body, want in (("### Fixed\n- x", "### Fixed\n- x"), (None, ""), ("y" * 50_000, "y" * u.NOTES_MAX)):
            with mock.patch.object(u, "gh_json", return_value=({"tag_name": "v2026.02.02", "body": body}, None)):
                self.assertEqual(u.check_app("2026.02.02", "https://github.com/o/r")["notes"], want)

    def test_sdk_update_never_under_a_running_device(self) -> None:
        self.m.save_devices([self.dev])
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "install_sdk") as install:
            with self.assertRaises(self.m.Fail):
                self.m.cmd_update_sdk(False)
            install.assert_not_called()

    def test_break_glass_repairs_the_manager_and_hides_the_link(self) -> None:
        calls: list[Any] = []
        answers = iter([False, False, True])
        opened: list[str] = []

        def run(cmd: list[str], **kw: Any) -> Any:
            calls.append(cmd)
            if cmd[0] == "/usr/bin/open":
                page = Path(cmd[1])
                opened.append(page.read_text(encoding="utf-8"))
                self.assertEqual(page.stat().st_mode & 0o777, 0o600)
            return subprocess.CompletedProcess(cmd, 0, "tok\n", "")
        self.m.RUN.mkdir(parents=True)
        with mock.patch.object(self.m, "run", run), mock.patch.object(self.m, "manager_answers", lambda port: next(answers)), \
                mock.patch.object(self.m, "load_manager") as load, mock.patch.object(self.m.time, "sleep"):
            self.assertEqual(self.m.main(["--break-glass"]), 0)
        load.assert_called_once()
        self.assertIn("/rescue?token=tok", opened[0])
        self.assertFalse(any("token=" in x for c in calls for x in c))   # never in a process list
        self.assertFalse((self.m.RUN / "break-glass.html").exists())

    def test_window_setting(self) -> None:
        self.m.STATE.mkdir(parents=True)
        self.assertEqual(self.m.settings()["windows"], "minimized")
        for mode in ("hidden", "normal", "minimized"):
            self.assertEqual(self.m.main(["--windows", mode]), 0)
            self.assertEqual("-no-window" in self.m.emulator_args(self.dev, self.m.settings(), []), mode == "hidden")
            self.m.RUN.mkdir(parents=True, exist_ok=True)
            self.assertEqual(self.m.filter_env(self.dev, [])["AEMU_WINDOW"], mode)
        self.assertEqual(self.m.settings()["tz"], self.m.DEF_TZ)

    def test_address_must_be_this_macs(self) -> None:
        self.m.STATE.mkdir(parents=True)
        with mock.patch.object(self.m, "mac_addresses", return_value=["192.0.2.7"]), mock.patch.object(self.m, "make_cert"), \
                mock.patch.object(self.m, "restart_manager_later") as later:
            self.assertEqual(self.m.main(["--set-address", "--web-ui-ip", "192.0.2.8"]), 1)
            later.assert_not_called()
            self.assertEqual(self.m.settings()["webui_ip"], "127.0.0.1")
            self.assertEqual(self.m.main(["--set-address", "--web-ui-ip", "192.0.2.7"]), 0)
            with socket.socket() as taken:
                taken.bind(("127.0.0.1", 0))
                taken.listen()
                self.assertEqual(self.m.main(["--set-address", "--web-ui-ip", "127.0.0.1", "--web-ui-port", str(taken.getsockname()[1])]), 1)
            later.assert_called_once()
        self.assertEqual(self.m.settings()["webui_ip"], "192.0.2.7")

    def test_port_is_guarded_before_the_manager_starts(self) -> None:
        order: list[str] = []
        with mock.patch.object(self.m, "agent_unload", lambda label: order.append("unload")), \
                mock.patch.object(self.m, "agent_load", lambda plist, label: order.append(f"load {self.m.PORT_FILE.stat().st_size}")):
            self.m.load_manager({**self.m.settings(), "webui_port": 9443})
        self.assertEqual(order, ["unload", "load 9443"])

    def test_no_device_without_the_filter(self) -> None:
        with mock.patch.object(self.m, "has_image", return_value=True), self.assertRaises(self.m.Fail):
            self.m.start(self.dev)

    def install(self, *args: str) -> tuple[int, Any, Any]:
        names = ("install_scrcpy", "keychain_ensure", "make_cert", "install_agents", "cmd_licenses", "install_sdk")
        with mock.patch.multiple(self.m, needs_password=lambda s: False, mac_addresses=lambda: ["192.0.2.7"], **{n: mock.DEFAULT for n in names}) as did:
            return self.m.main(["--install", *args]), did["install_sdk"], did["cmd_licenses"]

    @unittest.skipUnless(MAC, "the installer checks for a Mac")
    def test_installing_over_it_leaves_the_sdk_alone(self) -> None:
        self.m.APP.mkdir(parents=True, exist_ok=True)
        (self.m.APP / "app.icns").touch()
        with mock.patch.object(self.m, "pick_image", return_value=f"37.2/{self.m.PLAYSTORE}"):
            code, sdk, licenses = self.install()   # nothing there yet
            self.assertEqual((code, sdk.call_count, licenses.call_count), (0, 1, 1))
        for tool in ("emulator", "platform-tools"):
            (self.m.SDK / tool).mkdir(parents=True)
            (self.m.SDK / tool / ".aemu-revision").write_text("1", encoding="utf-8")
        img = self.m.SDK / self.m.image_rel(self.m.image_of(self.dev))
        img.mkdir(parents=True)
        (img / "system.img").touch()
        self.m.save_devices([self.dev])
        code, sdk, licenses = self.install()       # an update, perhaps with the device running and no connection
        self.assertEqual((code, sdk.call_count, licenses.call_count), (0, 0, 0))

    @unittest.skipUnless(MAC, "the installer checks for a Mac")
    def test_install_refuses_an_address_that_isnt_this_macs(self) -> None:
        for ip, code in (("0.0.0.0", 1), ("192.0.2.8", 1)):
            self.assertEqual(self.install("--web-ui-ip", ip)[0], code, ip)
        self.assertEqual(self.m.settings()["webui_ip"], "127.0.0.1")

    def test_uninstall_stops_the_manager_first_and_survives_a_damaged_list(self) -> None:
        base = self.base / "android-emu"
        m = load(base)
        m.LOGS = self.base / "l" / "android-emu"
        for folder in (m.LOGS, m.DEVICE_AGENTS, m.STATE):
            folder.mkdir(parents=True)
        m.DEVICES_FILE.write_text("{damaged", encoding="utf-8")
        (m.DEVICE_AGENTS / "local.android-emu.device.phone-1.plist").touch()
        order: list[str] = []
        with mock.patch.object(m, "agent_unload", lambda label, timeout=0: order.append(f"{label.split('emu.')[1]} {base.exists()}")), \
                mock.patch.object(m, "keychain_delete"), mock.patch.object(m.os, "setsid"):
            self.assertEqual(m.main(["--uninstall", "--yes"]), 0)
        self.assertEqual(order, ["device.phone-1 True", "adb True", "autostart True", "manager True"])
        self.assertFalse(base.exists() or m.LOGS.exists())

    def test_locked_extensions(self) -> None:
        ext, store = "ddkjiahejlhfcafbddmgiahcphecmpfh", self.m.STORE_UPDATES
        self.m.STATE.mkdir(parents=True)
        self.m.save_devices([{**self.dev, "name": "desk", "type": "desktop"}, {**self.dev, "slot": 2}])
        noted, owner, sent, chrome = [""], ["com.afwsamples.testdpc"], [], ["runs"]

        def out(d: dict[str, Any], command: str, timeout: int = 20) -> str:
            sent.append(command)
            answers = {"am get-current-user": "10", "dpm list-owners": f"User 10: admin={owner[0]}/.X,ProfileOwner", "settings --user 10 get": noted[0],
                       "dumpsys activity": f"Set {int('Forcelist' in command)} app restrictions for com.android.chrome", "su 0 ls": f"Temp {ext}", "f=$( { pm path": chrome[0]}
            return next((v for k, v in answers.items() if command.startswith(k)), "")
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "adb_out", out), \
                mock.patch.object(self.m, "adb_shell", lambda d, command: sent.append(command)), mock.patch.object(self.m, "fetch") as fetch:
            self.m.cmd_lock_extension("desk", ext, None)
            self.assertTrue(any(f'\'ExtensionInstallForcelist=["{ext};{store}"]\'' in c for c in sent))
            url = "https://a.example/x?platform=ext&tenant=a%2Bb"
            self.m.cmd_lock_extension("desk", ext, url)
            policy = next(c for c in reversed(sent) if "set-app-restrictions" in c).split("'")[1]
            key, _, value = policy.partition("=")
            self.assertEqual(key, "ExtensionInstallForcelist")
            self.assertNotIn("=", value)   # Test DPC would cut it there
            self.assertEqual(json.loads(value), [f"{ext};{url}"])
            self.assertIn(f"settings --user 10 put secure aemu_locked_extensions '{ext};{url}'", sent)
            chrome[0], owner[0] = "lacks", ""   # the Play Store's build, on a desktop nothing manages yet
            sent.clear()
            for install in (lambda: self.m.cmd_lock_extension("desk", ext, None), lambda: self.m.cmd_extension("desk", ext)):
                with self.assertRaisesRegex(self.m.Fail, "Uninstall updates"):
                    install()
            self.assertFalse([c for c in sent if "set-app-restrictions" in c or "am start" in c or "dpm" in c])
            fetch.assert_not_called()
            chrome[0], owner[0] = "", "com.afwsamples.testdpc"   # couldn't tell: carry on
            self.m.cmd_lock_extension("desk", ext, None)
            for bad in ("http://a.example/x", "https://a.example/x' y", "https://a.example/;x", "file:///x"):
                with self.assertRaises(self.m.Fail):
                    self.m.cmd_lock_extension("desk", ext, bad)
            noted[0] = f"{ext};{store}"
            sent.clear()
            self.m.cmd_unlock_extension("desk", ext)
            self.assertIn("settings --user 10 delete secure aemu_locked_extensions", sent)
            with self.assertRaises(self.m.Fail):
                self.m.cmd_lock_extension("phone-1", ext, None)
            owner[0] = "com.other.dpc"   # another manager is left alone
            with self.assertRaisesRegex(self.m.Fail, "com.other.dpc"):
                self.m.cmd_lock_extension("desk", ext, None)
            fetch.assert_not_called()

    def test_which_chrome_runs_extensions(self) -> None:
        def apk(name: str, text: str) -> str:
            (self.base / name).write_text(text, encoding="utf-8")
            return str(self.base / name)
        full = apk("TrichromeLibrary.apk", "ExtensionInstallForcelist external_update_url")
        phone, small = apk("base.apk", "ExtensionInstallForcelist"), apk("Chrome.apk", "")
        phone_lib = apk("trichrome-phone.apk", "ExtensionInstallForcelist")
        hidden = f"Hidden system packages:\n    usesLibraryFiles:\n      {full}"
        for path, dump, said in ((small, f"    usesLibraryFiles:\n      {full}\n      {full}", "runs"),
                                 (phone, hidden, "lacks"), (small, f"      {phone_lib}\n{hidden}", "lacks"),
                                 (small, f"PCL[]{{PCL[/x.jar]#PCL[{full}]}}", "runs"),
                                 (phone, f"      {self.base}/trichrome-gone.apk", ""), ("", "", "")):
            fakes = 'pm() { echo "package:$P"; }; dumpsys() { echo "$D"; }; '
            p = subprocess.run(["/bin/sh", "-c", fakes + self.m.CHROME_CHECK], env={**os.environ, "P": path, "D": dump},
                               capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            self.assertEqual((p.stdout.strip(), p.stderr), (said, ""), dump)

    def test_rotate_goes_a_quarter_and_then_all_the_way_back(self) -> None:
        self.m.save_devices([self.dev, {**self.dev, "name": "desk", "type": "desktop", "slot": 2}])
        for now, turns in (("ROTATION_0", 1), ("ROTATION_90", 3), ("ROTATION_270", 3)):
            with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "adb_out", return_value=f"mCurrentRotation={now}"), \
                    mock.patch.object(self.m, "adb", return_value=subprocess.CompletedProcess([], 0, "OK", "")) as adb:
                self.m.cmd_rotate("phone-1")
                self.assertEqual(adb.call_count, turns, now)
                with self.assertRaises(self.m.Fail):
                    self.m.cmd_rotate("desk")

    def test_devices_start_by_themselves_only_if_asked(self) -> None:
        other = {**self.dev, "name": "phone-2", "slot": 2}
        self.m.save_devices([self.dev, other])
        self.m.device_agent(self.dev)
        agent = plistlib.loads(self.m.device_plist("phone-1").read_bytes())
        self.assertIs(agent["KeepAlive"], False)                                    # a crash doesn't restart it
        self.assertNotEqual(self.m.device_plist("phone-1").parent, self.m.AGENTS)   # and login doesn't start it
        started: list[Any] = []
        with mock.patch.object(self.m, "dhcp_dns", return_value=["192.0.2.1"]), \
                mock.patch.object(self.m, "cmd_service", lambda verb, name: started.append((verb, name))):
            self.m.cmd_autostart_run()
            self.assertEqual(started, [])
            self.m.cmd_autostart("phone-2", True)
            self.assertEqual(plistlib.loads(self.m.autostart_plist().read_bytes())["ProgramArguments"][1:], ["--autostart-run"])
            self.assertEqual(started, [])                                           # not now, at the next login
            self.m.cmd_autostart_run()
        self.assertEqual(started, [("start", "phone-2")])
        self.m.cmd_autostart("phone-2", False)
        self.assertFalse(self.m.autostart_plist().exists())

    def test_listing_versions_never_adds_a_device(self) -> None:
        with mock.patch.object(self.m, "cmd_versions") as versions, mock.patch.object(self.m, "cmd_add") as add:
            self.assertEqual(self.m.main(["--android-versions", "--device", "phone"]), 0)
        versions.assert_called_once_with("phone", False)
        add.assert_not_called()

    def test_keyboard_scripts_take_voice_typing_along(self) -> None:
        for script, verb in ((self.m.KEYBOARD_HIDE, "disable-user"), (self.m.KEYBOARD_SHOW, "enable")):
            subprocess.run(["/bin/sh", "-n"], input=script, text=True, check=True)
            self.assertIn(f"pm {verb} --user $U com.google.android.tts", script)
            self.assertIn("${MAIN%%/*}", script)

    def test_page_knows_keyboard_and_animations(self) -> None:
        self.m.RUN.mkdir(parents=True)
        self.m.save_devices([self.dev])
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "adb_shell"):
            self.m.cmd_keyboard("phone-1", False)
            self.m.cmd_animations("phone-1", False)
            shown = self.m.device_json(self.m.devices()[0])
            self.assertTrue(shown["keyboard_hidden"] and shown["animations_off"])
            self.m.cmd_keyboard("phone-1", True)
            self.assertFalse(self.m.device_json(self.m.devices()[0])["keyboard_hidden"])

    def test_keyboard_is_off_at_every_start(self) -> None:
        self.m.RUN.mkdir(parents=True)
        self.m.save_devices([self.dev])
        self.assertTrue(self.m.device_json(self.dev)["keyboard_hidden"])   # also for devices never asked
        sent: list[str] = []
        boots = iter(["", "1", "1"])
        mains = iter(["null", "a.b/.C"])   # the first try comes before Android has chosen a keyboard

        def adb_out(d: dict[str, Any], command: str, timeout: int = 20) -> str:
            sent.append(command)
            return next(boots) if "boot_completed" in command else next(mains) if "get secure aemu_keyboard_main" in command and command != self.m.KEYBOARD_HIDE else ""
        stop = mock.Mock(wait=lambda seconds: False)
        with mock.patch.object(self.m, "adb_out", adb_out):
            self.m.hide_keyboard(self.dev, stop)
            self.assertEqual(sent.count(self.m.KEYBOARD_HIDE), 2)
            sent.clear()
            self.m.keyboard_mark("phone-1").touch()   # turned on while it was starting
            self.m.hide_keyboard(self.dev, stop)
        self.assertEqual(sent, [])

    def test_old_log_is_put_aside(self) -> None:
        log = self.base / "x.log"
        self.m.trim_log(log)
        log.write_bytes(b"x" * 6_000_000)
        self.m.trim_log(log)
        self.assertFalse(log.exists())
        self.assertTrue((self.base / "x.old.log").exists())

    @unittest.skipUnless(MAC, "APFS clones")
    def test_snapshot_restore_clone_are_independent(self) -> None:
        (self.m.SDK / self.m.image_rel(self.m.image_of(self.dev))).mkdir(parents=True)
        (self.m.SDK / self.m.image_rel(self.m.image_of(self.dev)) / "system.img").touch()
        self.m.save_devices([self.dev])
        avd = self.m.avd_dir("phone-1")
        avd.mkdir(parents=True)
        (avd / "config.ini").write_text("AvdId=phone-1\n", encoding="utf-8")
        data = avd / "data"
        data.write_text("one", encoding="utf-8")
        (avd / "multiinstance.lock").touch()
        self.m.cmd_snapshot("phone-1", "s")
        data.write_text("two", encoding="utf-8")
        with mock.patch.object(self.m, "start"):
            self.m.cmd_clone("phone-1", "copy")
        data.write_text("three", encoding="utf-8")
        self.assertEqual((self.m.avd_dir("copy") / "data").read_text(encoding="utf-8"), "two")
        self.assertIn("AvdId=copy", (self.m.avd_dir("copy") / "config.ini").read_text(encoding="utf-8"))
        self.assertFalse((self.m.avd_dir("copy") / "multiinstance.lock").exists())
        self.m.cmd_restore("phone-1", "s")
        self.assertEqual(data.read_text(encoding="utf-8"), "one")
        self.assertEqual([d["slot"] for d in self.m.devices()], [1, 2])
        with self.assertRaises(self.m.Fail):
            self.m.cmd_restore("phone-1", "../x")
        data.write_text("four", encoding="utf-8")              # a restore that fails changes nothing
        with mock.patch.object(self.m, "stage_json", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            self.m.cmd_restore("phone-1", "s")
        self.assertEqual((data.read_text(encoding="utf-8"), list(self.m.avd_home("phone-1").glob("restore.*"))), ("four", []))
        with mock.patch.object(self.m, "write_json", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            self.m.cmd_snapshot("phone-1", "half")
        self.assertFalse((self.m.SNAPSHOTS / "phone-1/half").exists())   # nor does a snapshot leave half of one

    def renamable(self) -> Path:
        (self.m.SDK / self.m.image_rel(self.m.image_of(self.dev))).mkdir(parents=True)
        (self.m.SDK / self.m.image_rel(self.m.image_of(self.dev)) / "system.img").touch()
        self.m.save_devices([{**self.dev, "profile": "outside", "autostart": True}])
        self.m.prepare_avd(self.dev)
        avd = self.m.avd_dir("phone-1")
        (avd / "data").write_text("one", encoding="utf-8")
        (avd / "hardware-qemu.ini").write_text("old paths", encoding="utf-8")
        self.m.LOGS.mkdir(parents=True, exist_ok=True)
        (self.m.LOGS / "phone-1.log").write_text("log", encoding="utf-8")
        self.m.cmd_snapshot("phone-1", "s")
        self.m.device_plist("phone-1").parent.mkdir(parents=True, exist_ok=True)
        self.m.device_plist("phone-1").touch()
        return avd

    def test_rename_takes_everything_along(self) -> None:
        self.renamable()
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "start") as start:
            self.m.cmd_rename("phone-1", "work")
        self.assertEqual(start.call_args.args[0]["name"], "work")
        d = self.m.find_device("work")
        self.assertEqual((d["profile"], d["autostart"], d["slot"], len(self.m.devices())), ("outside", True, 1, 1))
        avd = self.m.avd_dir("work")
        self.assertEqual(((avd / "data").read_text(encoding="utf-8"), (self.m.LOGS / "work.log").read_text(encoding="utf-8")), ("one", "log"))
        cfg = self.m.read_ini(avd / "config.ini")
        self.assertEqual((cfg["AvdId"], cfg["avd.ini.displayname"]), ("work", "work"))
        self.assertEqual(self.m.read_ini(self.m.avd_home("work") / "work.ini")["path"], str(avd))
        self.assertFalse((avd / "hardware-qemu.ini").exists())
        self.assertEqual([p for p in self.base.rglob("*phone-1*")], [])   # nothing keeps the old name
        self.assertEqual(self.m.leftovers_json(), [])                      # and Clean up doesn't offer its data
        (avd / "data").write_text("two", encoding="utf-8")
        self.m.cmd_restore("work", "s")                                    # a snapshot from before the rename
        self.m.prepare_avd(d)                                              # as every start does
        self.assertEqual(((avd / "data").read_text(encoding="utf-8"), self.m.read_ini(avd / "config.ini")["AvdId"]), ("one", "work"))

    def test_rename_all_or_nothing(self) -> None:
        avd = self.renamable()
        for bad in (None, "", "phone-1", "../x", "Work", "a" * 32):
            with self.assertRaises(self.m.Fail):
                self.m.cmd_rename("phone-1", bad)
        for left in (self.m.DEVICES / "old", self.m.SNAPSHOTS / "older"):   # data of a removed device isn't mixed in
            left.mkdir(parents=True)
            with self.assertRaisesRegex(self.m.Fail, "earlier old"):
                self.m.cmd_rename("phone-1", left.name)
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "start") as start, \
                mock.patch.object(self.m, "save_devices", side_effect=OSError(28, "No space left on device")), self.assertRaisesRegex(self.m.Fail, "No space"):
            self.m.cmd_rename("phone-1", "work")
        self.assertEqual(start.call_args.args[0]["name"], "phone-1")
        self.assertEqual(((avd / "data").read_text(encoding="utf-8"), len(self.m.snapshots("phone-1"))), ("one", 1))
        self.assertTrue((self.m.LOGS / "phone-1.log").exists())
        self.assertEqual([p for p in self.base.rglob("*work*")], [])

    def test_chromebook_snapshots_and_clone(self) -> None:
        d = self.chromebook(extensions={"a" * 32: "https://x.example/"})
        vm = self.m.VMS / "cb1"
        with self.assertRaisesRegex(self.m.Fail, "start it once"):
            self.m.cmd_snapshot("book", "s")
        for part in ("disk", "vz-efi", "ssh.known_hosts"):
            (vm / part).write_text("one", encoding="utf-8")
        self.m.note_vm_info(d, build="7", version="1.2.3")
        (vm / "ha.sock.txt").write_text("of this run only", encoding="utf-8")
        self.m.cmd_snapshot("book", "s")
        self.assertEqual({p.name for p in (self.m.SNAPSHOTS / "book/s/vm").iterdir()}, set(self.m.VM_STATE))
        self.assertEqual([(s["name"], s["android"]) for s in self.m.device_json(d)["snapshots"]], [("s", "ChromeOS 1.2.3")])
        # everything is different afterwards, as after a reset
        for part in ("disk", "ssh.known_hosts"):
            (vm / part).write_text("two", encoding="utf-8")
        (vm / "aemu.json").unlink()
        devs = self.m.devices()
        devs[1].update(size=40, extensions={})
        self.m.save_devices(devs)
        with mock.patch.object(self.m, "ensure_image") as image:
            self.m.cmd_restore("book", "s")
            image.assert_not_called()
        back = self.m.find_device("book")
        self.assertEqual([(vm / part).read_text(encoding="utf-8") for part in ("disk", "vz-efi", "ssh.known_hosts")], ["one"] * 3)
        self.assertEqual((back["size"], back["extensions"], self.m.vm_info(back)["version"]), (20, {"a" * 32: "https://x.example/"}, "1.2.3"))
        self.assertEqual(list(vm.glob("restore.*")), [])
        (vm / "disk").write_text("three", encoding="utf-8")
        (vm / "vz-efi").unlink()                               # a restore that fails changes nothing, whenever it fails
        now, real = {p.name: p.read_bytes() for p in vm.iterdir()}, os.replace
        for good in (0, 1, 2, 3, 4, 5, 6, 99):                 # 7 moves; the last time, only saving the list fails
            left = [good]

            def replace(a: Any, b: Any) -> None:
                if "restore." in f"{a}{b}" and ".copy-" not in str(a):
                    left[0] -= 1
                    if left[0] == -1:
                        raise OSError(5, "Input/output error")
                if b == self.m.DEVICES_FILE:
                    raise OSError(28, "No space")
                real(a, b)
            with mock.patch.object(self.m.os, "replace", replace), self.assertRaises(OSError):
                self.m.cmd_restore("book", "s")
            self.assertEqual({p.name: p.read_bytes() for p in vm.iterdir()}, now, good)
        self.m.cmd_restore("book", "s")
        self.assertEqual(self.m.images_in_use(), {f"34/{self.m.PLAYSTORE}"})   # Clean up isn't confused by it
        with mock.patch.object(self.m, "limactl", side_effect=lambda a, **k: (self.m.VMS / a[2]).mkdir() or mock.Mock(returncode=0)) as lima, mock.patch.object(self.m, "start") as start:
            self.m.cmd_clone("book", "twin")
        self.assertEqual(lima.call_args.args[0], ["clone", "cb1", "cb2"])
        twin = self.m.find_device("twin")
        self.assertEqual((twin["vm"], twin["slot"], twin["autostart"], twin["extensions"], self.m.vm_info(twin)["build"]), ("cb2", 3, False, {"a" * 32: "https://x.example/"}, "7"))
        self.assertEqual(start.call_args.args[0]["name"], "twin")
        with mock.patch.object(self.m, "limactl", return_value=mock.Mock(returncode=1, stderr="no space")), self.assertRaisesRegex(self.m.Fail, "no space"):
            self.m.cmd_clone("book", "third")
        self.assertEqual([x["name"] for x in self.m.devices()], ["phone-1", "book", "twin"])
        self.m.cmd_remove("book", True)
        self.assertFalse((self.m.SNAPSHOTS / "book").exists() or vm.exists())

    def test_starting_at_login_is_a_choice(self) -> None:
        self.m.AGENTS.mkdir(parents=True)
        for name in ("manager", "adb"):
            (self.m.AGENTS / f"{self.m.LABEL}.{name}.plist").write_text(name, encoding="utf-8")
        where = lambda: {p.parent.name for p in self.base.rglob("*.plist")}   # noqa: E731
        self.assertTrue(self.m.status_json()["webui"]["login"])
        with mock.patch.object(self.m, "agent_unload") as stop:
            self.m.cmd_login(False)
            stop.assert_not_called()                                         # what runs keeps running
        self.assertEqual(where(), {self.m.DEVICE_AGENTS.name})                 # macOS looks only in LaunchAgents
        self.assertEqual((self.m.status_json()["webui"]["login"], self.m.status_json()["webui"]["installed"]), (False, True))
        with mock.patch.object(self.m, "agent_load") as load, mock.patch.object(self.m, "agent_unload"):
            self.m.load_manager(self.m.settings())                             # an update or a restart doesn't turn it on again
        self.assertEqual({c.args[0].parent for c in load.call_args_list}, {self.m.DEVICE_AGENTS})
        self.assertEqual(where(), {self.m.DEVICE_AGENTS.name})
        with mock.patch.object(self.m, "agent_load") as load, mock.patch.object(self.m, "agent_state", return_value={"loaded": False, "pid": None}), \
                mock.patch.object(self.m, "agent_unload"), mock.patch.object(self.m, "has_image", return_value=True):
            self.m.NETFILTER.parent.mkdir(parents=True, exist_ok=True)
            self.m.NETFILTER.touch()
            self.m.start(self.dev)                                             # a device that starts with the Mac needs adb
            self.assertEqual([c.args[1].rsplit(".", 1)[-1] for c in load.call_args_list], ["adb", "phone-1"])
        (self.m.DEVICE_AGENTS / f"{self.m.LABEL}.device.phone-1.plist").unlink()
        self.m.write_json(self.m.SETTINGS_FILE, {**self.m.settings(), "login": "on"})
        self.m.status_json()                                                   # only looks: the page asks all the time
        self.assertEqual(where(), {self.m.DEVICE_AGENTS.name})
        self.m.cmd_login(True)
        self.assertEqual((where(), len(list(self.m.AGENTS.glob("*.plist")))), ({self.m.AGENTS.name}, 2))

    def test_the_app_and_its_shortcut(self) -> None:
        (self.base / "Desktop").mkdir()
        self.m.APP.mkdir(parents=True)
        (self.m.APP / "app.icns").write_bytes(b"icns")
        app, link = self.base / "Applications" / self.m.APP_NAME, self.base / "Desktop" / self.m.APP_NAME
        self.m.cmd_shortcut(True)
        self.m.cmd_shortcut(True)
        self.assertEqual((link.resolve(), self.m.status_json()["webui"]["shortcut"]), (app.resolve(), True))
        script = app / "Contents/MacOS/open"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(shlex.split(script.read_text(encoding="utf-8").splitlines()[1]), ["exec", str(self.m.BIN), "--open"])
        self.m.make_app()                                      # an update keeps the shortcut
        self.assertTrue(link.exists())
        self.m.cmd_shortcut(False)
        self.assertEqual((link.is_symlink(), app.exists()), (False, True))
        link.mkdir()                                           # someone else's
        with self.assertRaisesRegex(self.m.Fail, "something else"):
            self.m.cmd_shortcut(True)
        self.m.remove_app()
        self.assertEqual((link.exists(), app.exists()), (True, False))
        (app / "Contents").mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
        self.m.remove_app()
        self.assertTrue(app.exists())
        with self.assertRaisesRegex(self.m.Fail, "something else"):
            self.m.make_app()
        self.m.shutil.rmtree(app)
        theirs = self.base / "theirs.app"                      # a link to an app that only says it is ours
        (theirs / "Contents").mkdir(parents=True)
        (theirs / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": f"{self.m.LABEL}.app"}))
        app.symlink_to(theirs)
        self.assertFalse(self.m.our_app(app))
        with self.assertRaisesRegex(self.m.Fail, "something else"):
            self.m.make_app()

    def test_only_our_own_manager_counts(self) -> None:
        def serve(name: str, answer: bytes = b"ok") -> int:
            """A server with a certificate of its own, as the manager makes one."""
            crt, key = self.base / f"{name}.crt", self.base / f"{name}.key"
            subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=android-emu", "-keyout", str(key), "-out", str(crt)],
                           check=True, capture_output=True)

            class Page(http.server.BaseHTTPRequestHandler):
                def do_GET(self) -> None:   # noqa: N802
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(answer)

                def log_message(self, *_: Any) -> None:
                    pass
            server = http.server.HTTPServer(("127.0.0.1", 0), Page)
            server.handle_error = lambda *_: None              # type: ignore[method-assign]   # the client hangs up on a stranger
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(crt, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            return int(server.server_address[1])
        self.base.mkdir(parents=True, exist_ok=True)
        self.m.TLS.mkdir(parents=True, exist_ok=True)
        ours, stranger = serve("ours"), serve("stranger")
        self.assertFalse(self.m.manager_answers(ours))         # no certificate of ours yet
        (self.m.TLS / "web-ui.crt").write_bytes((self.base / "ours.crt").read_bytes())
        self.assertTrue(self.m.manager_answers(ours))
        self.assertFalse(self.m.manager_answers(stranger))     # it says ok too, but it took the port
        (self.m.TLS / "web-ui.crt").write_bytes((self.base / "stranger.crt").read_bytes())
        self.assertFalse(self.m.manager_answers(1))

    def test_an_install_waits_for_its_turn(self) -> None:
        held = self.m.Lock().__enter__()
        with self.assertRaisesRegex(self.m.Fail, "Another change"):
            self.m.Lock().__enter__()
        threading.Timer(0.3, held.__exit__).start()
        with self.m.Lock(wait=20):
            self.assertTrue(self.m.is_busy())

    def test_a_new_name_is_free_and_not_one_of_ours(self) -> None:
        self.chromebook()
        (self.m.SNAPSHOTS / "old").mkdir(parents=True)         # of a Chromebook removed without its data
        (self.m.SNAPSHOTS / "chromebook-1").mkdir()
        for name in ("old", "book", "all", "manager", "adb", "autostart", "update", "No", ""):
            for ask in (lambda n: self.m.cmd_rename("book", n), lambda n: self.m.checked_new_name(n, self.m.devices())):
                with self.assertRaises(self.m.Fail, msg=name):
                    ask(name)
        with self.assertRaisesRegex(self.m.Fail, "earlier old"):
            self.m.cmd_clone("book", "old")
        with self.assertRaisesRegex(self.m.Fail, "earlier old"):
            self.m.cmd_add("chromebook", argparse.Namespace(android=None, android_apps=None, name="old", memory=None))
        self.assertEqual(self.m.new_device_name("chromebook", None, self.m.devices()), "chromebook-2")

    def test_opening_starts_the_manager_only_if_needed(self) -> None:
        for answers, starts in (([True], 0), ([False, False, True], 1)):
            with mock.patch.object(self.m, "manager_answers", side_effect=answers), mock.patch.object(self.m, "load_manager") as load, \
                    mock.patch.object(self.m, "run") as run, mock.patch.object(self.m.time, "sleep"):
                self.m.cmd_open()
            self.assertEqual((load.call_count, run.call_args.args[0]), (starts, ["/usr/bin/open", "https://127.0.0.1:8443/local"]))
        with mock.patch.object(self.m, "manager_answers", return_value=False), mock.patch.object(self.m, "load_manager", side_effect=self.m.Fail("no")), \
                mock.patch.object(self.m, "run") as run, self.assertRaises(self.m.Fail):
            self.m.cmd_open()
        self.assertIn("display alert", " ".join(run.call_args.args[0]))   # the app has no window to show it in

    def test_a_new_version_is_told_once(self) -> None:
        with mock.patch.object(self.m, "run", return_value=mock.Mock(returncode=0, stderr="")) as run:
            self.m.cmd_tell_update("2027.01.05")
            self.m.cmd_tell_update("2027.01.05")
            self.assertEqual(run.call_count, 1)
            self.assertIn("2027.01.05", run.call_args.args[0][-1])   # as an argument, never as part of the script
            self.m.cmd_settings(None, None, None, False, "off")
            self.m.cmd_tell_update("2027.01.06")
            self.assertEqual(run.call_count, 1)
            self.m.cmd_settings(None, None, None, False, "on")
            self.m.cmd_tell_update("2027.01.06")
            self.assertEqual(run.call_count, 2)
            for bad in ('1" & (do shell script "id")', "2027.01.05\n", ""):
                with self.assertRaises(self.m.Fail):
                    self.m.cmd_tell_update(bad)
        with mock.patch.object(self.m, "run", return_value=mock.Mock(returncode=1, stderr="no")), self.assertRaises(self.m.Fail):
            self.m.cmd_tell_update("2027.01.07")
        self.assertEqual(self.m.read_json(self.m.TOLD_FILE, {})["version"], "2027.01.06")   # tried again at the next check

    def test_rename_a_chromebook(self) -> None:
        self.chromebook(extensions={"a" * 32: "https://x.example/"})
        self.m.cmd_rename("book", "school")
        d = self.m.find_device("school")
        self.assertEqual((d["vm"], d["extensions"]), ("cb1", {"a" * 32: "https://x.example/"}))
        self.assertIn("screen-school.sock", self.m.vm_config(d, ["10.0.0.53"])["portForwards"][0]["hostSocket"])
        self.assertTrue((self.m.VMS / "cb1/lima.yaml").exists())

    @unittest.skipUnless(MAC, "the installer checks for a Mac")
    def test_install_opens_loopback_ip_and_skips_image_on_existing_install(self) -> None:
        self.m.APP.mkdir(parents=True, exist_ok=True)
        (self.m.APP / "app.icns").touch()
        for tool in ("emulator", "platform-tools"):
            (self.m.SDK / tool).mkdir(parents=True)
            (self.m.SDK / tool / ".aemu-revision").write_text("1", encoding="utf-8")
        # Existing install with no Android devices or images (e.g. Chromebook-only setup)
        self.m.write_json(self.m.SETTINGS_FILE, {"tz": "UTC"})
        self.m.DEVICE_AGENTS.mkdir(parents=True, exist_ok=True)
        manager = self.m.DEVICE_AGENTS / f"{self.m.LABEL}.manager.plist"
        manager.touch()
        names = ("install_scrcpy", "keychain_ensure", "make_cert", "install_agents", "cmd_licenses", "install_sdk")
        with mock.patch.multiple(self.m, needs_password=lambda s: False, mac_addresses=lambda: ["192.0.2.7"], **{n: mock.DEFAULT for n in names}) as did, \
                mock.patch.object(self.m, "pick_image", side_effect=AssertionError("should not pick image")):
            self.assertEqual(self.m.main(["--install"]), 0)
            self.assertEqual((did["install_sdk"].call_count, did["cmd_licenses"].call_count), (0, 0))
            manager.unlink()   # a first install that broke off: it is still the first
            with self.assertRaisesRegex(AssertionError, "should not pick"):
                self.m.main(["--install"])
            manager.touch()
        # First-time setup opens https://127.0.0.1:<port>/ (never localhost)
        with mock.patch.multiple(self.m, needs_password=lambda s: True, mac_addresses=lambda: ["192.0.2.7"], **{n: mock.DEFAULT for n in names}), \
                mock.patch.object(self.m.sys.stdin, "isatty", return_value=True), mock.patch.object(self.m, "run") as run:
            self.assertEqual(self.m.main(["--install"]), 0)
        run.assert_called_once_with(["/usr/bin/open", "https://127.0.0.1:8443/"], timeout=15)

    def test_restore_journal_recovers_after_crash(self) -> None:
        # 1. Android crash between moving live AVD to restore.old and moving restore.new into place
        self.m.save_devices([self.dev])
        avd = self.m.avd_dir("phone-1")
        avd.mkdir(parents=True)
        (avd / "config.ini").write_text("old", encoding="utf-8")
        old, new = self.m.avd_home("phone-1") / "restore.old", self.m.avd_home("phone-1") / "restore.new"
        new.mkdir()
        (new / "config.ini").write_text("snap", encoding="utf-8")
        os.replace(avd, old)
        staged = self.m.stage_json(self.m.DEVICES_FILE, [{**self.dev, "size": 99}])
        self.m.write_json(self.m.RESTORE_JOURNAL, {
            "new": str(new), "old": str(old), "staged": str(staged),
            "parts": [{"here": str(avd), "there": str(new), "kept": str(old), "had_here": True}],
        })
        with self.m.Lock():
            self.assertEqual((avd / "config.ini").read_text(encoding="utf-8"), "old")
            self.assertFalse(old.exists() or new.exists() or staged.exists() or self.m.RESTORE_JOURNAL.exists())
        # 2. Chromebook crash mid-loop with partial swap
        book = self.chromebook()
        vm = self.m.VMS / book["vm"]
        old_vm, new_vm = vm / "restore.old", vm / "restore.new"
        old_vm.mkdir()
        new_vm.mkdir()
        (vm / "disk").write_text("snap-disk", encoding="utf-8")
        (old_vm / "disk").write_text("old-disk", encoding="utf-8")
        (old_vm / "vz-efi").write_text("old-efi", encoding="utf-8")
        (new_vm / "ssh.known_hosts").write_text("snap-ssh", encoding="utf-8")
        (vm / "aemu.json").write_text("old-info", encoding="utf-8")
        staged = self.m.stage_json(self.m.DEVICES_FILE, [self.dev, {**book, "size": 40}])
        self.m.write_json(self.m.RESTORE_JOURNAL, {
            "new": str(new_vm), "old": str(old_vm), "staged": str(staged),
            "parts": [
                {"here": str(vm / "disk"), "there": str(new_vm / "disk"), "kept": str(old_vm / "disk"), "had_here": True},
                {"here": str(vm / "vz-efi"), "there": str(new_vm / "vz-efi"), "kept": str(old_vm / "vz-efi"), "had_here": True},
                {"here": str(vm / "aemu.json"), "there": str(new_vm / "aemu.json"), "kept": str(old_vm / "aemu.json"), "had_here": True},
                {"here": str(vm / "ssh.known_hosts"), "there": str(new_vm / "ssh.known_hosts"), "kept": str(old_vm / "ssh.known_hosts"), "had_here": False},
            ],
        })
        (vm / "ssh.known_hosts").write_text("snap-ssh", encoding="utf-8")
        with self.m.Lock():
            self.assertEqual((vm / "disk").read_text(encoding="utf-8"), "old-disk")
            self.assertEqual((vm / "vz-efi").read_text(encoding="utf-8"), "old-efi")
            self.assertEqual((vm / "aemu.json").read_text(encoding="utf-8"), "old-info")
            self.assertFalse((vm / "ssh.known_hosts").exists())
            self.assertFalse(old_vm.exists() or new_vm.exists() or staged.exists() or self.m.RESTORE_JOURNAL.exists())
        # 3. Post-commit crash (devices.json already replaced, staged gone): finishes cleanup without rolling back
        old.mkdir()
        (old / "config.ini").write_text("stale", encoding="utf-8")
        (avd / "config.ini").write_text("committed", encoding="utf-8")
        self.m.write_json(self.m.RESTORE_JOURNAL, {
            "new": str(new), "old": str(old), "staged": str(self.m.STATE / ".tmp-gone"),
            "parts": [{"here": str(avd), "there": str(new), "kept": str(old), "had_here": True}],
        })
        with self.m.Lock():
            self.assertEqual((avd / "config.ini").read_text(encoding="utf-8"), "committed")
            self.assertFalse(old.exists() or self.m.RESTORE_JOURNAL.exists())

    def test_enospc_helpers_and_restore_rollback(self) -> None:
        # write_plist preserves existing plist and leaves no temp file on failure
        plist = self.base / "agent.plist"
        self.m.write_plist(plist, "lbl", ["/bin/true"], self.base / "a.log", False)
        before = plist.read_bytes()
        with mock.patch.object(self.m.plistlib, "dump", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            self.m.write_plist(plist, "lbl2", ["/bin/false"], self.base / "a.log", False)
        self.assertEqual(plist.read_bytes(), before)
        self.assertEqual(list(self.base.glob(".tmp-*")), [])
        # paused() preserves the original error if restart fails while unwinding
        with mock.patch.object(self.m, "device_state", return_value="active"), mock.patch.object(self.m, "stop"), \
                mock.patch.object(self.m, "start", side_effect=OSError(28, "No space")), mock.patch.object(self.m, "say") as said:
            with self.assertRaisesRegex(self.m.Fail, "restore failed"):
                with self.m.paused(self.dev):
                    raise self.m.Fail("restore failed")
            said.assert_called_once()
        # put_back cleans restore.new if old.mkdir() fails with ENOSPC
        book = self.chromebook()
        vm = self.m.VMS / book["vm"]
        (vm / "disk").write_text("one", encoding="utf-8")
        (vm / "aemu.json").write_text("{}", encoding="utf-8")
        snap = self.m.snapshot_dir("book", "s")
        (snap / "vm").mkdir(parents=True)
        (snap / "vm/disk").write_text("snap", encoding="utf-8")
        (snap / "vm/aemu.json").write_text("{}", encoding="utf-8")
        self.m.write_json(snap / "meta.json", {"type": "chromebook", "size": 20})

        def fake_copy(src: Path, dst: Path) -> None:
            os.makedirs(dst)
            (dst / "disk").write_text("snap", encoding="utf-8")
            (dst / "aemu.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(self.m, "copy_vm", fake_copy), mock.patch.object(Path, "mkdir", side_effect=OSError(28, "No space")):
            with self.assertRaises(OSError):
                self.m.put_back(book, "s", self.m.devices())
        self.assertFalse((vm / "restore.new").exists())
        # put_back restores in-memory d and keeps journal/old if rollback os.replace also hits ENOSPC
        real_replace = os.replace
        fail_next = [False]

        def flaky_replace(a: Any, b: Any) -> None:
            if fail_next[0] or b == self.m.DEVICES_FILE:
                fail_next[0] = True
                raise OSError(28, "No space")
            real_replace(a, b)
        book_copy = dict(book)
        with mock.patch.object(self.m, "copy_vm", fake_copy), mock.patch.object(self.m.os, "replace", flaky_replace), \
                mock.patch.object(self.m, "say"):
            with self.assertRaises(OSError):
                self.m.put_back(book_copy, "s", [self.dev, book_copy])
        self.assertEqual(book_copy, book)
        self.assertTrue(self.m.RESTORE_JOURNAL.exists() and (vm / "restore.old").exists())
        with mock.patch.object(self.m, "_rollback_restore", side_effect=OSError(28, "No space")):
            with self.assertRaisesRegex(self.m.Fail, "make room"), self.m.Lock():
                pass
            self.m.cmd_cleanup()   # which can make room, still works
        self.assertFalse((vm / "restore.new").exists())

    def test_lock_inherit_shared_busy_and_errno(self) -> None:
        # Inherited lock fd is reused, env var popped, non-inheritable, and released on exit
        self.m.STATE.mkdir(parents=True, exist_ok=True)
        with open(self.m.LOCK_FILE, "a+", encoding="utf-8") as raw:
            self.m.fcntl.flock(raw.fileno(), self.m.fcntl.LOCK_EX | self.m.fcntl.LOCK_NB)
            dup = os.dup(raw.fileno())
        os.set_inheritable(dup, True)
        with mock.patch.dict(os.environ, {"AEMU_LOCK_FD": str(dup)}):
            with self.m.Lock(wait=5, inherit=True):
                self.assertNotIn("AEMU_LOCK_FD", os.environ)
                self.assertFalse(os.get_inheritable(dup))
                self.assertTrue(self.m.is_busy())
        self.assertFalse(self.m.is_busy())
        # Shared lock probe does not block another shared lock or cause false busy
        with open(self.m.LOCK_FILE, "rb") as sh:
            self.m.fcntl.flock(sh.fileno(), self.m.fcntl.LOCK_SH | self.m.fcntl.LOCK_NB)
            self.assertFalse(self.m.is_busy())
            # Lock() rides out a brief shared lock
            threading.Timer(0.05, lambda: self.m.fcntl.flock(sh.fileno(), self.m.fcntl.LOCK_UN)).start()
            with self.m.Lock():
                self.assertTrue(self.m.is_busy())
        # Non-contention OSError raises immediately instead of waiting/wrapping as Fail
        with mock.patch.object(self.m.fcntl, "flock", side_effect=OSError(self.m.errno.EACCES, "denied")):
            with self.assertRaises(OSError) as ctx:
                with self.m.Lock(wait=60):
                    pass
            self.assertEqual(ctx.exception.errno, self.m.errno.EACCES)
        # Waiting lock tells the user
        held = self.m.Lock().__enter__()
        threading.Timer(0.05, held.__exit__).start()
        with mock.patch.object(self.m, "say") as said:
            with self.m.Lock(wait=2):
                pass
        said.assert_called_once_with("Waiting for another change to finish...")
        # Clean up leaves a running download alone, and a part is fetched once
        with self.m.parts_lock(wait=True), self.assertRaisesRegex(self.m.Fail, "still running"):
            self.m.cmd_cleanup()
        with mock.patch.object(self.m, "fetch_part", side_effect=lambda what, url, sha, dest: (dest.parent.mkdir(parents=True), dest.touch())) as fetched:
            self.m.install_part("x", "https://x.example/", "", self.m.CHROMEOS / "x")
            self.m.install_part("x", "https://x.example/", "", self.m.CHROMEOS / "x")
        self.assertEqual(fetched.call_count, 1)

    def test_an_apk_on_its_way_into_android(self) -> None:
        sh = (ROOT / "src/macos/chromebook.sh").read_text(encoding="utf-8")
        ctl, bin_dir, log = self.base / "ctl.py", self.base / "bin", self.base / "log"
        ctl.write_text(sh.split("<<'CTL'\n", 1)[1].split("\nCTL\n", 1)[0], encoding="utf-8")
        bin_dir.mkdir()
        (bin_dir / "waydroid").write_text(f"""#!/bin/sh
echo "$*" >> "{log}"
case "$*" in
  *getprop*) echo 1 ;;
  *install-create*) echo "Success: created install session [77]" ;;
  *install-write*) head -c 300000 /dev/zero | tr '\\0' X; [ "$(wc -c)" -eq 100 ] ;;
esac
""", encoding="utf-8")
        (bin_dir / "waydroid").chmod(0o700)
        for sent, said in ((100, b"XXX"), (10, b"The file broke off before its end.")):   # it says a lot before it reads anything
            log.unlink(missing_ok=True)
            p = subprocess.run([sys.executable, "-I", str(ctl), "install", "100"], input=b"x" * sent, capture_output=True, timeout=20,
                               env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"})
            self.assertEqual((p.returncode, p.stdout[:len(said)]), (1, said), p.stderr)
            self.assertIn("install-abandon 77", log.read_text(encoding="utf-8").splitlines()[-1])

    def test_install_sh_locks_and_swaps_safely(self) -> None:
        text = (ROOT / "src/macos/install.sh").read_text(encoding="utf-8")
        lock_pos = text.index("fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)")
        pip_pos = text.index("-m pip install")
        py_swap_pos = text.index('mv "$tmp/python" "$BASE/python"')
        app_swap_pos = text.index('mv "$tmp/app" "$BASE/app"')
        bin_mv_pos = text.index('mv "$tmp/aemu" "$BASE/bin/aemu"')
        exec_pos = text.index('AEMU_LOCK_FD=9 exec "$BASE/bin/aemu" --install "$@"')
        self.assertLess(lock_pos, pip_pos)
        self.assertLess(pip_pos, py_swap_pos)
        self.assertLess(py_swap_pos, app_swap_pos)
        self.assertLess(app_swap_pos, bin_mv_pos)
        self.assertLess(bin_mv_pos, exec_pos)
        self.assertIn('mv "$BASE/python" "$BASE/python.old"', text)
        self.assertNotIn('rm -rf "$BASE/python"', text)
        self.assertNotIn('> "$BASE/bin/aemu"', text)

    def test_mutating_commands_hold_lock(self) -> None:
        # cmd_open re-reads settings and re-checks manager_answers inside Lock
        self.m.write_json(self.m.SETTINGS_FILE, {"webui_port": 8443})
        seen_ports: list[int] = []

        def fake_answers(p: int) -> bool:
            seen_ports.append(p)
            if len(seen_ports) == 1:
                self.m.write_json(self.m.SETTINGS_FILE, {"webui_port": 9443})
                return False
            return True
        with mock.patch.object(self.m, "manager_answers", side_effect=fake_answers), \
                mock.patch.object(self.m, "load_manager") as load_mgr, mock.patch.object(self.m, "run") as run:
            self.m.cmd_open()
        load_mgr.assert_not_called()
        self.assertEqual(seen_ports[:2], [8443, 9443])
        run.assert_called_once_with(["/usr/bin/open", "https://127.0.0.1:9443/local"], timeout=15, check=True)
        # cmd_break_glass, save_extension, cmd_forget_extension fail while locked
        ext = "ddkjiahejlhfcafbddmgiahcphecmpfh"
        self.m.save_devices([{**self.dev, "name": "desk", "type": "desktop"}])
        with self.m.Lock():
            with mock.patch.object(self.m, "manager_answers", return_value=False), self.assertRaisesRegex(self.m.Fail, "Another change"):
                self.m.cmd_break_glass()
            with self.assertRaisesRegex(self.m.Fail, "Another change"):
                self.m.save_extension(ext, None, "Mine")
            with self.assertRaisesRegex(self.m.Fail, "Another change"):
                self.m.cmd_forget_extension(ext)
        # cmd_autostart holds Lock during sync_autostart
        seen_busy: list[bool] = []
        with mock.patch.object(self.m, "sync_autostart", side_effect=lambda: seen_busy.append(self.m.is_busy())):
            self.m.cmd_autostart("desk", True)
        self.assertEqual(seen_busy, [True])
        # cmd_uninstall holds Lock while unloading autostart and manager
        base = self.base / "android-emu"
        m = load(base)
        m.LOGS = self.base / "l" / "android-emu"
        for folder in (m.LOGS, m.DEVICE_AGENTS, m.STATE):
            folder.mkdir(parents=True)
        busy_during: list[tuple[str, bool]] = []
        with mock.patch.object(m, "agent_unload", lambda label, timeout=0: busy_during.append((label.rsplit(".", 1)[-1], m.is_busy()))), \
                mock.patch.object(m, "keychain_delete"), mock.patch.object(m.os, "setsid"):
            self.assertEqual(m.main(["--uninstall", "--yes"]), 0)
        self.assertEqual(busy_during, [("adb", True), ("autostart", True), ("manager", True)])


PROBE = """
import errno, json, socket, sys
out = {}
for ip, port, kind in json.loads(sys.argv[1]):
    s = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_DGRAM if kind == "udp" else socket.SOCK_STREAM)
    s.setblocking(False)
    try:
        s.sendto(b"x", (ip, port)) if kind == "udp" else s.connect((ip, port))
        out[f"{ip}:{port}/{kind}"] = True
    except OSError as e:
        out[f"{ip}:{port}/{kind}"] = e.errno != errno.ENETUNREACH
for what, ask in (("name", lambda: socket.getaddrinfo("localhost", 80)), ("reverse", lambda: socket.getnameinfo(("127.0.0.1", 80), socket.NI_NAMEREQD))):
    try:
        out[what] = bool(ask())
    except socket.gaierror:
        out[what] = False
print(json.dumps(out))
"""


@unittest.skipUnless(MAC and (ROOT / "build/netfilter.dylib").exists(), "needs a Mac and tools/build.sh")
class NetFilter(unittest.TestCase):
    CASES = [("10.0.0.5", 22, "tcp"), ("172.31.1.1", 80, "tcp"), ("172.32.1.1", 443, "tcp"), ("192.168.9.9", 53, "udp"), ("192.168.1.1", 53, "udp"),
             ("192.168.9.9", 80, "tcp"), ("100.64.0.1", 80, "tcp"), ("127.0.0.1", 9, "udp"), ("192.0.2.1", 443, "tcp"), ("192.0.2.1", 8080, "tcp"),
             ("127.0.0.1", 9443, "tcp"), ("127.0.0.2", 9443, "tcp"), ("0.0.0.0", 9443, "tcp"), ("::1", 9443, "tcp"), ("::ffff:127.0.0.1", 9443, "tcp"),
             ("127.0.0.1", 9444, "udp"), ("192.0.2.1", 443, "udp"), ("::ffff:10.0.0.5", 22, "tcp"), ("fd00::1", 80, "tcp")]
    PUBLIC = {"172.32.1.1:443/tcp", "192.0.2.1:443/tcp"}
    LOCAL = {"127.0.0.1:9/udp", "127.0.0.1:9444/udp"}   # but never the manager's port, 9443 here
    NAMES = {"name", "reverse"}   # lookups through macOS, both ways, of a name every Mac knows itself
    ALLOWED = {1: PUBLIC | LOCAL | NAMES | {"192.168.9.9:53/udp", "192.0.2.1:8080/tcp", "192.0.2.1:443/udp"},
               2: PUBLIC | LOCAL | NAMES | {"192.168.9.9:53/udp"}, 3: LOCAL}

    def skipTest(self, reason: str) -> None:   # noqa: N802  (unittest's own name)
        if os.environ.get("AEMU_REQUIRE_FILTER_TEST"):
            self.fail(f"must run here, but: {reason}")
        super().skipTest(reason)

    def test_profiles(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect(("192.0.2.1", 443))
            except OSError:
                self.skipTest("no network")
        python = Path.home() / "Library/Application Support/android-emu/python/bin/python3"
        if not python.exists():   # Apple's own python3 is protected: macOS strips DYLD_* from it
            self.skipTest("needs the app's private Python")
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "port").write_bytes(b"x" * 9443)
            for number, allowed in {**self.ALLOWED, 0: None}.items():
                (Path(t) / "p").write_bytes(b"x" * number)
                env = {"DYLD_INSERT_LIBRARIES": str(ROOT / "build/netfilter.dylib"), "AEMU_PROFILE_FILE": f"{t}/p", "AEMU_PORT_FILE": f"{t}/port", "AEMU_ALLOW_DNS": "192.168.9.9"}
                got = json.loads(subprocess.run([str(python), "-I", "-c", PROBE, json.dumps(self.CASES)], env=env, capture_output=True, text=True, check=True).stdout)
                if allowed is None:   # Home LAN: everything but the manager's port on this Mac
                    self.assertEqual({k for k, ok in got.items() if not ok} & {k for k in got if ":9443/" in k or k in self.LOCAL | self.NAMES}, {k for k in got if ":9443/" in k})
                    continue
                self.assertEqual({k for k, ok in got.items() if ok}, allowed, f"profile {number}")


if __name__ == "__main__":
    unittest.main()
