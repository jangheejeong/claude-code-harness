import json
import os
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
AGENTS = {
    "planner": ("opus", "high"),
    "reviewer": ("opus", "high"),
    "coder": ("sonnet", "high"),
    "tester": ("sonnet", "high"),
    "explorer": ("sonnet", "medium"),
    "documenter": ("sonnet", "low"),
}
SKILLS = (
    "plan",
    "work",
    "review",
    "release",
    "setup",
    "orchestrator",
    "pr-explain",
    "sequence-brief",
    "pr-wait",
    "frontend-design",
)


def frontmatter(path):
    source = path.read_text()
    header = source.split("---", 2)[1]
    return {
        key: value.strip().strip('"')
        for key, value in re.findall(r"^([A-Za-z-]+):[ \t]*(.*)$", header, re.M)
    }


class ContractTests(unittest.TestCase):
    def test_agent_model_and_effort_routing(self):
        for name, expected in AGENTS.items():
            with self.subTest(agent=name):
                metadata = frontmatter(ROOT / ".claude/agents" / "{}.md".format(name))
                self.assertEqual((metadata["model"], metadata["effort"]), expected)
                disallowed = {
                    tool.strip()
                    for tool in metadata.get("disallowedTools", "").split(",")
                    if tool.strip()
                }
                self.assertTrue({"Agent", "NotebookEdit"}.issubset(disallowed))
                self.assertNotIn("skills", metadata)
        for read_only in ("explorer", "planner", "reviewer"):
            with self.subTest(read_only=read_only):
                disallowed = {
                    tool.strip()
                    for tool in frontmatter(
                        ROOT / ".claude/agents" / "{}.md".format(read_only)
                    )["disallowedTools"].split(",")
                }
                self.assertTrue({"Edit", "Write"}.issubset(disallowed))
        self.assertEqual(
            frontmatter(ROOT / ".claude/agents/explorer.md").get("omitClaudeMd"),
            "true",
        )

    def test_skills_have_clear_trigger_boundaries(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                metadata = frontmatter(ROOT / ".claude/skills" / name / "SKILL.md")
                description = metadata["description"]
                self.assertIn("Use", description)
                self.assertIn("do not", description)
        release = frontmatter(ROOT / ".claude/skills/release/SKILL.md")
        self.assertEqual(release["disable-model-invocation"], "true")

    def test_review_has_four_lenses_and_one_retry_owner(self):
        reviewer = (ROOT / ".claude/agents/reviewer.md").read_text()
        for lens in (
            "Spec correctness",
            "Security",
            "Correctness and maintainability",
            "Performance and operability",
        ):
            self.assertIn(lens, reviewer)
        review = (ROOT / ".claude/skills/review/SKILL.md").read_text()
        orchestrator = (ROOT / ".claude/skills/orchestrator/SKILL.md").read_text()
        self.assertIn("one read-only pass", review)
        self.assertIn("Only `/orchestrator`", review)
        self.assertIn("at most three total attempts", orchestrator)

    def test_three_safety_hooks_remain(self):
        settings = json.loads((ROOT / ".claude/settings.json").read_text())
        self.assertEqual(set(settings["hooks"]), {"PreToolUse"})
        commands = [
            handler["command"]
            for entry in settings["hooks"]["PreToolUse"]
            for handler in entry["hooks"]
        ]
        self.assertEqual(
            commands,
            [
                '"$CLAUDE_PROJECT_DIR"/.claude/hooks/block-destructive.sh',
                '"$CLAUDE_PROJECT_DIR"/.claude/hooks/protect-secrets.sh',
                '"$CLAUDE_PROJECT_DIR"/.claude/hooks/require-pr-explain.sh',
            ],
        )
        for path in (
            ".claude/hooks/announce-agent.sh",
            ".claude/hooks/enforce-loop.sh",
            ".claude/hooks/post-edit-lint.sh",
            ".claude/hooks/record-verdict.sh",
            "scripts/harness/run_phase.py",
        ):
            self.assertFalse((ROOT / path).exists())

    def test_active_instructions_do_not_reference_retired_runtime(self):
        active = [ROOT / ".claude/settings.json"]
        active.extend(ROOT.glob(".claude/agents/*.md"))
        active.extend(ROOT.glob(".claude/skills/*/SKILL.md"))
        source = "\n".join(path.read_text() for path in active)
        for retired in (
            "record-verdict",
            "enforce-loop",
            "loop-state",
            "HARNESS_RUN_PHASE",
            "run_phase.py",
        ):
            self.assertNotIn(retired, source)

    def test_user_docs_are_lean_and_match_the_active_contract(self):
        docs = [ROOT / "README.md", ROOT / "README.en.md", ROOT / "HARNESS.md"]
        source = "\n".join(path.read_text() for path in docs)
        for stale in (
            "fable",
            "forced TDD",
            "always call the tester",
            "leaves experimental agent-team settings untouched",
        ):
            self.assertNotIn(stale, source)
        for expected in ("Opus", "Sonnet", "네 관점", "3"):
            self.assertIn(expected, source)
        self.assertLessEqual(len((ROOT / "README.md").read_text().splitlines()), 100)
        self.assertLessEqual(len((ROOT / "HARNESS.md").read_text().splitlines()), 150)
        english_readme = (ROOT / "README.en.md").read_text()
        self.assertIn("New main sessions | Sonnet | high", english_readme)
        self.assertIn("experimental Agent Teams value", english_readme)

    def test_plugin_manifests_match_active_assets(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())

        for ident in (plugin["name"], marketplace["name"]):
            for reserved_word in ("claude", "anthropic", "anthropics"):
                self.assertNotIn(reserved_word, ident.lower().split("-"))

        entries = marketplace["plugins"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], plugin["name"])
        self.assertEqual(entries[0]["source"], "./")
        self.assertIn("version", plugin)
        self.assertNotIn("version", entries[0])

        expected_agents = sorted(
            "./.claude/agents/{}.md".format(name) for name in AGENTS
        )
        self.assertEqual(sorted(plugin["agents"]), expected_agents)
        for rel_agent in plugin["agents"]:
            self.assertTrue((ROOT / rel_agent).is_file())

        self.assertEqual(plugin["skills"], ["./.claude/skills"])
        discovered_skills = sorted(
            path.parent.name
            for path in (ROOT / ".claude/skills").glob("*/SKILL.md")
        )
        self.assertEqual(discovered_skills, sorted(SKILLS))

        registrations = [
            (event, entry["matcher"], handler["command"])
            for event, entries in plugin["hooks"].items()
            for entry in entries
            for handler in entry["hooks"]
        ]
        command = '"${{CLAUDE_PLUGIN_ROOT}}"/.claude/hooks/{}.sh'.format
        self.assertEqual(
            registrations,
            [
                ("PreToolUse", "Bash", command("block-destructive")),
                ("PreToolUse", "Edit|Write", command("protect-secrets")),
                ("PreToolUse", "Bash", command("require-pr-explain")),
                ("PostToolUse", "Bash", command("remind-pr-wait")),
                ("SessionStart", "resume", command("remind-pr-wait")),
            ],
        )
        for hook_name in (
            "block-destructive",
            "protect-secrets",
            "require-pr-explain",
            "remind-pr-wait",
        ):
            hook_file = ROOT / ".claude/hooks/{}.sh".format(hook_name)
            self.assertTrue(hook_file.is_file())
            self.assertTrue(os.access(str(hook_file), os.X_OK))


if __name__ == "__main__":
    unittest.main()
