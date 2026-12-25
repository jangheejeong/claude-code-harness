# Claude Code Harness

A lean personal harness for consistent planning, implementation, review, and release work without replacing Claude Code's native behavior.

## What it contains

- Six agents: `explorer`, `planner`, `coder`, `tester`, `reviewer`, and `documenter`
- Ten skills: `/plan`, `/work`, `/review`, `/release`, `/setup`, `/orchestrator`, `/pr-explain`, `/sequence-brief`, `/pr-wait`, and `/frontend-design`
- Three safety hooks: destructive-command blocking, secret-file write protection, and blocking PR body writes without pr-explain
- One reminder hook: after `git push` or PR creation, and on session resume, it asks the session to start the `/pr-wait` watcher; it blocks nothing
- A conservative installer that links the canonical files globally and backs up only recognized legacy copies

There is no lifecycle hook loop, disk retry counter, external phase runner, agent announcement hook, or automatic post-edit lint. `/orchestrator` owns review retries inside the conversation.

## Recommended workflow

Let the main agent handle small edits directly. For non-trivial or risky changes, use:

```text
(/sequence-brief when a flow changes) → /plan → /work → /review → /release
```

- `/plan` records scope and acceptance criteria in `Plans.md`.
- `/work` implements one approved phase. A tester is optional.
- `/review` performs one independent pass across specification, security, correctness and maintainability, and performance and operations.
- `/release` prepares documentation, commits, pushes, or a PR only when explicitly invoked.
- `/orchestrator` coordinates the full flow and at most three review attempts, including the first review.
- `/pr-explain` builds a read-only guide that helps a human reviewer read a PR; `/review` still owns the verdict.
- `/sequence-brief` publishes a private sequence-diagram artifact (current flow, fixed flow, work plan) before work starts, then gets it reviewed and confirmed.
- `/pr-wait` starts a background script after this session opens a PR or pushes to one you created; it checks GitHub every 5 minutes until merge or close, spends no model tokens while quiet, and wakes the session only for new reviews, failed checks, or approval by every reviewer named with `--approver`; after that approval it keeps watching until merge or close.
- `/frontend-design` gives design guidance for new or reshaped UI (adapted from anthropics/skills, Apache-2.0).

Automation stops when a finding repeats unchanged, the verdict is unclear, or the third review is not approved.

## Models and effort

| Role | Model | Effort |
|---|---|---|
| New main sessions | Sonnet | high |
| planner, reviewer | Opus | high |
| coder, tester | Sonnet | high |
| explorer | Sonnet | medium |
| documenter | Sonnet | low |

Opus is reserved for high-consequence judgment, Sonnet handles implementation and verification, and lower effort is used where extra reasoning has limited value.

## Install

```bash
git clone https://github.com/jangheejeong/claude-code-harness.git
cd claude-code-harness
python3 scripts/install.py --workspace /path/to/your/workspace
```

The installer creates repository-backed global links, preserves unmanaged files and settings, backs up only known legacy copies, and removes retired harness hook registrations, `HARNESS_RUN_PHASE`, and the experimental Agent Teams value previously enabled by this harness. In workspace-local settings, it removes only retired harness hooks and exact duplicates of shared hooks while preserving permissions, MCP servers, and custom hooks. It never closes running sessions or deletes session history; configuration changes are most reliable in a new session.

Preview changes first with:

```bash
python3 scripts/install.py --workspace /path/to/your/workspace --dry-run
```

On a clean machine that does not need legacy cleanup, you can install via the native plugin marketplace instead (use either `install.py` or the plugin, not both, to avoid duplicate hook execution; plugin-installed skills are invoked under the `/code-harness:<skill>` namespace such as `/code-harness:plan`): `claude plugin marketplace add jangheejeong/claude-code-harness && claude plugin install code-harness@jangheejeong-harness`

## Verify

```bash
python3 -m unittest discover -s tests -v
bash .claude/hooks/tests/run-tests.sh
```

Use `/skills` in a new Claude Code session to confirm discovery. Existing skill and agent directories are reloaded while Claude Code is running, but a new session is the most reliable way to verify hook configuration changes.

For new main sessions, the recommended user setting is `"model": "sonnet"` with `"effortLevel": "high"`. Resumed sessions keep their saved model.

See [HARNESS.md](HARNESS.md) for operating rules and troubleshooting.

## Design references

- [Claude Code skills](https://code.claude.com/docs/en/skills)
- [Claude Code subagents](https://code.claude.com/docs/en/sub-agents)
- [Claude Code hooks](https://code.claude.com/docs/en/hooks)
- [Claude Code model configuration](https://code.claude.com/docs/en/model-config)
