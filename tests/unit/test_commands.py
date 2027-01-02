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
    "todo",
    "go",
    "gogol",
    "abort",
    "cleanup",
}


def without_code_fences(document):
    return re.sub(r"(?ms)^[ \t]*```[^\n]*\n.*?^[ \t]*```[ \t]*$", "", document)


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
            ("convention/opt-ins/SELFCARE.md", "../FOUNDATION.md"),
            ("convention/opt-ins/TEST_DRIVEN_UI.md", "../FOUNDATION.md"),
            ("specs/workflow-commands.md", "../convention/FOUNDATION.md"),
        ):
            with self.subTest(path=path):
                self.assertIn(reference, (ROOT / path).read_text())
                self.assertEqual(
                    ((ROOT / path).parent / reference).resolve(), FOUNDATION
                )
        self.assertEqual(
            {p.name for p in (ROOT / "convention/opt-ins").glob("*.md")},
            {
                "USER_PROFILE.md",
                "BATCH.md",
                "HTML_MOCKUP.md",
                "INLINE_NOTIFICATIONS.md",
                "PLAYGROUND.md",
                "OFFLINE_ASSISTANCE.md",
                "SELFCARE.md",
                "SPEC_FIRST.md",
                "SUBAGENTS.md",
                "TEST_DRIVEN_UI.md",
            },
        )

    def test_foundation_lists_each_native_command_and_keeps_combined_example(self):
        foundation = FOUNDATION.read_text()
        self.assertEqual(
            set(re.findall(r"^## !(\w+)", foundation, re.MULTILINE)), COMMANDS
        )
        self.assertEqual(
            set(re.findall(r"^\| `!(\w+)", foundation, re.MULTILINE)), COMMANDS
        )
        self.assertIn("`!status full !commit !todo`", foundation)

    def test_convention_commands_have_a_common_section(self):
        for path in (FOUNDATION, *(ROOT / "convention/opt-ins").glob("*.md")):
            with self.subTest(path=path):
                document = without_code_fences(path.read_text())
                self.assertIn("## Purpose", document)
                commands = re.findall(r"^## !", document, re.MULTILINE)
                if commands:
                    self.assertEqual(document.count("\n# Commands\n"), 1)
                    before, after = document.split("\n# Commands\n", 1)
                    self.assertNotRegex(before, r"(?m)^## !")
                    self.assertEqual(
                        len(re.findall(r"^## !", after, re.MULTILINE)), len(commands)
                    )
                else:
                    self.assertNotIn("\n# Commands\n", document)

    def test_git_inspection_and_delegation_are_distinct(self):
        rules = " ".join(FOUNDATION.read_text().split())
        for rule in (
            "The chatbot may inspect Git read-only",
            "regardless of `workflow.git`",
            "When false, explicitly prohibit Git in each handoff",
            "Stricter session and project restrictions prevail",
            "Scoped tasks skip Git operations and discovery",
        ):
            self.assertIn(rule, rules)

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
            FOUNDATION.read_text().split("## !commit\n", 1)[1].split("## !todo", 1)[0]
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
            FOUNDATION.read_text().split("## !commit\n", 1)[1].split("## !todo", 1)[0]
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
            foundation.split("## !lint\n\n", 1)[1].split("## !test", 1)[0].split()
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
            FOUNDATION.read_text()
            .split("## !lint\n\n", 1)[1]
            .split("## !test", 1)[0]
            .split()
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

    def test_status_and_test_modes_follow_current_command_names(self):
        foundation = FOUNDATION.read_text()
        self.assertIn("## !status [short|full]", foundation)
        self.assertIn("## !todo", foundation)
        section = " ".join(
            foundation.split("## !test\n", 1)[1].split("## !abort", 1)[0].split()
        )
        for rule in (
            "with `!test auto` or `!test manual`",
            "Auto is the default",
            "choose relevant tests within the task's scope",
            "A bare `!test` authorizes one immediate execution",
            "In manual mode, include an explicit instruction",
            "Do not execute tests.",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, section)

    def test_opt_in_catalog_and_progressive_disclosure(self):
        foundation = FOUNDATION.read_text()
        catalog = foundation.split("| Opt-in | Path | Purpose |", 1)[1].split(
            "## Rules and authorization", 1
        )[0]
        rows = re.findall(
            r"^\| `([A-Z_]+)` \| `([^`]+)` \| ([^|]+) \|$",
            catalog,
            re.MULTILINE,
        )
        expected = {
            (p.stem, f"opt-ins/{p.name}")
            for p in (FOUNDATION.parent / "opt-ins").glob("*.md")
        }
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({(name, path) for name, path, _ in rows}, expected)
        for _, _, purpose in rows:
            self.assertNotIn("!", purpose)
        for rule in (
            "progressive disclosure",
            "only names, paths and purposes",
            "without reading them or assuming their detailed behavior",
            "contextual commands and arguments belong to the owning opt-ins",
            "load only opt-ins explicitly selected by the human in the same request",
            "Opt-in | Purpose | Enabled",
            "with or without a preselection",
            "actual activation status",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, foundation)

    def test_batch_plan_and_approval_contract(self):
        foundation = FOUNDATION.read_text()
        batch = BATCH.read_text()
        plan = batch.split("## !plan\n", 1)[1].split("# Reference", 1)[0]
        procedure = batch.split("# Procedure\n", 1)[1].split("# Commands", 1)[0]
        self.assertIn("naming a contextual command by itself does not", foundation)
        self.assertNotIn("!plan", foundation)
        self.assertNotIn("!go unattended", foundation)
        self.assertIn("With BATCH explicitly active", plan)
        self.assertIn("never launches tasks", plan)
        for rule in (
            "Do not turn ordinary lot boundaries into decision points",
            "one pending proposal",
            "At the end of each plan, offer both choices",
            "`!go` (advance to the next relevant human decision point)",
            "`!go unattended`",
            "maximum feasible subset",
            "direct and transitive dependents",
            "approval consumption rules",
            "never becomes a session default",
            "grants no additional permissions",
            "If no task is feasible",
            "Never expand permissions",
            "fresh approval after the human resolves it",
            "Do not poll automatically",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, procedure)

    def test_gogo_is_a_strict_batch_alias_with_discovery_tip(self):
        foundation = FOUNDATION.read_text()
        batch = BATCH.read_text()
        alias = batch.split("## !gogo\n", 1)[1].split("# Reference", 1)[0]
        self.assertNotRegex(foundation, r"`!gogo(?:`|\s)")
        self.assertIn("Strict alias of `!go unattended`", alias)
        self.assertIn("only while BATCH is active", alias)
        self.assertIn("Omit the discovery tip", alias)
        self.assertIn("Did you know? You can also use !gogo.", batch)
        self.assertIn("Do not display the tip for `!gogo` or automatic approval", batch)

    def test_gogol_is_standing_approval_without_permission_expansion(self):
        foundation = FOUNDATION.read_text()
        rules = foundation.split("## !gogol\n", 1)[1].split("\n## ", 1)[0]
        for rule in (
            "Off is the default",
            "conversation context only",
            "standing conversational GO",
            "including revised proposals",
            "do not require another human GO or a separate scope confirmation",
            "requested work and effective permissions",
            "Preserve all launch gates",
            "Keep separate authorizations",
            "Read-only commands remain read-only",
            "already consumed proposal",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, rules)
        batch = BATCH.read_text()
        self.assertIn("use the unattended choice for that plan", batch)
        self.assertIn("An explicit `!plan` remains read-only in either mode", batch)

    def test_mockup_opt_in_is_referenced_and_requires_validation(self):
        prompt = FOUNDATION
        reference = "opt-ins/HTML_MOCKUP.md"
        self.assertIn(reference, prompt.read_text())
        mockup = (prompt.parent / reference).read_text()
        self.assertIn("There is no\nalias", mockup)
        self.assertIn("explicit validation of the mockup", mockup)
        self.assertEqual(
            re.findall(r"^## !(\w+)", without_code_fences(mockup), re.MULTILINE),
            ["mockup"],
        )
        self.assertNotIn("!mockup", prompt.read_text())
        self.assertIn("validated reference unchanged", mockup)
        self.assertIn("Do not change", mockup)
        self.assertNotIn("## !syncback", mockup)
        self.assertIn("final human visual validation", mockup)
        self.assertIn(
            "Treat incompatibilities requiring human decisions as decision points",
            mockup,
        )
        self.assertIn("Follow the approved execution mode when BATCH is active", mockup)
        self.assertIn("Preserve both validation gates", mockup)

    def test_test_driven_ui_contract(self):
        reference = "opt-ins/TEST_DRIVEN_UI.md"
        self.assertIn(
            f"| `TEST_DRIVEN_UI` | `{reference}` | "
            "Protect UI decisions through test-first implementation. |",
            FOUNDATION.read_text(),
        )
        opt_in = (FOUNDATION.parent / reference).read_text()
        rules = " ".join(opt_in.split())
        for rule in (
            "explicitly requests TEST_DRIVEN_UI by name",
            "The chatbot writes or updates the contract tests directly",
            "before the corresponding UI implementation",
            "Do not delegate initial contract test authoring",
            "before launching dependent tasks",
            "Do not invent invariants",
            "read-only for the coding agent and any subagents",
            "explicit human approval before modifying protected tests",
            "Do not weaken or remove contract assertions",
            "verify that the protected tests remain unchanged",
            "alternative validation",
            "Respect `!test manual`",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, rules)
        self.assertNotRegex(opt_in, r"(?m)^## !")

    def test_user_profile_opt_in_requires_explicit_activation_and_edits(self):
        prompt = FOUNDATION.read_text()
        reference = "opt-ins/USER_PROFILE.md"
        self.assertIn(reference, prompt)
        self.assertIn("Read after explicit activation by name", prompt)
        skill = (ROOT / "convention" / reference).read_text()
        self.assertIn("explicitly requests", skill)
        self.assertIn("collaboration and development preferences", skill)
        self.assertIn("grants no permissions", skill)
        self.assertIn("On activation, confirm the worker and read", skill)
        self.assertIn("If absent, offer to create it together", skill)
        self.assertIn("Never create files automatically", skill)
        self.assertIn("Obtain explicit approval before creating or changing", skill)
        self.assertIn("Obtain separate approval for project instruction changes", skill)

    def test_user_profile_authorizes_declared_implicit_opt_ins(self):
        foundation = " ".join(FOUNDATION.read_text().split())
        profile = (ROOT / "convention/opt-ins/USER_PROFILE.md").read_text()
        profile = " ".join(profile.split())
        for rule in (
            "authorizes implicit loading and activation",
            "Native profile defaults count as explicit human activation by name",
            "no additional confirmation is required",
            "USER_PROFILE itself always requires explicit human activation by name",
            "explicit session deactivation takes precedence over profile defaults",
            "Do not activate newly declared profile defaults",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, foundation)
        for rule in (
            "`Default opt-ins` list as standing explicit requests",
            "canonical FOUNDATION catalog",
            "load `Always` definitions on USER_PROFILE activation",
            "Load `On demand` definitions only when the human invokes",
            "Native commands and project rules take precedence",
            "Do not interpret unrelated profile references as opt-in declarations",
            "currently active definitions only",
            "Implicit activation grants no additional permissions "
            "or execution approval",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, profile)

    def test_user_profile_has_one_fixed_entry_point(self):
        skill = (ROOT / "convention/opt-ins/USER_PROFILE.md").read_text()
        spec = (ROOT / "specs/workflow-commands.md").read_text()
        section = spec.split("## User profile\n", 1)[1].split("\n## ", 1)[0]
        for document in (skill, section):
            self.assertEqual(
                set(re.findall(r"~/user-profile/[^`\s]+", document)),
                {"~/user-profile/PROFILE.md"},
            )
            self.assertIn("An empty profile is valid", document)
            self.assertNotIn("templates/", document)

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

    def test_implementation_names_stay_in_glossary(self):
        before, rest = FOUNDATION.read_text().split("## Terminology", 1)
        glossary, after = rest.split("## Session lifecycle", 1)
        names = ("ChatGPT", "Remote Desktop Commander", "Codex CLI", "Linux")
        for name in names:
            self.assertIn(name, glossary)
        documents = [before + after]
        documents.extend(
            path.read_text() for path in (FOUNDATION.parent / "opt-ins").glob("*.md")
        )
        for document in documents:
            self.assertNotRegex(
                document, r"(?i)\b(chatgpt|desktop commander|codex|linux)\b"
            )

    def test_selfcare_requires_activated_mode_and_approved_scope(self):
        foundation = " ".join(FOUNDATION.read_text().split())
        reference = "opt-ins/SELFCARE.md"
        self.assertIn(reference, foundation)
        self.assertIn("explicitly activated SELFCARE opt-in", foundation)
        self.assertIn("if inactive, suggest SELFCARE and wait", foundation)
        for rule in (
            "Immediately before any chatbot-initiated coding-agent launch or resume",
            "`data/SELFCARE`",
            "python3 -I -B convention/opt-ins/selfcare.py status",
            "WARNING (0): report the anomaly and proceed without additional confirmation",
            "BLOCKED (1): only a confirmed current-boot marker",
            "a marker from a previous boot is inactive",
            "Authorized direct maintenance under SELFCARE is exempt",
            "read-only operations and cancellation remain available",
            "not a runtime admission lock",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, foundation)
        opt_in = " ".join((FOUNDATION.parent / reference).read_text().split())
        for rule in (
            "explicitly requests SELFCARE by name",
            "inactive by default",
            "not authorization to edit",
            "normal GO or `!go`",
            "Do not require a second confirmation",
            "Do not launch a coding agent against the active checkout",
            "expected benefit",
            "Delegated work is allowed only on a separate development copy",
            "`convention/`, `AGENTS.md` and `README.md` are read-only",
            "Record a baseline of the protected paths",
            "reject the delegated result for integration",
            "Direct chatbot maintenance may change these paths when explicitly approved",
            "separate explicitly approved direct maintenance operation",
            "checking quiescence",
            "convention/opt-ins/selfcare.py begin",
            "Run `check` before edits",
            "`fail --no-edits`",
            "marker from a previous boot is stale",
            "not a kernel lock or proof of quiescence",
            "Convention maintenance",
            "`# Commands` section",
            "one `## !command` heading",
            "Preserve approved behavior, protections",
            "Resolve genuine policy conflicts with the human",
            "exactly one worker-terminal broadcast",
            "without separate explicit authorization",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, opt_in)
        agents = (ROOT / "AGENTS.md").read_text()
        self.assertIn("convention/opt-ins/SELFCARE.md", agents)
        self.assertIn("not an admissible", " ".join(agents.split()))
        self.assertIn(
            "`convention/`, `AGENTS.md` and `README.md` are read-only",
            " ".join(agents.split()),
        )
        self.assertNotIn("MAINTENANCE IN PROGRESS", agents)
        self.assertTrue((ROOT / "convention/opt-ins/selfcare.py").is_file())
        self.assertEqual(
            re.findall(
                r"(?m)^## (!.+)$",
                without_code_fences((FOUNDATION.parent / reference).read_text()),
            ),
            ["!copy open", "!copy close", "!selfupgrade [COPY]"],
        )
        for rule in (
            "The command prepares the plan; normal GO authorizes its exact scope.",
            "The command does not itself authorize deployment",
            "Do not delegate the upgrade.",
            "independently restorable backup directory",
            "Do not copy a running SQLite database as a raw file",
            "separate rollback script or exact restoration commands",
            "Restore the previous version and its compatible data together",
            "Restore or retain the user's original configuration",
            "The human launches it from an independent terminal",
            "Never start an upgrade through a connection that its own steps will cut.",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, opt_in)

    def test_selfcare_copy_lifecycle_preserves_human_ownership(self):
        opt_in = (FOUNDATION.parent / "opt-ins/SELFCARE.md").read_text()
        commands = without_code_fences(opt_in).split("# Commands\n", 1)[1]
        self.assertIn("## !copy open\n", commands)
        self.assertIn("## !copy close\n", commands)
        opening = commands.split("## !copy open\n", 1)[1]
        opening, closing = opening.split("## !copy close\n", 1)
        closing = closing.split("## !selfupgrade", 1)[0]
        for rule in (
            "reference branch",
            "worktree",
            "declared synchronization tool",
            "human executes",
            "verify copy isolation",
        ):
            with self.subTest(opening=rule):
                self.assertIn(rule, " ".join(opening.split()))
        for rule in (
            "uncommitted changes",
            "target branch",
            "verify integration",
            "git branch -d",
            "abandon without merge",
            "optional final synchronization",
            "explicitly warn the human",
            "verified quiescence",
            "not a new runtime lock",
            "explicit approval",
            "!cleanup",
            "does not deploy",
        ):
            with self.subTest(closing=rule):
                self.assertIn(rule, " ".join(closing.split()))

    def test_selfcare_documents_concise_opt_in_template(self):
        opt_in = (FOUNDATION.parent / "opt-ins/SELFCARE.md").read_text()
        template = opt_in.split("```markdown\n", 1)[1].split("\n```", 1)[0]
        self.assertEqual(
            [line for line in template.splitlines() if line.startswith("#")],
            [
                "# <Opt-in name>",
                "## Purpose (1)",
                "## Activation (1)",
                "## <Topic> (0..n)",
                "# Procedure (0..1)",
                "## Step <n> — <Action> (1..n)",
                "# Commands (0..1)",
                "## !<command> (1..n)",
                "# Reference (0..1)",
                "## <Topic> (1..n)",
            ],
        )
        self.assertIn(
            "Do not include cardinalities or placeholders in actual conventions",
            " ".join(opt_in.split()),
        )
        self.assertNotRegex(without_code_fences(opt_in), r"(?m)^#+ .+ \(0\.\.[1n]\)$")

    def test_selfcare_has_ordered_global_maintenance_procedure(self):
        opt_in = (FOUNDATION.parent / "opt-ins/SELFCARE.md").read_text()
        procedure = opt_in.split("# Procedure\n", 1)[1].split("# Commands\n", 1)[0]
        self.assertEqual(
            re.findall(
                r"^### (.+)$",
                procedure.split("## Repository copy maintenance", 1)[0],
                re.MULTILINE,
            ),
            [
                "Step 1 — Plan and approve",
                "Step 2 — Verify quiescence",
                "Step 3 — Acquire the maintenance marker",
                "Step 4 — Broadcast maintenance start",
                "Step 5 — Perform maintenance",
                "Step 6 — Validate changes",
                "Step 7 — Release the maintenance marker",
                "Step 8 — Broadcast maintenance completion",
                "Failure and recovery",
            ],
        )
        self.assertEqual(
            re.findall(r"^## (.+)$", procedure, re.MULTILINE),
            [
                "Inline maintenance",
                "Repository copy maintenance",
                "Upgrade from a repository copy",
            ],
        )
        copy_procedure, upgrade_procedure = procedure.split(
            "## Repository copy maintenance", 1
        )[1].split("## Upgrade from a repository copy", 1)
        self.assertEqual(
            re.findall(r"^### (.+)$", copy_procedure, re.MULTILINE),
            [
                "Step 1 — Plan and approve",
                "Step 2 — Verify copy isolation",
                "Step 3 — Prepare the development environment",
                "Step 4 — Perform maintenance",
                "Step 5 — Validate changes",
                "Step 6 — Report results",
            ],
        )
        self.assertEqual(
            re.findall(r"^### (.+)$", upgrade_procedure, re.MULTILINE),
            [
                "Step 1 — Plan and approve",
                "Step 2 — Quiesce and back up",
                "Step 3 — Deploy the reviewed version",
                "Step 4 — Recover user configuration and activate",
                "Step 5 — Validate and close",
                "Human-executed upgrade",
            ],
        )
        self.assertIn("### Step <n> — <Action> (1..n)", opt_in)
        rules = " ".join(procedure.split())
        for rule in (
            "rechecks quiescence",
            "must return after the start broadcast and before any maintenance edits",
            "Keep the marker in place across calls",
            "Do not repeat the opening broadcast",
            "In a separate closing tool call",
            "After verified marker release",
            "not a notification for individual actions",
            "send one red concluding broadcast instead of the green one",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, rules)

    def test_offline_assistance_contract(self):
        opt_in = (FOUNDATION.parent / "opt-ins/OFFLINE_ASSISTANCE.md").read_text()
        rules = " ".join(opt_in.split())
        for rule in (
            "explicitly requests OFFLINE_ASSISTANCE by name",
            "inactive by default",
            "Activation grants no permissions",
            "one directly pasteable block",
            "one paste in and one paste out",
            "Clear the terminal display at the start",
            "Include exits for interactive sessions",
            "one elevation per host and sequence",
            "Downloads directory",
            "file explorer with the result selected",
            "exportable Markdown checkpoint",
            "designate a project and location on the worker",
            "explicit approval before creating or updating files",
            "Distinguish proposed, executed and validated operations",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, rules)
        self.assertIn("../FOUNDATION.md", opt_in)
        self.assertNotRegex(opt_in, r"(?m)^## !")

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
