import copy
import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def installer():
    spec = importlib.util.spec_from_file_location("installer", ROOT / "scripts/install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.global_root = Path(self.temporary.name) / "home with spaces" / ".claude"
        self.workspace = Path(self.temporary.name) / "workspace"
        self.workspace.mkdir(parents=True)

    def install(self, workspace=True):
        return installer().install(
            ROOT,
            self.global_root,
            self.workspace if workspace else None,
        )

    def test_global_install_is_idempotent_and_preserves_user_settings(self):
        self.global_root.mkdir(parents=True)
        custom = {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": "custom-user-hook"}],
        }
        settings = {
            "other": "keep",
            "env": {
                "HARNESS_RUN_PHASE": str(ROOT / "scripts/harness/run_phase.py"),
                "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1",
                "KEEP_ME": "yes",
            },
            "hooks": {"PreToolUse": [custom]},
        }
        settings_path = self.global_root / "settings.json"
        settings_path.write_text(json.dumps(settings))

        first = self.install(workspace=False)
        first_settings = settings_path.read_bytes()
        second = self.install(workspace=False)

        self.assertEqual(first["links_updated"], 20)
        self.assertEqual(second["links_updated"], 0)
        self.assertEqual(second["settings_updated"], 0)
        self.assertEqual(first_settings, settings_path.read_bytes())
        installed = json.loads(settings_path.read_text())
        self.assertEqual(installed["other"], "keep")
        self.assertEqual(installed["env"], {"KEEP_ME": "yes"})
        self.assertIn(custom, installed["hooks"]["PreToolUse"])
        self.assertEqual(len(installed["hooks"]["PreToolUse"]), 4)
        self.assertEqual(
            (self.global_root / "agents/reviewer.md").resolve(),
            ROOT / ".claude/agents/reviewer.md",
        )
        self.assertEqual(
            (self.global_root / "skills/review").resolve(),
            ROOT / ".claude/skills/review",
        )

    def test_pr_wait_reminder_is_registered_once_beside_other_hooks(self):
        self.global_root.mkdir(parents=True)
        other_tool = {
            "matcher": "*",
            "hooks": [{"type": "command", "command": "other-tool-hook"}],
        }
        settings_path = self.global_root / "settings.json"
        settings_path.write_text(
            json.dumps(
                {"hooks": {"PostToolUse": [other_tool], "SessionStart": [other_tool]}}
            )
        )

        self.install(workspace=False)
        second = self.install(workspace=False)

        hooks = json.loads(settings_path.read_text())["hooks"]
        reminder = self.global_root / "hooks/remind-pr-wait.sh"
        handler = {"type": "command", "command": shlex.join([str(reminder)])}
        self.assertEqual(second["settings_updated"], 0)
        self.assertEqual(
            hooks["PostToolUse"],
            [other_tool, {"matcher": "Bash", "hooks": [handler]}],
        )
        self.assertEqual(
            hooks["SessionStart"],
            [other_tool, {"matcher": "resume", "hooks": [handler]}],
        )
        self.assertEqual(reminder.resolve(), ROOT / ".claude/hooks/remind-pr-wait.sh")
        self.assertTrue(os.access(str(reminder), os.X_OK))

    def test_non_harness_agent_teams_value_is_preserved(self):
        self.global_root.mkdir(parents=True)
        settings_path = self.global_root / "settings.json"
        settings_path.write_text(
            json.dumps(
                {"env": {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "0"}}
            )
        )

        self.install(workspace=False)

        installed = json.loads(settings_path.read_text())
        self.assertEqual(
            installed["env"]["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"],
            "0",
        )

    def test_workspace_local_removes_only_retired_and_duplicate_hooks(self):
        workspace_claude = self.workspace / ".claude"
        workspace_claude.mkdir(parents=True)
        duplicate = {
            "matcher": "Edit|Write",
            "hooks": [
                {
                    "type": "command",
                    "command": "project-frontend-context",
                }
            ],
        }
        (workspace_claude / "settings.json").write_text(
            json.dumps({"hooks": {"PostToolUse": [duplicate]}})
        )
        custom = {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": "custom-local-hook"}],
        }
        local_settings = workspace_claude / "settings.local.json"
        local_settings.write_text(
            json.dumps(
                {
                    "permissions": {"allow": ["Bash(git status)"]},
                    "enabledMcpjsonServers": ["jira"],
                    "hooks": {
                        "PostToolUse": [duplicate],
                        "PreToolUse": [
                            {
                                "matcher": "Bash",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": '"$CLAUDE_PROJECT_DIR"/.claude/hooks/block-destructive.sh',
                                    }
                                ],
                            },
                            custom,
                        ],
                        "SubagentStop": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": '"$CLAUDE_PROJECT_DIR"/.claude/hooks/announce-agent.sh',
                                    }
                                ]
                            }
                        ],
                    },
                }
            )
        )

        self.install()

        installed = json.loads(local_settings.read_text())
        self.assertEqual(installed["permissions"], {"allow": ["Bash(git status)"]})
        self.assertEqual(installed["enabledMcpjsonServers"], ["jira"])
        self.assertEqual(installed["hooks"], {"PreToolUse": [custom]})

    def test_exact_workspace_duplicates_and_retired_state_are_backed_up(self):
        workspace_claude = self.workspace / ".claude"
        agent = workspace_claude / "agents/coder.md"
        skill = workspace_claude / "skills/review"
        hook = workspace_claude / "hooks/block-destructive.sh"
        state = workspace_claude / "notes/loop-state.json"
        agent.parent.mkdir(parents=True)
        skill.mkdir(parents=True)
        hook.parent.mkdir(parents=True)
        state.parent.mkdir(parents=True)
        shutil.copy2(ROOT / ".claude/agents/coder.md", agent)
        shutil.copy2(ROOT / ".claude/skills/review/SKILL.md", skill / "SKILL.md")
        shutil.copy2(ROOT / ".claude/hooks/block-destructive.sh", hook)
        state.write_text('{"attempt": 2}')

        result = self.install()

        self.assertFalse(agent.exists())
        self.assertFalse(skill.exists())
        self.assertFalse(hook.exists())
        self.assertFalse(state.exists())
        self.assertEqual(result["managed_duplicates_removed"], 4)
        self.assertEqual(len(result["backups"]), 4)
        self.assertTrue(all(Path(path).exists() for path in result["backups"]))

    def test_multi_file_skill_duplicate_is_backed_up_and_unmanaged_extra_is_refused(self):
        workspace_skill = self.workspace / ".claude/skills/pr-wait"
        shutil.copytree(ROOT / ".claude/skills/pr-wait", workspace_skill)
        pycache = workspace_skill / "scripts/__pycache__"
        pycache.mkdir(parents=True, exist_ok=True)
        (pycache / "pr_wait.cpython-311.pyc").write_bytes(b"bytecode")

        result = self.install()

        self.assertFalse(workspace_skill.exists())
        self.assertEqual(result["managed_duplicates_removed"], 1)

        global_skill = self.global_root / "skills/pr-wait"
        global_skill.unlink()
        shutil.copytree(ROOT / ".claude/skills/pr-wait", global_skill)
        (global_skill / "custom-note.txt").write_text("user customization")

        with self.assertRaises(ValueError):
            self.install(workspace=False)
        self.assertTrue((global_skill / "custom-note.txt").exists())

        partial = Path(self.temporary.name) / "partial-pr-wait"
        partial.mkdir(parents=True)
        shutil.copy2(ROOT / ".claude/skills/pr-wait/SKILL.md", partial / "SKILL.md")
        self.assertFalse(
            installer().known_skill_dir(
                partial,
                "pr-wait",
                ROOT / ".claude/skills/pr-wait",
                {},
            )
        )

    def test_skill_dir_rejects_empty_subdirs_symlinks_and_partial_legacy_copies(self):
        module = installer()
        pr_wait_source = ROOT / ".claude/skills/pr-wait"
        manifest = module.load_manifest(ROOT)

        empty_subdir = Path(self.temporary.name) / "empty-subdir-skill"
        shutil.copytree(pr_wait_source, empty_subdir)
        (empty_subdir / "empty-notes").mkdir()
        self.assertFalse(
            module.known_skill_dir(empty_subdir, "pr-wait", pr_wait_source, manifest)
        )

        cache_only_subdir = Path(self.temporary.name) / "cache-only-subdir-skill"
        shutil.copytree(pr_wait_source, cache_only_subdir)
        only_cache = cache_only_subdir / "stale-pkg/__pycache__"
        only_cache.mkdir(parents=True)
        (only_cache / "orphan.cpython-311.pyc").write_bytes(b"bytecode")
        self.assertFalse(
            module.known_skill_dir(
                cache_only_subdir, "pr-wait", pr_wait_source, manifest
            )
        )

        outside_file = Path(self.temporary.name) / "outside.txt"
        outside_file.write_text("outside")
        symlink_file_skill = Path(self.temporary.name) / "symlink-file-skill"
        shutil.copytree(pr_wait_source, symlink_file_skill)
        (symlink_file_skill / "linked.txt").symlink_to(outside_file)
        self.assertFalse(
            module.known_skill_dir(
                symlink_file_skill, "pr-wait", pr_wait_source, manifest
            )
        )

        outside_dir = Path(self.temporary.name) / "outside-dir"
        outside_dir.mkdir()
        symlink_dir_skill = Path(self.temporary.name) / "symlink-dir-skill"
        shutil.copytree(pr_wait_source, symlink_dir_skill)
        (symlink_dir_skill / "linked-dir").symlink_to(
            outside_dir, target_is_directory=True
        )
        self.assertFalse(
            module.known_skill_dir(
                symlink_dir_skill, "pr-wait", pr_wait_source, manifest
            )
        )

        self.assertTrue(manifest.get("skills/pr-wait/SKILL.md"))
        legacy_bytes = b"legacy pr-wait SKILL.md content"
        legacy_manifest = copy.deepcopy(manifest)
        legacy_manifest["skills/pr-wait/SKILL.md"] = [
            hashlib.sha256(legacy_bytes).hexdigest()
        ]

        partial_legacy = self.global_root / "skills/pr-wait"
        partial_legacy.mkdir(parents=True)
        (partial_legacy / "SKILL.md").write_bytes(legacy_bytes)
        self.assertFalse(
            module.known_skill_dir(
                partial_legacy, "pr-wait", pr_wait_source, legacy_manifest
            )
        )
        with mock.patch.object(module, "load_manifest", return_value=legacy_manifest):
            with self.assertRaises(ValueError):
                module.install(ROOT, self.global_root)

        (partial_legacy / "scripts").mkdir()
        shutil.copy2(
            pr_wait_source / "scripts/pr_wait.py",
            partial_legacy / "scripts/pr_wait.py",
        )
        self.assertTrue(
            module.known_skill_dir(
                partial_legacy, "pr-wait", pr_wait_source, legacy_manifest
            )
        )
        with mock.patch.object(module, "load_manifest", return_value=legacy_manifest):
            result = module.install(ROOT, self.global_root)
        self.assertEqual(result["links_updated"], 20)
        self.assertEqual(len(result["backups"]), 1)
        self.assertEqual(
            (self.global_root / "skills/pr-wait").resolve(),
            pr_wait_source,
        )

    def test_retired_hook_registration_is_removed_but_custom_hook_is_kept(self):
        self.global_root.mkdir(parents=True)
        hooks_dir = self.global_root / "hooks"
        custom = {"type": "command", "command": "custom-stop-hook"}
        retired = {
            "type": "command",
            "command": shlex.join([str(hooks_dir / "enforce-loop.sh")]),
        }
        settings_path = self.global_root / "settings.json"
        settings_path.write_text(
            json.dumps(
                {
                    "hooks": {
                        "Stop": [{"hooks": [retired, custom]}],
                    }
                }
            )
        )

        self.install(workspace=False)

        installed = json.loads(settings_path.read_text())["hooks"]
        self.assertEqual(installed["Stop"], [{"hooks": [custom]}])
        self.assertIn("PreToolUse", installed)

    def test_workspace_project_variable_hook_registration_is_removed(self):
        module = installer()
        workspace_claude = self.workspace / ".claude"
        hooks = workspace_claude / "hooks"
        hooks.mkdir(parents=True)
        retired = hooks / "enforce-loop.sh"
        retired.write_bytes(b"old managed loop hook")
        manifest = module.load_manifest(ROOT)
        manifest["hooks/enforce-loop.sh"] = [
            hashlib.sha256(retired.read_bytes()).hexdigest()
        ]
        settings = workspace_claude / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "hooks": {
                        "Stop": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": '"$CLAUDE_PROJECT_DIR"/.claude/hooks/enforce-loop.sh',
                                    },
                                    {
                                        "type": "command",
                                        "command": "${CLAUDE_PROJECT_DIR}/.claude/hooks/enforce-loop.sh",
                                    },
                                ]
                            }
                        ]
                    }
                }
            )
        )

        with mock.patch.object(module, "load_manifest", return_value=manifest):
            module.install(ROOT, self.global_root, self.workspace)

        self.assertFalse(retired.exists())
        self.assertEqual(json.loads(settings.read_text()).get("hooks"), {})

    def test_unknown_collision_is_refused_before_any_mutation(self):
        collision = self.global_root / "skills/review"
        collision.mkdir(parents=True)
        (collision / "SKILL.md").write_text("my custom review workflow")

        with self.assertRaises(ValueError):
            self.install(workspace=False)

        self.assertEqual(
            (collision / "SKILL.md").read_text(),
            "my custom review workflow",
        )
        self.assertFalse((self.global_root / "agents/planner.md").exists())

    def test_symlinked_workspace_claude_is_refused_before_mutation(self):
        self.global_root.mkdir(parents=True)
        sentinel = self.global_root / "sentinel.txt"
        sentinel.write_text("keep")
        (self.workspace / ".claude").symlink_to(
            self.global_root,
            target_is_directory=True,
        )

        with self.assertRaises(ValueError):
            self.install()

        self.assertEqual(sentinel.read_text(), "keep")
        self.assertFalse((self.global_root / "agents/planner.md").exists())

    def test_only_known_retired_files_or_exact_links_are_removed(self):
        module = installer()
        hooks = self.global_root / "hooks"
        hooks.mkdir(parents=True)
        unknown = hooks / "enforce-loop.sh"
        unknown.write_text("custom hook")
        settings = self.global_root / "settings.json"
        custom_registration = {
            "type": "command",
            "command": str(unknown),
        }
        settings.write_text(
            json.dumps({"hooks": {"Stop": [{"hooks": [custom_registration]}]}})
        )
        manifest = module.load_manifest(ROOT)
        manifest["hooks/record-verdict.sh"] = [
            hashlib.sha256(b"old managed hook").hexdigest()
        ]
        known = hooks / "record-verdict.sh"
        known.write_bytes(b"old managed hook")

        with mock.patch.object(module, "load_manifest", return_value=manifest):
            result = module.install(ROOT, self.global_root)

        self.assertEqual(unknown.read_text(), "custom hook")
        self.assertFalse(known.exists())
        self.assertEqual(result["managed_duplicates_removed"], 1)
        self.assertEqual(
            json.loads(settings.read_text())["hooks"]["Stop"],
            [{"hooks": [custom_registration]}],
        )

    def test_dry_run_reports_without_mutating(self):
        self.global_root.mkdir(parents=True)
        settings = self.global_root / "settings.json"
        original = '{"custom": true}\n'
        settings.write_text(original)

        result = installer().install(
            ROOT,
            self.global_root,
            self.workspace,
            dry_run=True,
        )

        self.assertTrue(result["dry_run"])
        self.assertEqual(result["links_updated"], 20)
        self.assertEqual(result["settings_updated"], 1)
        self.assertEqual(result["backups"], [])
        self.assertEqual(settings.read_text(), original)
        self.assertFalse((self.global_root / "agents/planner.md").exists())


if __name__ == "__main__":
    unittest.main()
