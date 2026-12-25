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


def snapshot(state="open", events=None, failed=(), running=()):
    return {
        "state": state,
        "head": "abc",
        "events": events or {},
        "failed_checks": list(failed),
        "running_checks": list(running),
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


class ReviewFixTests(unittest.TestCase):
    def test_same_check_failing_on_a_new_head_wakes_up(self):
        before = snapshot(failed=["test"])
        after = dict(snapshot(failed=["test"]), head="def")
        self.assertEqual(pr_wait.describe_change(before, after)["failed_checks"], ["test"])

    def test_pending_review_draft_is_ignored(self):
        def fake_gh(path, env):
            if path.endswith("/pulls/1"):
                return {"head": {"sha": "abc"}, "state": "open", "merged": False}
            if path.endswith("/reviews"):
                return [{"id": 9, "state": "PENDING", "user": {"login": "me"}}]
            if path.endswith("/check-runs"):
                return {"check_runs": []}
            if path.endswith("/status"):
                return {"statuses": []}
            return []

        with mock.patch.object(pr_wait, "gh_json", side_effect=fake_gh):
            self.assertEqual(pr_wait.take_snapshot("o/r", 1, {})["events"], {})

    def test_broken_lock_file_does_not_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)):
                (Path(tmp) / "o__r__1.pid").write_text("0")
                self.assertIsNotNone(pr_wait.claim_lock("o/r", 1))

    def test_bad_arguments_are_refused(self):
        for argv in (["--repo", "o/r", "--pr", "1", "--interval", "0"], ["--repo", "../x", "--pr", "1"]):
            with self.subTest(argv=argv), mock.patch("sys.stderr"), \
                    tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)), \
                    mock.patch.object(pr_wait, "gh_json") as gh:
                with self.assertRaises(SystemExit) as raised:
                    pr_wait.main(argv)
                self.assertEqual(raised.exception.code, 2)
                gh.assert_not_called()

    def test_already_watching_exits_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)), \
                    mock.patch.object(pr_wait, "report") as report:
                pr_wait.claim_lock("o/r", 1)
                self.assertEqual(pr_wait.main(["--repo", "o/r", "--pr", "1"]), 3)
        self.assertEqual(report.call_args[0][0]["reason"], "already_watching")


class SecondRoundTests(unittest.TestCase):
    def test_dismissed_review_wakes_up(self):
        review = {"kind": "review", "id": 1, "author": "bot", "version": "t1", "state": "APPROVED"}
        before = snapshot(events={"review:1": review})
        after = snapshot(events={"review:1": dict(review, state="DISMISSED")})
        self.assertEqual(pr_wait.describe_change(before, after)["reason"], "activity")

    def test_merged_pr_skips_the_other_calls(self):
        pull = {"head": {"sha": "abc"}, "state": "closed", "merged": True}
        with mock.patch.object(pr_wait, "gh_json", return_value=pull) as gh:
            self.assertEqual(pr_wait.take_snapshot("o/r", 1, {})["state"], "merged")
        self.assertEqual(gh.call_count, 1)

    def test_gh_error_report_has_exit_code_and_first_stderr_line(self):
        error = pr_wait.subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 404: Not Found\nmore")
        self.assertEqual(
            pr_wait.error_report(error),
            {"reason": "error", "detail": "CalledProcessError", "returncode": 1, "stderr": "HTTP 404: Not Found"},
        )

    def test_one_failed_poll_then_recovery_does_not_end_the_wait(self):
        polls = [snapshot(), pr_wait.subprocess.SubprocessError(), snapshot(),
                 pr_wait.subprocess.SubprocessError(), snapshot(state="merged")]
        with mock.patch.object(pr_wait, "take_snapshot", side_effect=polls), \
                mock.patch.object(pr_wait.time, "sleep"), \
                mock.patch.object(pr_wait, "report") as report:
            self.assertEqual(pr_wait.watch("o/r", 1, 1, 1.0, {}), 0)
        self.assertEqual(report.call_args[0][0]["reason"], "merged")


