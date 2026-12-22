"""tools/mac-ci.py without VMs or GitHub: whose jobs it takes, and that a failure stops everything and leaves nothing."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
OURS = {"id": 5, "path": ".github/workflows/ci.yml", "head_branch": "feat/x", "actor": {"login": "o"}, "triggering_actor": {"login": "o"},
        "status": "in_progress", "conclusion": None}


def load() -> Any:
    spec = importlib.util.spec_from_file_location("mac_ci", ROOT / "tools/mac-ci.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["mac_ci"] = m
    spec.loader.exec_module(m)
    m.say = lambda msg: None
    return m


class MacCi(unittest.TestCase):
    def setUp(self) -> None:
        self.m = load()
        self.m.SIGN_OFF = 0.05
        self.ours = {**OURS, "head_repository": {"full_name": self.m.REPO}}
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.work = Path(t.name)
        self.m.HOME = self.work
        self.m.time = mock.Mock(monotonic=self.m.time.monotonic, sleep=lambda s: None, time=lambda: 1, strftime=self.m.time.strftime, gmtime=self.m.time.gmtime)

    def test_only_our_own_runs(self) -> None:
        self.m.refuse_others(self.ours)
        for change in ({"head_repository": {"full_name": "stranger/fork"}}, {"head_repository": None}, {"path": ".github/workflows/other.yml"},
                       {"actor": {"login": "dependabot[bot]"}}, {"triggering_actor": {"login": "dependabot[bot]"}},
                       {"head_branch": "dependabot/npm_and_yarn/x"}):   # also after "Update branch", when the actor is the owner
            with self.assertRaises(self.m.Fail, msg=str(change)):
                self.m.refuse_others({**self.ours, **change})

    def follow(self, jobs: list[dict[str, Any]], one_job: Any, polls: int = 2, until: Any = None) -> Any:
        """The run ends after so many polls, or once `until` is true."""
        left = [None] * polls

        def answers(path: str, *_: str) -> Any:
            if "/jobs" in path:
                return {"jobs": jobs}
            if (until and not until()) or (not until and left):
                left[:1] = []
                return self.ours
            return {**self.ours, "status": "completed", "conclusion": "success"}
        real = self.m.stop.wait
        quick = mock.patch.object(self.m.stop, "wait", side_effect=lambda s: time.sleep(0.001) if s == 5 else real(s))   # 5: between two polls
        with mock.patch.object(self.m, "gh", side_effect=answers), mock.patch.object(self.m, "one_job", side_effect=one_job) as job, quick:
            try:
                return self.m.follow(self.work, 5), job
            except self.m.Fail as e:
                return e, job

    def test_takes_each_waiting_job_of_this_run_once(self) -> None:
        def job(i: int, label: str, status: str = "queued") -> dict[str, Any]:
            return {"id": i, "status": status, "labels": [label]}
        jobs = [job(1, "aemu-macos-15-5"), job(2, "aemu-macos-26-5"), job(6, "macos-15"),
                job(7, "aemu-macos-15-5", "in_progress"), job(8, "aemu--5", "completed")]
        result, taken = self.follow(jobs, None)
        self.assertEqual((result, sorted(c.args[2:] for c in taken.call_args_list)), ("success", [(1, "15"), (2, "26")]))

    def test_a_failed_job_stops_the_rest(self) -> None:
        result, _ = self.follow([{"id": 1, "status": "queued", "labels": ["aemu-macos-15-5"]}], self.m.Fail("not isolated"), polls=10**6)
        self.assertEqual(str(result), "not isolated")
        self.assertTrue(self.m.stop.is_set())

    def test_two_vms_at_a_time(self) -> None:
        jobs = [{"id": i, "status": "queued", "labels": ["aemu-macos-15-5"]} for i in range(5)]
        now, most, done, lock = 0, 0, [], threading.Lock()

        def work(_work: Path, _run: int, job: int, _version: str) -> None:
            nonlocal now, most
            with lock:
                now += 1
                most = max(most, now)
            time.sleep(0.02)
            with lock:
                now -= 1
                done.append(job)
        result, _ = self.follow(jobs, work, until=lambda: len(done) == 5)
        self.assertEqual((result, most, sorted(done)), ("success", 2, [0, 1, 2, 3, 4]))   # the others follow

    def test_a_failure_counts_even_if_the_run_ended_well(self) -> None:
        ended = self.m.stop
        def work(*_: Any) -> None:
            ended.wait(9)   # until follow() has seen the end of the run
            raise self.m.Fail("a VM is left")
        result, _ = self.follow([{"id": 1, "status": "queued", "labels": ["aemu-macos-15-5"]}], work, polls=1)
        self.assertEqual(str(result), "a VM is left")

    def test_a_runner_may_sign_off_after_the_run_ended(self) -> None:
        ended, cut = self.m.stop, []
        self.m.SIGN_OFF = 9
        self.follow([{"id": 1, "status": "queued", "labels": ["aemu-macos-26-5"]}], lambda *_: cut.append(ended.wait(0.1)), polls=1)
        self.assertEqual(cut, [False])   # not told to stop in the meantime

    def test_giving_up_is_no_failure(self) -> None:
        ended = self.m.stop
        def work(*_: Any) -> None:
            ended.wait(9)
            raise self.m.Stopped("job-1")
        self.assertEqual(self.follow([{"id": 1, "status": "queued", "labels": ["aemu-macos-15-5"]}], work, polls=1)[0], "success")
        self.m.stop.set()   # stopped before it began
        self.assertEqual(str(self.follow([], None)[0]), "stopped")
        with self.assertRaises(self.m.Stopped):
            self.m.Vm(self.work, "26", "job-1").wait(lambda: False, 9, "no desktop session")

    def test_an_unknown_label_is_a_failure(self) -> None:
        for label in ("aemu-macos-15-large-5", "aemu-macos-15-55", "aemu-macos-15"):   # the second is another run's
            self.m.stop.clear()
            result, taken = self.follow([{"id": 1, "status": "queued", "labels": [label]}], None)
            self.assertIn("no VM fits", str(result))
            taken.assert_not_called()

    def test_no_answer_from_github_is_a_failure(self) -> None:
        for bad in (mock.Mock(returncode=1, stdout="", stderr="no such host"), mock.Mock(returncode=0, stdout="<html>", stderr=""), subprocess.TimeoutExpired("gh", 60)):
            with mock.patch.object(self.m.subprocess, "run", side_effect=[bad] * 9) as run:
                with self.assertRaises(self.m.Fail):
                    self.m.gh("x")
                self.assertEqual(run.call_count, 3)
                with self.assertRaises(self.m.Fail):
                    self.m.gh("x", "-X", "POST")   # never twice: it could have made a runner
                self.assertEqual(run.call_count, 4)
                self.assertTrue(run.call_args.kwargs["start_new_session"])   # a second Ctrl+C can't cut cleaning up short

    def test_dns_servers_and_router(self) -> None:
        said = ("DNS configuration\n\nresolver #1\n  nameserver[0] : 127.0.0.1\n  nameserver[1] : 10.0.0.53\n  nameserver[2] : 2001:db8::1\n  flags : x\n"
                "\nresolver #2\n  nameserver[0] : 10.9.9.9\n")
        with mock.patch.object(self.m, "command", return_value=mock.Mock(stdout=said)):
            self.assertEqual(self.m.dns_servers(), ["10.0.0.53"])
        with mock.patch.object(self.m, "command", return_value=mock.Mock(stdout="   gateway: 10.0.0.1\n  interface: en0\n")):
            self.assertEqual(self.m.router(), "10.0.0.1")
            with self.assertRaises(self.m.Fail):
                self.m.dns_servers()   # none: better no VM than one that asks somewhere else

    def start(self, answers: dict[str, Any], mark: bool = True, booted: bool = True) -> tuple[Any, Any, str]:
        """A VM whose limactl is alive and gives these answers. Returns it, how Popen was called and why it was refused."""
        vm = self.m.Vm(self.work, "26", "job-1")
        vm.lima = mock.Mock(return_value=mock.Mock(returncode=0, stderr=""))
        good = mock.Mock(returncode=0, stdout="", stderr="")
        vm.run = mock.Mock(side_effect=lambda script, *a, **k: mock.Mock(returncode=1) if not booted and "lima-boot-done" in script else next((mock.Mock(returncode=0, stdout=v, stderr="") for key, v in answers.items() if key in script), good))
        if mark:
            (self.work / "job-1.mark").touch()
        clock = iter(range(10**6))
        self.m.time.monotonic = lambda: next(clock)
        child = mock.Mock(pid=4242, **{"poll.return_value": None})
        with mock.patch.object(self.m.subprocess, "Popen", return_value=child) as popen, mock.patch.object(self.m, "dns_servers", return_value=["10.0.0.53"]), \
                mock.patch.object(self.m, "router", return_value="10.0.0.1"), mock.patch.object(self.m.os, "killpg", side_effect=PermissionError) as kill, \
                mock.patch.object(self.m, "command", return_value=mock.Mock(stdout="this-mac\n")):
            try:
                with vm:
                    why = "used"
            except self.m.Fail as e:
                why = str(e)
        kill.assert_called_once_with(4242, self.m.signal.SIGKILL)
        self.assertEqual([c.args[0] for c in vm.lima.call_args_list], ["clone", "stop", "delete"])   # whatever happened
        return vm, popen, why

    def test_a_vm_is_used_only_with_the_filter_and_isolated_and_always_deleted(self) -> None:
        fine = {"scutil": "invalid,10.0.0.53\n", "nc -z": "online\n"}
        vm, popen, why = self.start(fine)
        self.assertEqual(why, "used")
        env = popen.call_args.kwargs["env"]
        self.assertEqual((env["DYLD_INSERT_LIBRARIES"], env["AEMU_ALLOW_DNS"], env["AEMU_FILTER_MARK"]),
                         (str(self.work / "netfilter.dylib"), "10.0.0.53", str(self.work / "job-1.mark")))
        self.assertTrue(str(popen.call_args.args[0][0]).endswith("limactl"))   # nothing in between, or macOS drops the filter
        probe = next(c.args[0] for c in vm.run.call_args_list if "nc -z" in c.args[0])
        for closed in ("10.0.0.1 80", "10.0.0.53 443", "192.168.5.2 22", "@192.168.5.3 github.com", "@192.168.5.2 this-mac.local"):
            self.assertIn(closed, probe)
        asked = [c.args[0] for c in vm.run.call_args_list]
        booted, clock, dns = (next(i for i, x in enumerate(asked) if key in x) for key in ("lima-boot-done", "date -u", "networksetup"))
        self.assertLess(booted, dns)   # until then Lima would put its own DNS server back
        self.assertLess(clock, dns)   # a jump of the clock later on stops lookups for up to a minute
        (self.work / "job-1.mark").unlink()
        self.assertIn("filter", self.start(fine, mark=False)[2])   # limactl lives on: only the missing mark tells
        for bad in ("reached 10.0.0.1 80\nonline\n", "Lima looked up localhost.\nonline\n", ""):
            self.assertIn("isolated", self.start({**fine, "nc -z": bad})[2])
        self.assertIn("start-up", self.start(fine, booted=False)[2])
        self.assertIn("DNS", self.start({**fine, "scutil": "home.example,10.0.0.53\n"})[2])

    def desktop(self, polls: list[Any], alive: Any = None) -> Any:
        vm = self.m.Vm(self.work, "26", "job-1")
        vm.child = mock.Mock(**{"poll.return_value": alive})
        vm.run = mock.Mock(side_effect=[mock.Mock(returncode=0), *polls])
        return vm.in_desktop()

    def test_the_end_of_a_job(self) -> None:
        def said(out: str, code: int = 0) -> Any:
            return mock.Mock(returncode=code, stdout=out, stderr="")
        self.assertEqual(self.desktop([said(""), said("", 124), said("0\n"), said("log")]), (True, "log"))   # one slow answer is no failure
        self.assertEqual(self.desktop([said("1\n"), said("log")]), (False, "log"))
        with self.assertRaisesRegex(self.m.Fail, "stopped answering"):
            self.desktop([said("", 255)] * 50)
        with self.assertRaisesRegex(self.m.Fail, "stopped answering"):
            self.desktop([said("")] * 5, alive=1)

    def one_job(self, status: str = "queued", well: bool = True) -> tuple[list[str], Any, Any]:
        order: list[str] = []
        vm = mock.MagicMock()
        vm.__enter__.return_value = vm
        vm.__exit__.side_effect = lambda *a: order.append("vm deleted")
        vm.name, vm.run.return_value, vm.in_desktop.return_value = "job-1", mock.Mock(returncode=0), (well, "log")
        made = {"runner": {"id": 77}, "encoded_jit_config": "secret"}
        with mock.patch.object(self.m, "Vm", return_value=vm), mock.patch.object(self.m, "gh", side_effect=[self.ours, {"status": status}, made]) as gh, \
                mock.patch.object(self.m, "remove_runner", side_effect=lambda r: order.append(f"runner {r} removed")):
            try:
                self.m.one_job(self.work, 5, 1, "26")
            except self.m.Fail:
                order.append("failed")
        return order, vm, gh

    def test_one_job(self) -> None:
        order, vm, gh = self.one_job()
        self.assertEqual(order, ["vm deleted", "runner 77 removed"])   # GitHub keeps a runner that is still at work
        self.assertIn("labels[]=aemu-macos-26-5", gh.call_args.args)
        self.assertIn("echo 5 > ~/only-run", vm.run.call_args.args[0])
        self.assertIn("only-this-run.sh", vm.run.call_args.args[0])
        self.assertNotIn("secret", vm.run.call_args.args[0])   # over stdin, not on a command line
        self.assertEqual(self.one_job(well=False)[0], ["vm deleted", "runner 77 removed", "failed"])
        self.assertEqual(self.one_job(status="completed")[0], ["vm deleted"])   # cancelled meanwhile: no runner at all
        self.m.stop.set()
        self.assertEqual(self.one_job()[0], ["vm deleted"])

    def test_a_runner_that_stays_is_reported(self) -> None:
        said: list[str] = []
        self.m.say = said.append
        for err, tries, reports in (("HTTP 404", 1, 0), ("HTTP 422 busy", 3, 1)):
            with mock.patch.object(self.m, "command", return_value=mock.Mock(returncode=1, stderr=err)) as run:
                self.m.remove_runner(77)
            self.assertEqual((run.call_count, len(said)), (tries, reports))


if __name__ == "__main__":
    unittest.main()
