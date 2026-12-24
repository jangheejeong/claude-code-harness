#!/usr/bin/env python3
"""Wait for something new on one pull request without spending model tokens.

Polls GitHub with `gh api` every few minutes and stays silent while nothing
changes. Exits with a short JSON report as soon as a comment, review, failed
check, or merge/close shows up, so the session that started it in the
background is woken up only when there is work to do.

While a review check-run (default name `review`) is queued or in progress on the
head commit, changes are held back and reported together once it finishes, or
after `--max-hold-minutes`. Merge or close is reported right away.

With `--approver` (repeatable) the wait also ends with `approved` once every
named account has approved the head commit, even if that is already true at the
start; the same hold applies. Only reviews on the head commit count, so a new
commit voids earlier approvals. GitHub does not let the PR author approve, so a
`COMMENTED` review by the author counts by the `판정:` on its first line: it
approves only when `APPROVE` (after an optional ✅) directly follows and nothing
but `(` or `*` comes next. Checks already failing on an approved PR at the start
are reported with the approval. `activity` and `max_hours` reports list who has not
approved yet in `waiting_for`.

Exit codes: 0 reported (change, approval, merge, timeout, or stop), 2 GitHub kept failing,
3 already watching this PR.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

STATE_DIR = Path.home() / ".claude" / "pr-wait"
MAX_CONSECUTIVE_ERRORS = 3
POLL_ERRORS = (subprocess.SubprocessError, json.JSONDecodeError, KeyError, OSError)
FAILED_CONCLUSIONS = {"failure", "timed_out", "cancelled", "action_required"}
RUNNING_STATUSES = {"queued", "in_progress"}
DEFAULT_HOLD_CHECKS = ("review",)
DEFAULT_MAX_HOLD_MINUTES = 40.0
VERDICT_MARKER = "판정:"
# Text after the marker: "APPROVE 아님" or "NOT APPROVED" must not pass.
APPROVING_VERDICT = re.compile(r"\s*(?:✅\s*)?APPROVE\s*(?:$|\(|\*)")


def gh_json(path: str, env: Dict[str, str]) -> object:
    """Return the parsed JSON of one paginated `gh api` GET."""
    output = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", path],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    ).stdout
    pages = json.loads(output)
    if pages and isinstance(pages[0], list):
        return [item for page in pages for item in page]
    return pages[0] if len(pages) == 1 else pages


def fetch_check_runs(repo: str, head: str, env: Dict[str, str]) -> List[Dict[str, object]]:
    runs = gh_json("repos/{}/commits/{}/check-runs?per_page=100".format(repo, head), env)
    if isinstance(runs, dict):
        return runs.get("check_runs", [])
    return [run for page in runs for run in page.get("check_runs", [])]


def login_of(item: Dict[str, object]) -> str:
    return (item.get("user") or {}).get("login", "")


def take_snapshot(repo: str, pr: int, env: Dict[str, str]) -> Dict[str, object]:
    """Collect what can change on the PR, keyed so two snapshots can be diffed."""
    pull = gh_json("repos/{}/pulls/{}".format(repo, pr), env)
    head = pull["head"]["sha"]
    state = "merged" if pull.get("merged") else pull["state"]
    if state != "open":
        return {"state": state, "head": head, "events": {}, "failed_checks": [], "running_checks": []}
    # Read check-runs before comments: a run seen as finished has already posted its reviews.
    check_runs = fetch_check_runs(repo, head, env)
    events = {}
    reviews = []
    for kind, path in (
        ("inline", "repos/{}/pulls/{}/comments?per_page=100".format(repo, pr)),
        ("comment", "repos/{}/issues/{}/comments?per_page=100".format(repo, pr)),
        ("review", "repos/{}/pulls/{}/reviews?per_page=100".format(repo, pr)),
    ):
        for item in gh_json(path, env):
            if kind == "review":
                if item.get("state") == "PENDING":
                    continue  # an unsubmitted draft review of the token owner
                reviews.append(item)
            key = "{}:{}".format(kind, item["id"])
            events[key] = {
                "kind": kind,
                "id": item["id"],
                "author": login_of(item),
                "version": item.get("updated_at") or item.get("submitted_at") or "",
                "path": item.get("path"),
                "state": item.get("state"),
            }
    failed = {
        run["name"] for run in check_runs if run.get("conclusion") in FAILED_CONCLUSIONS
    }
    status = gh_json("repos/{}/commits/{}/status?per_page=100".format(repo, head), env)
    for page in status if isinstance(status, list) else [status]:
        failed.update(
            item["context"]
            for item in page.get("statuses", [])
            if item.get("state") in ("failure", "error")
        )
    return {
        "state": state,
        "head": head,
        "events": events,
        "author": login_of(pull),
        "reviews": reviews,
        "failed_checks": sorted(failed),
        "running_checks": sorted(
            {run["name"] for run in check_runs if run.get("status") in RUNNING_STATUSES}
        ),
    }


def _event_signature(event: Dict[str, object]) -> tuple:
    """Reviews have no `updated_at`; a dismissal only changes `state`."""
    return (event.get("version"), event.get("state"))


def describe_change(before: Dict[str, object], after: Dict[str, object]) -> Optional[Dict[str, object]]:
    """Return what is new in `after`, or None when nothing a reviewer did changed."""
    if after["state"] != "open":
        return {"reason": after["state"]}
    new_events = [
        event
        for key, event in after["events"].items()
        if _event_signature(before["events"].get(key, {})) != _event_signature(event)
    ]
    # A new head reruns the checks, so a check failing again under the same name is new.
    known_failures = set(before["failed_checks"]) if after["head"] == before["head"] else set()
    new_failures = sorted(set(after["failed_checks"]) - known_failures)
    if not new_events and not new_failures:
        return None
    return {"reason": "activity", "events": new_events, "failed_checks": new_failures}


def review_verdict(review: Dict[str, object], pr_author: str) -> Optional[bool]:
    """True if the review approves, False if it does not, None if it gives no verdict."""
    state = review.get("state")
    if state == "APPROVED":
        return True
    if state in ("CHANGES_REQUESTED", "DISMISSED"):
        return False
    if state == "COMMENTED" and login_of(review).lower() == pr_author.lower():
        return body_verdict(review.get("body") or "")
    return None


def body_verdict(body: str) -> Optional[bool]:
    """Read the verdict line a PR author writes instead of approving."""
    first_line = body.strip().partition("\n")[0]
    _, marker, verdict = first_line.partition(VERDICT_MARKER)
    return bool(APPROVING_VERDICT.match(verdict)) if marker else None


def pending_approvers(snapshot: Dict[str, object], approvers: Sequence[str]) -> List[str]:
    """Return the approvers whose latest verdict on the head commit is not an approval."""
    latest = {}
    for review in sorted(snapshot["reviews"], key=lambda item: item.get("submitted_at") or ""):
        if review.get("commit_id") != snapshot["head"]:
            continue
        verdict = review_verdict(review, snapshot["author"])
        if verdict is not None:
            latest[login_of(review).lower()] = verdict
    return [name for name in approvers if not latest.get(name.lower())]


def waiting_field(snapshot: Dict[str, object], approvers: Sequence[str]) -> Dict[str, List[str]]:
    """The `waiting_for` part of a report; empty without `--approver`."""
    if not approvers:
        return {}
    return {"waiting_for": pending_approvers(snapshot, approvers)}


def describe_update(
    before: Dict[str, object], after: Dict[str, object], approvers: Sequence[str]
) -> Optional[Dict[str, object]]:
    """Return the report that should end the wait, or None to keep waiting."""
    change = describe_change(before, after)
    if not approvers or after["state"] != "open":
        return change
    waiting = pending_approvers(after, approvers)
    if not waiting:
        arrived = change or {}
        return {
            "reason": "approved",
            "events": arrived.get("events", []),
            "failed_checks": arrived.get("failed_checks", []),
        }
    return None if change is None else dict(change, waiting_for=waiting)


def comparison_baseline(
    first: Dict[str, object], approvers: Sequence[str]
) -> Dict[str, object]:
    """Return what later snapshots are compared with.

    An already approved PR ends the wait before any poll could find a failure new,
    so none of its failed checks count as known."""
    if approvers and not pending_approvers(first, approvers):
        return dict(first, failed_checks=[])
    return first


def is_any_check_running(snapshot: Dict[str, object], names: Sequence[str]) -> bool:
    return not set(names).isdisjoint(snapshot["running_checks"])


def lock_path(repo: str, pr: int) -> Path:
    return STATE_DIR / "{}__{}.pid".format(repo.replace("/", "__"), pr)


def claim_lock(repo: str, pr: int) -> Optional[Path]:
    """Write a pid file for this PR; return None if a live watcher already owns it.

    Two watchers starting in the same instant can both pass; that is rare enough
    to accept here."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = lock_path(repo, pr)
    try:
        pid = int(lock.read_text().strip())
        if pid > 0:
            os.kill(pid, 0)
            return None
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        pass
    lock.write_text(str(os.getpid()))
    return lock