class HoldTests(unittest.TestCase):
    def watch_polls(self, polls, **options):
        """Run `watch` on a fake clock and return its report and the number of snapshots."""
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds

        with mock.patch.object(pr_wait, "take_snapshot", side_effect=polls) as take, \
                mock.patch.object(pr_wait.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(pr_wait.time, "sleep", sleep), \
                mock.patch.object(pr_wait, "report") as report:
            options.setdefault("max_hours", 24.0)
            self.assertEqual(pr_wait.watch("o/r", 1, 300, env={}, **options), 0)
        return report.call_args[0][0], take.call_count

    def test_waits_for_the_review_run_and_reports_everything_at_once(self):
        first = {"inline:1": event("t1")}
        both = dict(first, **{"inline:2": event("t1")})
        payload, polls = self.watch_polls(
            [snapshot(), snapshot(events=first, running=["review"]), snapshot(events=both)]
        )
        self.assertEqual(polls, 3)
        self.assertEqual(len(payload["events"]), 2)
        self.assertNotIn("held_timeout", payload)

    def test_hold_ends_after_the_limit(self):
        busy = snapshot(events={"inline:1": event("t1")}, running=["review"])
        payload, polls = self.watch_polls([snapshot()] + [busy] * 3, max_hold_minutes=10)
        self.assertEqual(polls, 4)
        self.assertTrue(payload["held_timeout"])

    def test_held_change_is_reported_when_max_hours_runs_out(self):
        busy = snapshot(events={"inline:1": event("t1")}, running=["review"])
        payload, _ = self.watch_polls([snapshot(), busy, busy], max_hours=600 / 3600)
        self.assertEqual(payload["reason"], "activity")
        self.assertTrue(payload["held_timeout"])

    def test_merge_is_not_held(self):
        busy = snapshot(events={"inline:1": event("t1")}, running=["review"])
        merged = snapshot(state="merged", running=["review"])
        payload, polls = self.watch_polls([snapshot(), busy, merged])
        self.assertEqual((payload["reason"], polls), ("merged", 3))

    def test_a_change_that_disappears_does_not_leave_its_hold_limit_behind(self):
        first = snapshot(events={"inline:1": event("t1")}, running=["review"])
        second = {"inline:2": event("t1")}
        busy = snapshot(events=second, running=["review"])
        payload, polls = self.watch_polls(
            [snapshot(), first, snapshot(), snapshot(), busy, snapshot(events=second)],
            max_hold_minutes=10,
        )
        self.assertEqual(polls, 6)
        self.assertNotIn("held_timeout", payload)

    def test_other_check_runs_and_an_empty_list_do_not_hold(self):
        events = {"inline:1": event("t1")}
        for running, options in ((["lint"], {}), (["review"], {"hold_checks": []})):
            with self.subTest(running=running, options=options):
                _, polls = self.watch_polls(
                    [snapshot(), snapshot(events=events, running=running)], **options
                )
                self.assertEqual(polls, 2)

    def test_snapshot_lists_queued_and_running_checks(self):
        runs = [
            {"name": "review", "status": "in_progress"},
            {"name": "lint", "status": "queued"},
            {"name": "test", "status": "completed"},
        ]

        def fake_gh(path, env):
            if path.endswith("/pulls/1"):
                return {"head": {"sha": "abc"}, "state": "open", "merged": False}
            if "/check-runs" in path:
                return {"check_runs": runs}
            if "/status" in path:
                return {"statuses": []}
            return []

        with mock.patch.object(pr_wait, "gh_json", side_effect=fake_gh):
            taken = pr_wait.take_snapshot("o/r", 1, {})
        self.assertEqual(taken["running_checks"], ["lint", "review"])

    def test_hold_options_reach_watch(self):
        for options, expected in (
            ([], ("review",)),
            (["--hold-while-running", "a", "--hold-while-running", "b"], ["a", "b"]),
            (["--no-hold"], []),
        ):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)), \
                    mock.patch.object(pr_wait.signal, "signal"), \
                    mock.patch.object(pr_wait, "watch", return_value=0) as watch:
                pr_wait.main(["--repo", "o/r", "--pr", "1"] + options)
                self.assertEqual(watch.call_args[1]["hold_checks"], expected)


def review(login, state, commit="abc", body="", at="t1"):
    return {
        "user": {"login": login},
        "state": state,
        "commit_id": commit,
        "body": body,
        "submitted_at": at,
    }


def approval_snapshot(*reviews, **overrides):
    """A snapshot whose review events mirror `reviews`, as `take_snapshot` builds them."""
    events = {
        "review:{}".format(number): {
            "kind": "review",
            "id": number,
            "version": item["submitted_at"],
            "state": item["state"],
        }
        for number, item in enumerate(reviews)
    }
    events.update(overrides.pop("events", {}))
    taken = snapshot(events=events, **overrides)
    return dict(taken, author="pr-author", reviews=list(reviews))


