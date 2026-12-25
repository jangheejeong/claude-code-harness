import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude/hooks/remind-pr-wait.sh"


def run_hook(stdin, cwd=None):
    return subprocess.run(
        ["bash", str(HOOK)], input=stdin, capture_output=True, text=True, timeout=30, cwd=cwd
    )


def additional_context(hook_input):
    completed = run_hook(json.dumps(hook_input))
    assert completed.returncode == 0, completed
    if not completed.stdout:
        return None
    output = json.loads(completed.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == hook_input["hook_event_name"], output
    return output["additionalContext"]


def bash_context(command, **extra):
    return additional_context(
        dict(
            hook_event_name="PostToolUse",
            tool_name="Bash",
            tool_input={"command": command},
            **extra,
        )
    )


class PostToolUseTests(unittest.TestCase):
    def test_push_and_pr_create_add_the_reminder(self):
        for command in (
            "git push",
            "git push -u origin feature/x",
            "git -C /work/repo push origin HEAD",
            'git -C "/work/my repo" -c push.default=current push',
            'git -c user.name="A B" push',
            "git commit -m 'x' && git push 2>&1 | tail -3",
            "echo start # it's next\ngit push",
            "git push \\\n  origin feature/x",
            "GH_TOKEN=x rtk git push",
            "git push origin :old new-branch",
            "git -C $(pwd) push",
            "out=$(git push 2>&1)",
            "env -u NAME git push",
            "env -i HOME=/tmp/h git push",
            "gh -R o/r pr create --fill",
            "gh --repo=o/r pr create --fill",
            "gh pr create --title x --body-file b.md",
            "/opt/homebrew/bin/gh pr new --fill",
            'cat > b.md <<EOF\nbody\nEOF\ngh pr create --body-file b.md',
            "cat > b.md <<'END-OF.md'\nbody\nEND-OF.md\ngit push",
            "cat <<MISSING\ncat <<EOF\nbody\nEOF\ngit push",
        ):
            with self.subTest(command=command):
                self.assertIn("pr-wait", bash_context(command))

    def test_other_commands_stay_silent(self):
        for command in (
            "git status",
            "git stash push -m wip",
            "git push --dry-run origin main",
            "git push -n",
            "git push --delete origin old",
            "git push origin -d old",
            "git push origin :old",
            'git push origin ":old" 2>&1',
            "git push --help",
            'git commit -m "docs: run git push; then gh pr create"',
            "echo git push",
            'echo "a && git push"',
            "ls # git push",
            "cat > notes.md <<'EOF'\ngit push\nEOF",
            "cat > notes.md <<END-OF.md\ngit push\nEND-OF.md",
            'git commit -m "$(cat <<\'EOF\'\nsay "git push"\ngit push\nEOF\n)"',
            "gh pr view 12",
            "gh pr create --help",
            "gh -R o/r pr view 12",
            "env -u git push-tool",
            "echo $(pwd) git push",
            "",
        ):
            with self.subTest(command=command):
                self.assertIsNone(bash_context(command))

    def test_json_module_in_the_working_directory_is_not_run(self):
        hook_input = {"hook_event_name": "PostToolUse", "tool_input": {"command": "git push"}}
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "ran"
            (Path(folder) / "json.py").write_text("open({!r}, 'w').close()\n".format(str(marker)))
            completed = run_hook(json.dumps(hook_input), cwd=folder)
            self.assertFalse(marker.exists())
        self.assertIn("pr-wait", completed.stdout)

    def test_long_commands_do_not_slow_the_hook(self):
        for name, command in (
            ("digit run", "echo " + "1" * 20_000),
            ("unterminated heredocs", "cat <<END-OF\n" * 5_000),
        ):
            with self.subTest(name):
                started = time.monotonic()
                self.assertIsNone(bash_context(command))
                self.assertLess(time.monotonic() - started, 1.0)

    def test_large_tool_output_does_not_break_the_hook(self):
        response = {"stdout": "x" * 2_000_000}
        self.assertIn("pr-wait", bash_context("git push", tool_response=response))


class SessionStartTests(unittest.TestCase):
    def test_only_resume_adds_the_reminder(self):
        for source in ("startup", "clear", "compact"):
            with self.subTest(source=source):
                self.assertIsNone(
                    additional_context({"hook_event_name": "SessionStart", "source": source})
                )
        context = additional_context({"hook_event_name": "SessionStart", "source": "resume"})
        self.assertIn("다시 띄우세요", context)


class BrokenInputTests(unittest.TestCase):
    def test_bad_input_exits_zero_and_silent(self):
        for stdin in (
            "",
            "not-json",
            "[]",
            "{}",
            '{"hook_event_name": "PostToolUse"}',
            '{"hook_event_name": "PostToolUse", "tool_input": {"command": 7}}',
        ):
            with self.subTest(stdin=stdin):
                completed = run_hook(stdin)
                self.assertEqual((completed.returncode, completed.stdout), (0, ""))

    def test_python_error_is_left_on_stderr(self):
        completed = run_hook("not-json")
        self.assertEqual(completed.returncode, 0)
        self.assertIn("JSONDecodeError", completed.stderr)


if __name__ == "__main__":
    unittest.main()
