import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "chatbot/skills/COMMANDS.md"
COMMANDS = {"help", "status", "commit", "lint", "remaining", "plan", "go", "abort"}


class CommandsDocumentationTests(unittest.TestCase):
    def test_only_canonical_commands_skill_is_referenced(self):
        old_name = "_".join(("PROMPT", "SHORTCUTS"))
        self.assertTrue(SKILL.is_file())

        roots = ("chatbot", "docs", "specs", "tests", "maintenance", ".github")
        files = [ROOT / "AGENTS.md", ROOT / "README.md"]
        for directory in roots:
            files.extend(
                path
                for path in (ROOT / directory).rglob("*")
                if path.is_file()
                and path.suffix in {".md", ".py", ".sh", ".yml", ".yaml"}
            )
        for path in files:
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertNotEqual(path.stem.casefold(), old_name.casefold())
                self.assertNotIn(old_name.casefold(), path.read_text().casefold())

        for path, reference in (
            ("AGENTS.md", "chatbot/skills/COMMANDS.md"),
            ("chatbot/SYSTEM_PROMPT.md", "skills/COMMANDS.md"),
            ("chatbot/skills/BATCH.md", "COMMANDS.md"),
            ("specs/workflow-commands.md", "../chatbot/skills/COMMANDS.md"),
        ):
            with self.subTest(path=path):
                self.assertIn(reference, (ROOT / path).read_text())
                self.assertEqual(((ROOT / path).parent / reference).resolve(), SKILL)

    def test_skill_lists_each_command_and_keeps_combined_example(self):
        skill = SKILL.read_text()
        self.assertEqual(set(re.findall(r"^## !(\w+)", skill, re.MULTILINE)), COMMANDS)
        self.assertEqual(set(re.findall(r"^\| `!(\w+)", skill, re.MULTILINE)), COMMANDS)
        self.assertIn("`!status complete !commit !remaining`", skill)

    def test_commit_uses_conversational_checkpoint(self):
        section = (
            SKILL.read_text().split("## !commit\n", 1)[1].split("## !remaining", 1)[0]
        )
        for rule in (
            "current conversation and project",
            "conversational checkpoint",
            "must not define the scope",
            "other conversations or concurrent agents",
            "without advancing the checkpoint",
            "stages, commits, or pushes",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, section)

    def test_commit_refreshes_unaccounted_delegated_executions(self):
        section = (
            SKILL.read_text().split("## !commit\n", 1)[1].split("## !remaining", 1)[0]
        )
        self.assertIn("refresh the status of known", section)
        self.assertIn("Retain unresolved executions across checkpoints", section)
        self.assertIn("successful exit status alone is not proof of changes", section)
        self.assertLess(
            section.index("refresh the status"),
            section.index("return the previous subject"),
        )

    def test_lint_modes_and_conversational_policy(self):
        skill = SKILL.read_text()
        activation = " ".join(skill.split("## !help", 1)[0].split())
        section = " ".join(
            skill.split("## !lint\n", 1)[1].split("## !plan", 1)[0].split()
        )
        for rule in (
            "each known authorized project",
            "by canonical project in the conversation only",
            "no disk persistence or permanent memory",
            "newly known authorized projects",
            "when their instructions or configuration change",
            "do not invent or install tools or run checks on loading",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, activation)
        for command in ("!lint", "!lint auto", "!lint manual"):
            self.assertIn(f"| `{command}` |", skill)
        for rule in (
            "Manual is the default. Neither selection runs checks.",
            "without changing the mode",
            "one closing pass per modified project",
            "after the final batch lot",
            "Confirm completion and quiescence first",
            "without additional GO",
            "report the pending pass",
            "follow-up that authorizes actions",
            "Keep those commands read-only",
            "Voluntary cancellation suppresses the closing pass",
            "Do not poll, persist state, or trigger lint in the orchestrator runner",
            "Never automatically repeat a pass",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, section)

    def test_lint_checks_precede_single_safe_correction(self):
        section = " ".join(
            SKILL.read_text().split("## !lint\n", 1)[1].split("## !plan", 1)[0].split()
        )
        for rule in (
            "no concurrent task",
            "Revalidate its AGENTS.md and existing tool configuration",
            "prepared project environment",
            "run the declared checks directly",
            "without launching a coding agent",
            "single focused coding agent task",
            "only safe mechanical fixes and formatting",
            "then rerun the declared checks",
            "No functional changes",
            "CI changes, or Git operations are authorized",
            "Do not retry automatically",
            "A commit suggestion following lint requires the completed lint result",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule.lower(), section.lower())
        self.assertLess(
            section.index("Run the declared checks directly"),
            section.index("single focused coding agent task"),
        )

    def test_headless_plan_and_approval_contract(self):
        skill = SKILL.read_text()
        plan = skill.split("## !plan\n", 1)[1].split("## !go", 1)[0]
        approval = skill.split("## !go\n", 1)[1].split("## !abort", 1)[0]
        self.assertIn("activation is never\nimplicit", skill)
        self.assertIn("With BATCH explicitly active", plan)
        self.assertIn("never launches tasks", plan)
        self.assertIn("direct and transitive dependents", " ".join(approval.split()))
        self.assertIn("If no task is feasible", approval)
        self.assertIn("Never expand permissions", approval)

    def test_mockup_skill_is_referenced_and_requires_validation(self):
        prompt = ROOT / "chatbot/SYSTEM_PROMPT.md"
        reference = "skills/HTML_MOCKUP_HIFI.md"
        self.assertIn(reference, prompt.read_text())
        mockup = (prompt.parent / reference).read_text()
        self.assertIn("There is no\nalias", mockup)
        self.assertIn("explicit validation of the mockup", mockup)
        self.assertIn("final human visual validation", mockup)
        self.assertIn("In HEADLESS mode, defer incompatibilities", mockup)

    def test_agents_template_skill_requires_explicit_activation_and_edits(self):
        prompt = (ROOT / "chatbot/SYSTEM_PROMPT.md").read_text()
        reference = "skills/AGENTS_TEMPLATE.md"
        self.assertIn(reference, prompt)
        self.assertIn(
            "AGENTS_TEMPLATE, which require explicit activation by name", prompt
        )
        skill = (ROOT / "chatbot" / reference).read_text()
        self.assertIn("explicitly requests", skill)
        self.assertIn("~/templates/", skill)
        self.assertIn(
            "neither supplies nor initializes this library", " ".join(skill.split())
        )
        self.assertIn("approval of implementation", skill)
        self.assertIn("explicit authorization for the specific library write", skill)
        self.assertIn("Continue independently", skill)
