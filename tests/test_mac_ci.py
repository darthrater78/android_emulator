"""tools/mac-ci.py without VMs or GitHub: whose jobs it takes, and that a failure stops everything and leaves nothing."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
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
        self.ours = {**OURS, "head_repository": {"full_name": self.m.REPO}}
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.work = Path(t.name)
        self.m.HOME = self.work
        self.m.time = mock.Mock(monotonic=self.m.time.monotonic, sleep=lambda s: None, time=lambda: 1, strftime=self.m.time.strftime)

    def test_only_our_own_runs(self) -> None:
        self.m.refuse_others(self.ours)
        for change in ({"head_repository": {"full_name": "stranger/fork"}}, {"head_repository": None}, {"path": ".github/workflows/other.yml"},
                       {"actor": {"login": "dependabot[bot]"}}, {"triggering_actor": {"login": "dependabot[bot]"}},
                       {"head_branch": "dependabot/npm_and_yarn/x"}):   # also after "Update branch", when the actor is the owner
            with self.assertRaises(self.m.Fail, msg=str(change)):
                self.m.refuse_others({**self.ours, **change})

    def follow(self, jobs: list[dict[str, Any]], one_job: Any, polls: int = 2) -> Any:
        runs = [self.ours] * polls + [{**self.ours, "status": "completed", "conclusion": "success"}]
        answers = lambda path, *a: {"jobs": jobs} if "/jobs" in path else runs.pop(0) if len(runs) > 1 else runs[0]   # noqa: E731
        with mock.patch.object(self.m, "gh", side_effect=answers), mock.patch.object(self.m, "one_job", side_effect=one_job) as job, \
                mock.patch.object(self.m.stop, "wait"):
            try:
                return self.m.follow(self.work, 5), job
            except self.m.Fail as e:
                return e, job

    def test_takes_each_waiting_job_of_this_run_once(self) -> None:
        def job(i: int, label: str, status: str = "queued") -> dict[str, Any]:
            return {"id": i, "status": status, "labels": [label]}
        jobs = [job(1, "aemu-macos-15-5"), job(2, "aemu-macos-26-5"), job(3, "aemu-macos-15-55"), job(4, "aemu-macos-15"), job(6, "macos-15"),
                job(7, "aemu-macos-15-5", "in_progress")]
        result, taken = self.follow(jobs, None)
        self.assertEqual((result, sorted(c.args[2:] for c in taken.call_args_list)), ("success", [(1, "15"), (2, "26")]))

    def test_a_failed_job_stops_the_rest(self) -> None:
        result, _ = self.follow([{"id": 1, "status": "queued", "labels": ["aemu-macos-15-5"]}], self.m.Fail("not isolated"), polls=10**6)
        self.assertEqual(str(result), "not isolated")
        self.assertTrue(self.m.stop.is_set())

    def test_no_answer_from_github_is_a_failure(self) -> None:
        with mock.patch.object(self.m.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="", stderr="no such host")) as run:
            with self.assertRaises(self.m.Fail):
                self.m.gh("x")
            self.assertEqual(run.call_count, 3)
            with self.assertRaises(self.m.Fail):
                self.m.gh("x", "-X", "POST")   # never twice: it could have made a runner
            self.assertEqual(run.call_count, 4)

    def vm(self, inside: Any) -> Any:
        vm = self.m.Vm(self.work, "26", "job-1")
        vm.lima = mock.Mock(return_value=mock.Mock(returncode=0))
        vm.run = mock.Mock(side_effect=inside)
        return vm

    def test_a_vm_without_the_filter_or_isolation_is_deleted(self) -> None:
        good, dns = mock.Mock(returncode=0, stdout="online\n", stderr=""), mock.Mock(returncode=0, stdout="invalid,10.0.0.53\n")
        for mark, answer in ((False, good), (True, mock.Mock(returncode=0, stdout="reached 10.0.0.1 80\nonline\n", stderr=""))):
            vm = self.vm(lambda script, *a, answer=answer, **k: answer if "nc -z" in script else dns if "scutil" in script else good)
            if mark:
                (self.work / "job-1.mark").touch()
            child = mock.Mock(**{"poll.side_effect": None if mark else [0] * 9, "poll.return_value": None})
            with mock.patch.object(self.m.subprocess, "Popen", return_value=child), mock.patch.object(self.m, "dns_servers", return_value=["10.0.0.53"]), \
                    mock.patch.object(self.m, "router", return_value="10.0.0.1"), self.assertRaisesRegex(self.m.Fail, "isolated" if mark else "filter"):
                with vm:
                    self.fail("it was used")
            self.assertIn(mock.call("delete", "-f", "job-1"), vm.lima.call_args_list)

    def test_a_runner_that_got_no_job_is_taken_off_github(self) -> None:
        vm = mock.MagicMock()
        vm.__enter__.return_value = vm
        vm.name = "job-1"
        vm.run.return_value = mock.Mock(returncode=0)
        vm.in_desktop.return_value = (False, "no job came")
        made = {"runner": {"id": 77}, "encoded_jit_config": "secret"}
        with mock.patch.object(self.m, "Vm", return_value=vm), mock.patch.object(self.m, "gh", side_effect=[self.ours, made]) as gh, \
                mock.patch.object(self.m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, self.assertRaises(self.m.Fail):
            self.m.one_job(self.work, 5, 1, "26")
        self.assertIn("labels[]=aemu-macos-26-5", gh.call_args.args)
        self.assertTrue(run.call_args.args[0][-1].endswith("/actions/runners/77"))
        self.assertNotIn("secret", str(vm.run.call_args.args[0]))   # over stdin, not on a command line
        vm.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