APPROVE_BODY = "> **판정: ✅ APPROVE (LGTM)**\n\n본문"
CHANGES_BODY = "> **판정: 💬 변경 요청 (COMMENT)**\n\nAPPROVE 하려면 고쳐 주세요"


class PendingApproverTests(unittest.TestCase):
    def pending(self, *reviews, approvers=("review-bot",)):
        return pr_wait.pending_approvers(approval_snapshot(*reviews), approvers)

    def test_approval_of_the_head_commit_counts(self):
        self.assertEqual(self.pending(review("review-bot", "APPROVED")), [])
        self.assertEqual(self.pending(review("Review-Bot", "APPROVED")), [])

    def test_approval_of_an_earlier_commit_is_ignored(self):
        old = review("review-bot", "APPROVED", commit="old")
        self.assertEqual(self.pending(old), ["review-bot"])

    def test_latest_verdict_of_each_account_wins(self):
        approved = review("review-bot", "APPROVED", at="t1")
        for state in ("CHANGES_REQUESTED", "DISMISSED"):
            with self.subTest(state=state):
                later = review("review-bot", state, at="t2")
                self.assertEqual(self.pending(later, approved), ["review-bot"])
        rejected = review("review-bot", "CHANGES_REQUESTED", at="t0")
        self.assertEqual(self.pending(approved, rejected), [])

    def test_every_approver_is_needed(self):
        approved = review("review-bot", "APPROVED")
        self.assertEqual(
            self.pending(approved, approvers=("review-bot", "github-actions[bot]")),
            ["github-actions[bot]"],
        )

    def test_author_verdict_is_read_from_the_first_body_line(self):
        approved, waiting = [], ["pr-author"]
        for body, expected in (
            (APPROVE_BODY, approved),
            ("판정: APPROVE", approved),
            ("> **판정: ✅ APPROVE**\r\n\r\n본문", approved),
            (CHANGES_BODY, waiting),
            ("판정: 💬 변경 요청 (APPROVE 하려면 2건 수정)", waiting),
            ("판정: ❌ NOT APPROVED", waiting),
            ("판정: APPROVE 아님", waiting),
            ("판정: APPROVED", waiting),
        ):
            with self.subTest(body=body):
                verdict = review("pr-author", "COMMENTED", body=body)
                self.assertEqual(self.pending(verdict, approvers=("pr-author",)), expected)

    def test_author_reviews_without_a_verdict_keep_the_earlier_one(self):
        verdict = review("pr-author", "COMMENTED", body=APPROVE_BODY, at="t1")
        for body in ("", None, "답글입니다\n판정: 변경 요청"):
            with self.subTest(body=body):
                later = review("pr-author", "COMMENTED", body=body, at="t2")
                self.assertEqual(self.pending(verdict, later, approvers=("pr-author",)), [])

    def test_verdict_comment_of_another_account_is_ignored(self):
        comment = review("review-bot", "COMMENTED", body=APPROVE_BODY)
        self.assertEqual(self.pending(comment), ["review-bot"])


