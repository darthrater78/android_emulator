#!/usr/bin/env python3
"""Runs one CI run's Mac jobs on this Mac, each in a throwaway macOS VM, because GitHub has few Macs.

    python3 tools/mac-ci.py RUN_ID      the clean VMs come from tools/mac-ci-setup.sh

The repository variable MAC_CI=own sends our own jobs here (ci.yml); without it they go to GitHub's Macs.
The repository is public, so:
  - a runner is online only while a job of this run waits for it, takes one job, and is gone. Its label holds the run's
    number, so no other run's job fits it;
  - runs from forks, by Dependabot or on its branches are refused. The VM too refuses a job of any other run, before its
    first step (tools/mac-ci-setup.sh, only-this-run);
  - the VM shares nothing with this Mac and gets no credential but its one-job runner's. It can't reach this Mac or the
    home network, only the DNS servers this Mac uses: src/macos/netfilter.c, built with CI_VM, and checked from inside.
Any failure stops everything, deletes the VMs and takes the runners off GitHub.
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

REPO = os.environ.get("GITHUB_REPOSITORY", "darthrater78/android_emulator")
HOME = Path.home() / "ci-macs"
LIMA = HOME / "lima/bin/limactl"
ROOT = Path(__file__).resolve().parent.parent
FILTER_BUILD = ["clang", "-DCI_VM", "-arch", "arm64", "-mmacosx-version-min=13.0", "-O2", "-Wall", "-Wextra", "-Werror", "-dynamiclib",
                "-install_name", "netfilter.dylib", "-lobjc", "-lresolv"]
VMS_AT_ONCE = 2           # Apple allows no more
JOB_MINUTES = 20
SIGN_OFF = 20             # seconds a runner gets for that
SILENT_POLLS = 10         # a VM that doesn't answer this often in a row is dead
DESKTOP = 'launchctl print "gui/$(id -u)" >/dev/null 2>&1'
# Lima's own mark, with this start's number: a copy may still hold the one of its clean VM.
BOOTED = 'this="$(sed -n s/^LIMA_CIDATA_IID=//p /Volumes/cidata/lima.env)"; [ -n "$this" ] && [ "$(cat /var/run/lima-boot-done)" = "$this" ]'
stop = threading.Event()  # set by a failure, a signal, or the end of the run


class Fail(Exception):
    pass


class Stopped(Exception):
    """Given up because something else ended it: no failure of its own."""


def say(msg: str) -> None:
    print(f"[mac-ci {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def command(args: list[str], timeout: int = 60, given: str = "", env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Out of reach of a Ctrl+C in the terminal, so that cleaning up isn't cut short. Too slow counts as failed (124)."""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=given, env=env, start_new_session=True)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"no answer in {timeout} s")


def gh(path: str, *args: str) -> Any:
    """GitHub's answer. A read is tried three times, and every miss is reported."""
    for left in (2, 1, 0):
        p = command(["gh", "api", path, *args])
        try:
            if p.returncode == 0:
                return json.loads(p.stdout) if p.stdout.strip() else None
        except ValueError:
            p.stderr = "not JSON"
        say(f"ERROR: GitHub didn't answer {path.split('?')[0]}: {p.stderr.strip()[:200]}")
        if not left or "-X" in args:
            raise Fail("GitHub can't be asked, so nothing goes on")
        time.sleep(5)


def refuse_others(run: dict[str, Any]) -> None:
    people = {(run.get(k) or {}).get("login") for k in ("actor", "triggering_actor")}
    if ((run.get("head_repository") or {}).get("full_name") != REPO or run.get("path") != ".github/workflows/ci.yml"
            or "dependabot[bot]" in people or str(run.get("head_branch")).startswith("dependabot/")):
        raise Fail(f"run {run.get('id')} isn't one of our own CI runs")


