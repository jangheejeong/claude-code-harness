import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "pr_wait", ROOT / ".claude/skills/pr-wait/scripts/pr_wait.py"
)
pr_wait = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pr_wait)


def snapshot(state="open", events=None, failed=()):
    return {
        "state": state,
        "head": "abc",
        "events": events or {},
        "failed_checks": list(failed),
    }


def event(version):
    return {"kind": "inline", "id": 1, "author": "bot", "version": version}


class DescribeChangeTests(unittest.TestCase):
    def test_nothing_new_stays_silent(self):
        before = snapshot(events={"inline:1": event("t1")})
        self.assertIsNone(pr_wait.describe_change(before, before))

    def test_new_or_edited_comment_wakes_up(self):
        before = snapshot(events={"inline:1": event("t1")})
        edited = snapshot(events={"inline:1": event("t2")})
        added = snapshot(events={"inline:1": event("t1"), "inline:2": event("t1")})
        self.assertEqual(pr_wait.describe_change(before, edited)["reason"], "activity")
        self.assertEqual(len(pr_wait.describe_change(before, added)["events"]), 1)

    def test_new_failed_check_wakes_up_but_old_one_does_not(self):
        before = snapshot(failed=["lint"])
        self.assertIsNone(pr_wait.describe_change(before, snapshot(failed=["lint"])))
        change = pr_wait.describe_change(before, snapshot(failed=["lint", "test"]))
        self.assertEqual(change["failed_checks"], ["test"])

    def test_merge_or_close_ends_the_wait(self):
        self.assertEqual(
            pr_wait.describe_change(snapshot(), snapshot(state="merged")),
            {"reason": "merged"},
        )


class LockTests(unittest.TestCase):
    def test_second_live_watcher_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)):
                lock = pr_wait.claim_lock("o/r", 1)
                self.assertIsNotNone(lock)
                self.assertIsNone(pr_wait.claim_lock("o/r", 1))
                lock.write_text("999999999")
                self.assertIsNotNone(pr_wait.claim_lock("o/r", 1))


class GhJsonTests(unittest.TestCase):
    def run_with(self, stdout):
        completed = mock.Mock(stdout=stdout)
        with mock.patch.object(pr_wait.subprocess, "run", return_value=completed):
            return pr_wait.gh_json("x", {})

    def test_list_pages_are_flattened(self):
        self.assertEqual(self.run_with("[[1, 2], [3]]"), [1, 2, 3])
        self.assertEqual(self.run_with("[[]]"), [])

    def test_single_object_is_returned_as_is(self):
        self.assertEqual(self.run_with('[{"a": 1}]'), {"a": 1})


class WatchTests(unittest.TestCase):
    def test_three_failed_polls_in_a_row_end_with_error(self):
        quiet = snapshot()
        failures = [quiet] + [pr_wait.subprocess.SubprocessError()] * 3
        with mock.patch.object(pr_wait, "take_snapshot", side_effect=failures), \
                mock.patch.object(pr_wait.time, "sleep"), \
                mock.patch.object(pr_wait, "report") as report:
            self.assertEqual(pr_wait.watch("o/r", 1, 1, 1.0, {}), 2)
        self.assertEqual(report.call_args[0][0]["reason"], "error")

    def test_first_change_is_reported(self):
        changed = snapshot(events={"inline:1": event("t1")})
        with mock.patch.object(pr_wait, "take_snapshot", side_effect=[snapshot(), changed]), \
                mock.patch.object(pr_wait.time, "sleep"), \
                mock.patch.object(pr_wait, "report") as report:
            self.assertEqual(pr_wait.watch("o/r", 1, 1, 1.0, {}), 0)
        self.assertEqual(report.call_args[0][0]["reason"], "activity")


if __name__ == "__main__":
    unittest.main()