class ApprovalWatchTests(unittest.TestCase):
    approvers = ("review-bot",)

    def watch_polls(self, polls, **options):
        """Run `watch` on a fake clock and return its report and the number of snapshots."""
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds

        options.setdefault("approvers", self.approvers)
        options.setdefault("max_hours", 24.0)
        with mock.patch.object(pr_wait, "take_snapshot", side_effect=polls) as take, \
                mock.patch.object(pr_wait.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(pr_wait.time, "sleep", sleep), \
                mock.patch.object(pr_wait, "report") as report:
            self.assertEqual(pr_wait.watch("o/r", 1, 300, env={}, **options), 0)
        return report.call_args[0][0], take.call_count

    def test_already_approved_at_start_ends_without_waiting(self):
        approved = approval_snapshot(review("review-bot", "APPROVED"))
        payload, polls = self.watch_polls([approved])
        self.assertEqual(polls, 1)
        self.assertEqual(
            payload,
            {"reason": "approved", "events": [], "failed_checks": [],
             "repo": "o/r", "pr": 1, "head": "abc"},
        )

    def test_already_approved_at_start_reports_failing_checks(self):
        approved = [review("review-bot", "APPROVED")]
        failing = approval_snapshot(*approved, failed=["lint"])
        busy = approval_snapshot(*approved, failed=["lint"], running=["review"])
        for polls in ([failing], [busy, failing]):
            with self.subTest(polls=len(polls)):
                payload, taken = self.watch_polls(polls)
                self.assertEqual((payload["reason"], taken), ("approved", len(polls)))
                self.assertEqual(payload["failed_checks"], ["lint"])

    def test_approval_reports_what_arrived_with_it(self):
        approved = approval_snapshot(
            review("review-bot", "APPROVED"),
            events={"inline:1": event("t1")},
            failed=["lint"],
        )
        payload, _ = self.watch_polls([approval_snapshot(), approved])
        self.assertEqual(payload["reason"], "approved")
        self.assertEqual(sorted(item["kind"] for item in payload["events"]), ["inline", "review"])
        self.assertEqual(payload["failed_checks"], ["lint"])

    def test_approval_during_the_watch_reports_checks_failing_since_the_start(self):
        waiting = approval_snapshot(failed=["lint"])
        approved = approval_snapshot(review("review-bot", "APPROVED"), failed=["lint"])
        payload, _ = self.watch_polls([waiting, approved])
        self.assertEqual(
            (payload["reason"], payload["failed_checks"]), ("approved", ["lint"])
        )

    def test_approval_is_held_while_the_review_check_runs(self):
        reviews = [review("review-bot", "APPROVED")]
        busy = approval_snapshot(*reviews, running=["review"])
        payload, polls = self.watch_polls([busy, busy, approval_snapshot(*reviews)])
        self.assertEqual((payload["reason"], polls), ("approved", 3))
        self.assertNotIn("held_timeout", payload)

    def test_merge_is_reported_even_when_approved(self):
        busy = approval_snapshot(review("review-bot", "APPROVED"), running=["review"])
        payload, _ = self.watch_polls([busy, snapshot(state="merged")])
        self.assertEqual(payload["reason"], "merged")

    def test_activity_and_max_hours_list_who_has_not_approved(self):
        changes = approval_snapshot(review("review-bot", "CHANGES_REQUESTED"))
        payload, _ = self.watch_polls([approval_snapshot(), changes])
        self.assertEqual(
            (payload["reason"], payload["waiting_for"]), ("activity", ["review-bot"])
        )
        quiet = approval_snapshot()
        payload, _ = self.watch_polls([quiet, quiet], max_hours=300 / 3600)
        self.assertEqual(
            (payload["reason"], payload["waiting_for"]), ("max_hours", ["review-bot"])
        )

    def test_without_approver_an_approval_is_ordinary_activity(self):
        approved = approval_snapshot(review("review-bot", "APPROVED"))
        payload, polls = self.watch_polls([approval_snapshot(), approved], approvers=())
        self.assertEqual((payload["reason"], polls), ("activity", 2))
        self.assertNotIn("waiting_for", payload)
        payload, polls = self.watch_polls(
            [approved, approved], approvers=(), max_hours=300 / 3600
        )
        self.assertEqual(payload, {"reason": "max_hours", "repo": "o/r", "pr": 1})

    def test_snapshot_keeps_the_author_and_submitted_reviews(self):
        submitted = dict(review("review-bot", "APPROVED"), id=1)
        draft = dict(review("pr-author", "PENDING"), id=2)

        def fake_gh(path, env):
            if path.endswith("/pulls/1"):
                return {"head": {"sha": "abc"}, "state": "open", "user": {"login": "pr-author"}}
            if "/reviews" in path:
                return [submitted, draft]
            if "/check-runs" in path:
                return {"check_runs": []}
            if "/status" in path:
                return {"statuses": []}
            return []

        with mock.patch.object(pr_wait, "gh_json", side_effect=fake_gh):
            taken = pr_wait.take_snapshot("o/r", 1, {})
        self.assertEqual((taken["author"], taken["reviews"]), ("pr-author", [submitted]))
        self.assertEqual(pr_wait.pending_approvers(taken, ["review-bot"]), [])

    def test_approver_options_reach_watch(self):
        for options, expected in (
            ([], []),
            (["--approver", "review-bot", "--approver", "pr-author"], ["review-bot", "pr-author"]),
        ):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(pr_wait, "STATE_DIR", Path(tmp)), \
                    mock.patch.object(pr_wait.signal, "signal"), \
                    mock.patch.object(pr_wait, "watch", return_value=0) as watch:
                pr_wait.main(["--repo", "o/r", "--pr", "1"] + options)
                self.assertEqual(watch.call_args[1]["approvers"], expected)


if __name__ == "__main__":
    unittest.main()
