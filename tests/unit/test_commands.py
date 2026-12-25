import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOUNDATION = ROOT / "convention/FOUNDATION.md"
BATCH = ROOT / "convention/opt-ins/BATCH.md"
COMMANDS = {
    "help",
    "status",
    "commit",
    "lint",
    "test",
    "remaining",
    "go",
    "abort",
    "cleanup",
}


class CommandsDocumentationTests(unittest.TestCase):
    def test_only_canonical_convention_is_referenced(self):
        old_name = "_".join(("PROMPT", "SHORTCUTS"))
        self.assertTrue(FOUNDATION.is_file())
        self.assertFalse((ROOT / "chatbot").exists())

        roots = ("convention", "docs", "specs", "tests", "maintenance", ".github")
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
            ("AGENTS.md", "convention/FOUNDATION.md"),
            ("convention/opt-ins/BATCH.md", "../FOUNDATION.md"),
            ("specs/workflow-commands.md", "../convention/FOUNDATION.md"),
        ):
            with self.subTest(path=path):
                self.assertIn(reference, (ROOT / path).read_text())
                self.assertEqual(((ROOT / path).parent / reference).resolve(), FOUNDATION)
        self.assertEqual(
            {p.name for p in (ROOT / "convention/opt-ins").glob("*.md")},
            {
                "AGENTS_TEMPLATE.md",
                "BATCH.md",
                "HTML_MOCKUP.md",
                "INLINE_NOTIFICATIONS.md",
                "PLAYGROUND.md",
                "SPEC_FIRST.md",
                "SUBAGENTS.md",
            },
        )

    def test_foundation_lists_each_native_command_and_keeps_combined_example(self):
        foundation = FOUNDATION.read_text()
        self.assertEqual(set(re.findall(r"^## !(\w+)", foundation, re.MULTILINE)), COMMANDS)
        self.assertEqual(set(re.findall(r"^\| `!(\w+)", foundation, re.MULTILINE)), COMMANDS)
        self.assertIn("`!status complete !commit !remaining`", foundation)

    def test_cleanup_requires_explicit_deletion_approval(self):
        foundation = FOUNDATION.read_text()
        section = foundation.split("## !cleanup\n", 1)[1].split("## !lint", 1)[0]
        for rule in (
            "read-only",
            "exact paths",
            "explicit",
            "No deletion is authorized",
            "quiescence",
            "Delete only approved candidates",
            "verify their removal",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, section)

    def test_commit_uses_conversational_checkpoint(self):
        section = (
            FOUNDATION.read_text().split("## !commit\n", 1)[1].split("## !remaining", 1)[0]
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
            FOUNDATION.read_text().split("## !commit\n", 1)[1].split("## !remaining", 1)[0]
        )
        self.assertIn("refresh the status of known", section)
        self.assertIn("Retain unresolved executions across checkpoints", section)
        self.assertIn("successful exit status alone is not proof of changes", section)
        self.assertLess(
            section.index("refresh the status"),
            section.index("return the previous subject"),
        )

    def test_lint_modes_and_conversational_policy(self):
        foundation = FOUNDATION.read_text()
        activation = " ".join(foundation.split("## !help", 1)[0].split())
        section = " ".join(
            foundation.split("## !lint\n", 1)[1].split("## !go", 1)[0].split()
        )
        for rule in (
            "first authorized access to a project",
            "by canonical project in the conversation only",
            "no disk persistence or permanent memory",
            "newly known authorized projects",
            "instructions or configuration change",
            "do not invent or install tools or run checks during discovery",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, activation)
        for command in ("!lint", "!lint auto", "!lint manual"):
            self.assertIn(f"| `{command}` |", foundation)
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
            FOUNDATION.read_text().split("## !lint\n", 1)[1].split("## !go", 1)[0].split()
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
        foundation = FOUNDATION.read_text()
        batch = BATCH.read_text()
        plan = batch.split("## !plan\n", 1)[1].split("## HEADLESS workflow", 1)[0]
        approval = batch.split("## Approved HEADLESS execution", 1)[1].split(
            "## Prepare a manifest", 1
        )[0]
        self.assertIn("naming !plan by itself does not", foundation)
        self.assertNotIn("## !plan", foundation)
        self.assertIn("With BATCH explicitly active", plan)
        self.assertIn("never launches tasks", plan)
        self.assertIn("direct and transitive dependents", " ".join(approval.split()))
        self.assertIn("If no task is feasible", approval)
        self.assertIn("Never expand permissions", approval)

    def test_mockup_opt_in_is_referenced_and_requires_validation(self):
        prompt = FOUNDATION
        reference = "opt-ins/HTML_MOCKUP.md"
        self.assertIn(reference, prompt.read_text())
        mockup = (prompt.parent / reference).read_text()
        self.assertIn("There is no\nalias", mockup)
        self.assertIn("explicit validation of the mockup", mockup)
        self.assertIn("## !prototype", mockup)
        self.assertIn("validated reference unchanged", mockup)
        self.assertIn("Do not change", mockup)
        self.assertNotIn("## !syncback", mockup)
        self.assertIn("final human visual validation", mockup)
        self.assertIn("In HEADLESS mode, defer incompatibilities", mockup)

    def test_agents_template_opt_in_requires_explicit_activation_and_edits(self):
        prompt = FOUNDATION.read_text()
        reference = "opt-ins/AGENTS_TEMPLATE.md"
        self.assertIn(reference, prompt)
        self.assertIn(
            "AGENTS_TEMPLATE and SPEC_FIRST require explicit activation by name", prompt
        )
        skill = (ROOT / "convention" / reference).read_text()
        self.assertIn("explicitly requests", skill)
        self.assertIn("~/templates/", skill)
        self.assertIn(
            "neither supplies nor initializes this library", " ".join(skill.split())
        )
        self.assertIn("approval of implementation", skill)
        self.assertIn("explicit authorization for the specific library write", skill)
        self.assertIn("Continue independently", skill)

    def test_inline_notifications_are_opt_in(self):
        foundation = FOUNDATION.read_text()
        reference = "opt-ins/INLINE_NOTIFICATIONS.md"
        self.assertIn(reference, foundation)
        self.assertIn(
            "Never invoke manual notification commands unless INLINE_NOTIFICATIONS is active.",
            foundation,
        )
        self.assertNotIn("few-chat2agent manual start", foundation)
        self.assertIn("Coding-agent notifications remain unchanged.", foundation)
        opt_in = (FOUNDATION.parent / reference).read_text()
        for rule in (
            "explicitly requests INLINE_NOTIFICATIONS by name",
            "inactive by default",
            "few-chat2agent manual start PROJECT LABEL",
            "few-chat2agent manual end TOKEN EXIT_CODE",
            "actual task exit status",
            "never changes automatic coding-agent task notifications",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, " ".join(opt_in.split()))

    def test_subagents_opt_in_preserves_parent_scope(self):
        reference = "opt-ins/SUBAGENTS.md"
        self.assertIn(reference, FOUNDATION.read_text())
        opt_in = (FOUNDATION.parent / reference).read_text()
        for rule in (
            "explicitly requests SUBAGENTS by name",
            "non-overlapping",
            "primary coding agent remains responsible",
            "parent task's authorized projects",
            "must not circumvent batch DAG dependencies",
            "human validation gates",
        ):
            self.assertIn(rule, " ".join(opt_in.split()))
        self.assertNotRegex(opt_in, r"(?m)^## !")