def gh_env(gh_user: Optional[str]) -> Dict[str, str]:
    """Environment for `gh`, switched to another logged-in account when asked."""
    env = dict(os.environ)
    if gh_user:
        token = subprocess.run(
            ["gh", "auth", "token", "-u", gh_user],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()
        if not token:
            raise OSError("empty gh token")
        env["GH_TOKEN"] = token
    return env


def error_report(error: BaseException) -> Dict[str, object]:
    """Name the failure; for `gh` add its exit code and first stderr line (never the token)."""
    payload = {"reason": "error", "detail": type(error).__name__}
    if isinstance(error, subprocess.CalledProcessError):
        lines = (error.stderr or "").strip().splitlines()
        payload.update(returncode=error.returncode, stderr=lines[0][:200] if lines else "")
    return payload


def report(payload: Dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def watch(
    repo: str,
    pr: int,
    interval: int,
    max_hours: float,
    env: Dict[str, str],
    hold_checks: Sequence[str] = DEFAULT_HOLD_CHECKS,
    max_hold_minutes: float = DEFAULT_MAX_HOLD_MINUTES,
    approvers: Sequence[str] = (),
) -> int:
    deadline = time.monotonic() + max_hours * 3600
    baseline = None
    for attempt in range(MAX_CONSECUTIVE_ERRORS):
        try:
            baseline = take_snapshot(repo, pr, env)
            break
        except POLL_ERRORS as error:
            if attempt + 1 == MAX_CONSECUTIVE_ERRORS:
                report(error_report(error))
                return 2
            time.sleep(min(interval, 30))
    if baseline["state"] != "open":
        report({"reason": baseline["state"], "repo": repo, "pr": pr})
        return 0
    current, baseline = baseline, comparison_baseline(baseline, approvers)
    # Only an already approved PR has something to report before the first poll.
    change = describe_update(baseline, current, approvers)
    if change is not None and not is_any_check_running(current, hold_checks):
        report(dict(change, repo=repo, pr=pr, head=current["head"]))
        return 0
    errors = 0
    hold_until = None
    while time.monotonic() < deadline:
        time.sleep(interval)
        try:
            current = take_snapshot(repo, pr, env)
        except POLL_ERRORS as error:
            errors += 1
            if errors >= MAX_CONSECUTIVE_ERRORS:
                report(error_report(error))
                return 2
            continue
        errors = 0
        change = describe_update(baseline, current, approvers)
        if change is None:
            continue
        if is_any_check_running(current, hold_checks):
            # Capped by the deadline so that a held change is not lost to `max_hours`.
            hold_until = hold_until or min(deadline, time.monotonic() + max_hold_minutes * 60)
            if time.monotonic() < hold_until:
                continue
            change["held_timeout"] = True
        report(dict(change, repo=repo, pr=pr, head=current["head"]))
        return 0
    report(dict(waiting_field(current, approvers), reason="max_hours", repo=repo, pr=pr))
    return 0


def _stop_on_sigterm(*_: object) -> None:
    report({"reason": "terminated"})
    sys.exit(0)


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--interval", type=int, default=300, help="seconds between polls")
    parser.add_argument("--max-hours", type=float, default=24.0)
    parser.add_argument("--gh-user", help="logged-in gh account to use for this repo")
    parser.add_argument(
        "--approver",
        action="append",
        default=[],
        metavar="LOGIN",
        help="end the wait once every one of these approved the head commit; repeatable",
    )
    holding = parser.add_mutually_exclusive_group()
    holding.add_argument(
        "--hold-while-running",
        action="append",
        metavar="NAME",
        help="check-run to wait for before reporting; repeatable (default: review)",
    )
    holding.add_argument(
        "--no-hold",
        action="store_const",
        const=[],
        dest="hold_while_running",
        help="report changes without waiting for any check-run",
    )
    parser.add_argument("--max-hold-minutes", type=float, default=DEFAULT_MAX_HOLD_MINUTES)
    args = parser.parse_args(argv)
    if args.pr < 1 or args.interval < 1 or args.max_hours <= 0 or args.max_hold_minutes <= 0:
        parser.error("--pr and --interval must be >= 1, --max-hours and --max-hold-minutes > 0")
    hold_checks = args.hold_while_running
    if hold_checks is None:
        hold_checks = DEFAULT_HOLD_CHECKS
    parts = args.repo.split("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo) or any(
        part in (".", "..") for part in parts
    ):
        parser.error("--repo must be owner/name")

    # Stopping the background task sends SIGTERM; exit normally so `finally` removes the lock.
    signal.signal(signal.SIGTERM, _stop_on_sigterm)
    lock = claim_lock(args.repo, args.pr)
    if lock is None:
        try:
            owner = lock_path(args.repo, args.pr).read_text().strip()
        except OSError:
            owner = ""
        report({"reason": "already_watching", "repo": args.repo, "pr": args.pr, "pid": owner})
        return 3
    try:
        try:
            env = gh_env(args.gh_user)
        except POLL_ERRORS as error:
            report(error_report(error))
            return 2
        return watch(
            args.repo,
            args.pr,
            args.interval,
            args.max_hours,
            env,
            hold_checks=hold_checks,
            max_hold_minutes=args.max_hold_minutes,
            approvers=args.approver,
        )
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