def remove_runner(runner: int) -> None:
    """A runner is gone by itself after its job. One that never got a job, or was cut off, must not stay."""
    for left in (2, 1, 0):
        p = command(["gh", "api", "-X", "DELETE", f"repos/{REPO}/actions/runners/{runner}"])
        if p.returncode == 0 or "HTTP 404" in p.stderr:
            return
        time.sleep(5 if left else 0)
    say(f"ERROR: runner {runner} may still be on GitHub, remove it under Settings > Actions > Runners: {p.stderr.strip()[:200]}")


def dns_servers() -> list[str]:
    first = command(["/usr/sbin/scutil", "--dns"]).stdout.partition("resolver #2")[0]
    found = [ip for ip in re.findall(r"nameserver\[\d+\] : ([0-9.]+)\s", first) if not ip.startswith("127.")][:4]
    if not found:
        raise Fail("this Mac has no DNS server a VM could use")
    return found


def router() -> str:
    m = re.search(r"gateway: ([0-9.]+)", command(["/sbin/route", "-n", "get", "default"]).stdout)
    return m.group(1) if m else ""


class Vm:
    """A copy of a clean VM, for `with`: whatever happens, it is deleted at the end."""

    def __init__(self, work: Path, version: str, name: str) -> None:
        self.work, self.version, self.name = work, version, name
        self.child: subprocess.Popen[bytes] | None = None
        self.env = {**os.environ, "LIMA_HOME": str(HOME / "vm")}

    def lima(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return command([str(LIMA), "--tty=false", *args], timeout, env=self.env)

    def run(self, script: str, given: str = "", timeout: int = 60) -> subprocess.CompletedProcess[str]:
        return command([str(LIMA), "shell", "--workdir", "/", self.name, "bash", "-c", script], timeout, given, self.env)

    def __enter__(self) -> Vm:
        try:
            self.start()
        except BaseException:
            self.__exit__()
            raise
        return self

    def start(self) -> None:
        if self.lima("clone", f"mac{self.version}", self.name).returncode != 0:
            raise Fail(f"no copy of mac{self.version}: make it with tools/mac-ci-setup.sh {self.version}")
        mark, dns = self.work / f"{self.name}.mark", dns_servers()
        # Straight to limactl: macOS drops DYLD_* for its own programs, such as nohup and env.
        env = {**self.env, "DYLD_INSERT_LIBRARIES": str(self.work / "netfilter.dylib"), "AEMU_ALLOW_DNS": ",".join(dns), "AEMU_FILTER_MARK": str(mark)}
        with open(self.work / f"{self.name}.log", "wb") as log:
            self.child = subprocess.Popen([str(LIMA), "--tty=false", "start", "--foreground", "--timeout=5m", self.name], env=env,
                                          stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.wait(mark.exists, 20, "the network filter isn't in")
        self.wait(lambda: self.run(DESKTOP, timeout=20).returncode == 0, 120, "no desktop session")
        # Lima's start-up step sets the VM's DNS server to its own. On macOS 27 it is still at it when the desktop is there.
        self.wait(lambda: self.run(BOOTED, timeout=20).returncode == 0, 120, "Lima's start-up step didn't end")
        # A copy starts with the time its clean VM was switched off, and would jump to the right one in the middle of a job.
        clock = self.run(f"sudo date -u {time.strftime('%m%d%H%M%Y.%S', time.gmtime())}")
        if clock.returncode != 0:
            raise Fail(f"{self.name}: its clock couldn't be set: {clock.stderr.strip()[:200]}")
        # The filter lets nothing ask through Lima's own DNS server, which would look names up on this Mac.
        # Set on every connection, since the first in the list isn't always the one in use. The network's own domain name
        # stays out of the VM, because its logs are public: a made-up one takes its place.
        self.run(f"""networksetup -listallnetworkservices | tail -n +2 | while read -r s; do
            sudo networksetup -setdnsservers "$s" {" ".join(dns)}; sudo networksetup -setsearchdomains "$s" invalid; done""")
        in_use = "scutil --dns | awk '/^resolver #2/{exit} /nameserver|search domain/{print $NF}' | paste -sd, -"
        self.wait(lambda: self.run(in_use, timeout=10).stdout.strip() == ",".join(["invalid", *dns]), 30, "its DNS servers couldn't be set")
        self.check_isolation()
        say(f"{self.name}: macOS {self.version} is up, and cut off from this Mac and its network")

    def wait(self, ready: Any, seconds: int, problem: str) -> None:
        end = time.monotonic() + seconds
        while not ready():
            if stop.is_set():
                raise Stopped(self.name)
            if time.monotonic() > end or self.child is None or self.child.poll() is not None:
                raise Fail(f"{self.name}: {problem}")
            time.sleep(0.5)

    def check_isolation(self) -> None:
        """From inside: a service that listens on this Mac right now, its router and its own DNS server must not answer."""
        with socket.create_server(("127.0.0.1", 0)) as here:
            own = [ip for ip in {router(), *dns_servers()} if ip and ipaddress.ip_address(ip).is_private]
            closed = [f"192.168.5.2 {here.getsockname()[1]}", "192.168.5.2 22", "192.168.5.2 8443", *(f"{ip} {port}" for ip in own for port in (22, 80, 443))]
            tests = " ".join(f"(nc -z -G 3 {to} 2>/dev/null && echo 'reached {to}') &" for to in closed)
            # Lima's own DNS server would look names up on this Mac, also those only this Mac knows (.local). It still passes
            # addresses on to the DNS servers above, which the VM may ask itself.
            me = command(["/usr/sbin/scutil", "--get", "LocalHostName"]).stdout.strip() or "localhost"
            lima_dns = " ".join(f"(dig +time=2 +tries=1 +short @192.168.5.{n} {q} 2>/dev/null | grep -v '^;' | sed 's/^/Lima looked up /') &"
                                for n in (2, 3) for q in ("github.com", f"{me}.local"))
            online = "for try in 1 2 3 4 5 6; do curl -sS -m 10 -o /dev/null https://github.com/robots.txt && echo online && break; sleep 4; done"
            p = self.run(f"{tests} {lima_dns} wait; {online}", timeout=120)
        for miss in p.stderr.strip().splitlines():
            say(f"ERROR: {self.name} didn't reach GitHub, trying again: {miss[:200]}")
        if p.returncode != 0 or p.stdout.strip() != "online":
            raise Fail(f"{self.name} isn't isolated, or has no internet: {(p.stdout + p.stderr).strip()[:300]}")

    def in_desktop(self, minutes: int = JOB_MINUTES) -> tuple[bool, str]:
        """Runs /opt/ci/runner.plist in the VM's desktop session, since there is no keychain over SSH. True: it ended well."""
        if self.run('launchctl bootstrap "gui/$(id -u)" /opt/ci/runner.plist').returncode != 0:
            raise Fail(f"{self.name}: the runner didn't start")
        end, silent = time.monotonic() + minutes * 60, 0
        while not stop.is_set() and time.monotonic() < end:
            p = self.run("cat ~/runner.exit 2>/dev/null; true", timeout=30)
            if p.stdout.strip():
                return p.stdout.strip() == "0", self.run("tail -n 40 ~/runner.log").stdout
            silent = silent + 1 if p.returncode else 0
            if silent >= SILENT_POLLS or self.child is None or self.child.poll() is not None:
                raise Fail(f"{self.name} stopped answering: {p.stderr.strip()[:200]}")
            time.sleep(2)
        return False, "" if stop.is_set() else self.run("tail -n 40 ~/runner.log").stdout

    def __exit__(self, *_: object) -> None:
        self.lima("stop", "-f", self.name)
        if self.child and self.child.poll() is None:   # with everything it started
            with contextlib.suppress(OSError):   # macOS says "not permitted" of one that just ended
                os.killpg(self.child.pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.child.wait(30)
        said = self.lima("delete", "-f", self.name)
        if (HOME / "vm" / self.name).exists():
            say(f"ERROR: {self.name} is still there, delete {HOME / 'vm' / self.name}: {said.stderr.strip()[-300:]}")
        else:
            say(f"{self.name} is deleted")


def one_job(work: Path, run_id: int, job_id: int, version: str) -> None:
    runner = None
    try:
        with Vm(work, version, f"job-{job_id}") as vm:
            refuse_others(gh(f"repos/{REPO}/actions/runs/{run_id}"))
            if stop.is_set() or gh(f"repos/{REPO}/actions/jobs/{job_id}")["status"] != "queued":
                return say(f"{vm.name} isn't needed any more")
            made = gh(f"repos/{REPO}/actions/runners/generate-jitconfig", "-X", "POST", "-f", f"name={vm.name}-{int(time.time())}", "-F", "runner_group_id=1",
                      "-f", f"labels[]=aemu-macos-{version}-{run_id}", "-f", "work_folder=_work")
            runner = made["runner"]["id"]
            # Not without the VM's own check of which run a job belongs to: an older clean VM doesn't have it.
            if vm.run("set -e; umask 077; grep -q only-this-run.sh /opt/ci/runner.plist; test -x /opt/ci/only-this-run.sh; "
                      f"echo {run_id} > ~/only-run; cat > ~/jit", made["encoded_jit_config"]).returncode != 0:
                raise Fail(f"{vm.name}: its runner couldn't be set up. Is the clean VM up to date (tools/mac-ci-setup.sh --tools)?")
            say(f"{vm.name} is online for one job")
            well, log = vm.in_desktop()
            if not well and not stop.is_set():
                raise Fail(f"{vm.name}: the runner failed or took over {JOB_MINUTES} minutes:\n{log}")
    finally:
        if runner:   # after its VM is gone: GitHub doesn't let go of a runner at work
            remove_runner(runner)


def build_filter(work: Path) -> None:
    subprocess.run([*FILTER_BUILD, "-o", str(work / "netfilter.dylib"), str(ROOT / "src/macos/netfilter.c")], check=True)


def follow(work: Path, run_id: int) -> str:
    """Gives every waiting Mac job of the run a VM, until the run is over. Returns how it ended."""
    label = re.compile(rf"^aemu-macos-(\d+)-{run_id}$")
    threads: dict[int, threading.Thread] = {}
    failures: list[BaseException] = []
    run: dict[str, Any] = {}

    def work_on(job_id: int, version: str) -> None:
        try:
            one_job(work, run_id, job_id, version)
        except Stopped:
            pass
        except BaseException as e:   # handed to the main thread, which stops everything
            failures.append(e)
            stop.set()

    try:
        while not stop.is_set():
            run = gh(f"repos/{REPO}/actions/runs/{run_id}")
            refuse_others(run)
            if run["status"] == "completed":
                if run["conclusion"] != "cancelled":   # GitHub says so a moment before the last runner has signed off
                    for t in threads.values():
                        t.join(SIGN_OFF)
                break
            for job in gh(f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]:
                version = next((m.group(1) for m in map(label.match, job["labels"]) if m), None)
                if job["status"] != "queued":   # a skipped job has a label with nothing filled in
                    continue
                if not version and any(x.startswith("aemu-") for x in job["labels"]):
                    raise Fail(f"no VM fits {job['labels']}: ci.yml and this script don't agree")
                if stop.is_set():
                    break
                if version and job["id"] not in threads and sum(t.is_alive() for t in threads.values()) < VMS_AT_ONCE:
                    threads[job["id"]] = threading.Thread(target=work_on, args=(job["id"], version))
                    threads[job["id"]].start()
            stop.wait(5)
    finally:
        stop.set()
        for t in threads.values():
            t.join()
    if failures:
        raise failures[0]
    if run.get("status") != "completed":
        raise Fail("stopped")
    return str(run["conclusion"])


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print(__doc__, file=sys.stderr)
        return 2
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: stop.set())
    work = Path(tempfile.mkdtemp(prefix="run.", dir=HOME))
    try:
        build_filter(work)
        result = follow(work, int(sys.argv[1]))
    except (Fail, OSError, subprocess.SubprocessError) as e:
        say(f"ERROR: {e}")
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    say(f"run {sys.argv[1]}: {result}")
    return 0 if result == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
