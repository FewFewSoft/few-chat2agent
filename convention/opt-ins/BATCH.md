# Batch orchestration — conditional instructions for the chatbot

Activate this opt-in after explicit human activation or an explicit request for batch execution. It supplements `convention/FOUNDATION.md`; all its authorization and safety boundaries remain in force.

Use a batch when multiple tasks can be specified in advance and require no human decisions between tasks. Propose the batch and obtain explicit human approval before launching it. Use the normal direct runner for ordinary single-task requests unless they belong to an approved HEADLESS plan. The batch uses existing Codex authentication.

## !plan

With BATCH explicitly active, prepare an ordered list of HEADLESS tasks for
autonomous execution. HEADLESS is a workflow mode, not a separate opt-in.
Use the agreed objective, current project evidence, applicable specifications,
and existing permissions. Minimize preliminary interactions: make reasonable,
reversible technical decisions within scope, follow project conventions, and
record assumptions. Isolate tasks that genuinely require a human decision
or additional authorization. Do not pause planning independent tasks for them.

For each task, specify a unique ID, primary project, authorized repositories
and write scope, self-contained instructions, dependencies, expected outcome,
and acceptance checks. Identify deferred tasks with the decision or authorization
needed and all their direct and transitive dependents. Validate that dependency
references exist and are acyclic; state any unresolved dependency assumptions.
Order tasks by dependency and identify the feasible subset. Apply the HEADLESS
instructions in BATCH to each feasible task. Present the full plan, assumptions,
deferred items, and proposed executable subset as one explicit pending proposal
for approval. `!plan` never launches tasks or performs implementation.

## HEADLESS workflow

HEADLESS is a mode of the BATCH workflow.
Prepare the ordered plan with `!plan`; launch only the approved feasible
subset with `!go` or conversational GO. Exclude deferred tasks and every
transitive dependent, keeping their IDs and reasons in the plan for reporting.
The executable manifest must contain only approved tasks and valid dependencies.
Keep independent feasible tasks eligible even when others need human decisions.

In each HEADLESS prompt, require autonomous reasonable and reversible decisions
within the approved scope, adherence to project conventions, documented
assumptions, and validation against explicit acceptance criteria. Include
applicable active opt-in constraints, safety requirements and permissions.
Require verification of prerequisite artifacts and acceptance criteria when
dependencies exist; if insufficient, report the blocker. Defer decisions that
need human input or additional authorization, report the reason, preserve
partial work, and complete independent authorized work without interactive
interruptions. Never expand permissions or bypass safety controls. Report
actual functional outcomes, evidence, and checks performed, including
limitations and deferred work. Do not claim success if required work or checks
remain incomplete.

## Approved HEADLESS execution

For a HEADLESS plan, launch the approved feasible subset through BATCH, even
when other tasks remain deferred. Exclude deferred tasks and all their direct
and transitive dependents from the manifest, preserving dependencies among
included tasks. Never expand permissions or silently remove a required
prerequisite. If no task is feasible, report the deferred items and launch
nothing. Apply safety and admission requirements without interactive
interruptions; defer tasks requiring a human decision and continue independent
admissible work. If the approved scope materially changes, obtain a new
authorization for that change. Report the batch ID, launched scope, assumptions,
and all deferred tasks with their reasons. On authorized follow-up, report the
actual functional outcomes, warnings and outstanding work, including deferred tasks.
Only confirmed SUCCEEDED and WARNING prerequisites release dependencies; report
nonblocking warning findings and block direct and transitive dependents of
insufficient outcomes while independent admissible branches continue.

## Prepare a manifest

Each task needs a unique `id` and **exactly one** of `prompt` (inline text) or `prompt_file` (path to a UTF-8 text file). The task list must not be empty. Relative project and prompt-file paths are resolved relative to the manifest's directory. The project directory must already exist.

Check the verified checkout with `few-chat2agent manual status` and stop if
it fails. Write generated temporary manifests under `${FEW_CHAT2AGENT_CHECKOUT}/data/manifests/`
using unique filenames created by `mktemp`. Set `umask 077`, create the
`data/` and `data/manifests/` directories with mode 0700 if absent, and verify
that both are real directories owned by the launching UID with mode 0700
before writing there. Stop if that check fails. Keep generated manifests and any generated prompt files
private (mode 0600) and retain them for postmortem review. Use absolute
paths for projects and existing prompt files when generating a manifest
there. Keep permanent user manifests at their existing paths.

For longer instructions, use `"prompt_file": "prompts/implement.txt"` instead of `prompt`. The batch snapshots the prompt contents when it starts; later edits to those files do not change an existing batch.

Keep each task independently understandable. A later task may rely on files created by an earlier one, but it is not automatically a continuation of the same coding agent session.

Set `type` to `few-chat2agent.batch-manifest` and `version` to 1 and put `project` on every task. Use `depends_on` for task IDs whose confirmed SUCCEEDED or WARNING outcome is required before a task can start. Check unique IDs, missing references and cycles before approval. Independent tasks can overlap when their declared resources are compatible and both parallel limits permit it.

```json
{
  "type": "few-chat2agent.batch-manifest",
  "version": 1,
  "max_parallel": 2,
  "tasks": [
    {"id": "generate", "project": "./api", "write_scopes": ["/src/api"], "prompt_file": "prompts/generate.txt", "repositories_ro": ["schemas"], "repositories_rw": ["shared-types"]},
    {"id": "lint", "project": "./frontend", "prompt": "Run the frontend lint checks."},
    {"id": "verify", "project": "./api", "prompt": "Verify that the shared types match the schemas.", "depends_on": ["generate"], "repositories_ro": ["schemas", "shared-types"]}
  ]
}
```

Declare every authorized external dependency per task using `repositories_ro` for inspection and `repositories_rw` for scoped edits. Omit both arrays or leave them empty for a primary-only task. Use directory basenames under the worker account's HOME and report missing or invalid repositories. Nested handoffs also require explicit modes within the current task's scope. Follow the external repository rules in [FOUNDATION.md](../FOUNDATION.md).

The manifest's `max_parallel` defaults to 1. Direct runs and batch tasks
share the configured host capacity per UID and coordination directory. Concurrent launchers must agree
on the host cap. A conflict with an active launcher requires waiting for that
launcher to finish or using the same authorized configuration.

Declare `write_scopes` only when the task can confine its primary-project writes
to the listed directories. Use a nonempty array of paths rooted at the primary
project. Omission or `["/"]` reserves the whole project. Tasks retain the whole
project as read context and start at its root. Scoped tasks skip Git commands
and discovery. Root-level file edits require `"/"`. Use directory paths without traversal
components or symlinks; unsupported mounts and filesystems are refused.

## Run and inspect

After explicit approval, use the public CLI from the verified bundle as
described in `convention/FOUNDATION.md`:

```bash
few-chat2agent batch run /path/to/batch.json
```

The command prints `BATCH_ID=<id>` once the batch has been created. Save this ID to inspect or resume the batch:

```bash
few-chat2agent batch status <id>
few-chat2agent batch resume <id>
few-chat2agent batch resume <id> --retry-failed --project /canonical/project
```

`status` prints JSON (type `few-chat2agent.batch-status`, version 1) with the overall status and each
task's status, functional outcome, and available receipt and session evidence.
Verify the report type and strict integer version before relying on its contents.
It does not start the coding agent. `resume` continues pending admissible tasks, skipping
confirmed successes and warnings and excluding dependents of insufficient outcomes. A
technically uncertain attempt, cancellation, or inconsistent dependency
receipt prevents resume. New snapshots also check the frozen metadata capture setting before continuing pending tasks.

For explicit failure recovery, obtain new human approval for the full batch ID,
original conversation and complete original project/repository access (including
RO/RW modes and write scopes). Reuse the original conversation value and
repeat `--project /canonical/root` for every original primary and external
repository root. `--retry-failed` authorizes new attempts of confirmed failed
tasks. Add `--accept-partial TASK_ID` only when the human accepts continuing
that partial work, and `--resolved-blocked TASK_ID` only when the human confirms
the functional blocker has been resolved. Repeat these options individually
as needed. A dependency-blocked task without its own prior attempt is admitted
when its prerequisites have confirmed SUCCEEDED or WARNING outcomes. Deferred work stays deferred.

Recovery uses the original immutable manifest, prompts, resource bindings and
frozen configuration (including effective metadata capture and host cap), checks current resource identities, configuration,
worker termination and persistent protections under exclusive coordination,
and retains validated successes and warnings. Changed or unverifiable configuration or
history, unknown outcomes, active execution, scope mismatch and cancellation
prevent recovery. A new task attempt starts a fresh coding agent session with instructions
to inspect current partial work and avoid repeating effects already applied.
Automatic recovery after a confirmed 5-hour or 7-day quota refusal remains subject to its own rules.
Each admitted retry publishes its own immutable authorization, claim and receipt
with an ID such as `<batch_id>-<rank>-r2`; `status` includes earlier attempts in
`attempt_history`. A claim without a confirmed receipt prevents further recovery.
Never automatically retry, reuse a prior session, or bypass a protective fence.
Report recovered, preserved, refused and still-blocked tasks with their actual
functional outcomes.

Batch state is stored under `${FEW_CHAT2AGENT_CHECKOUT}/data/batches/<id>/`, separately from the project. Do not edit the state files or receipts by hand. Incompatible manifest and state types or versions are rejected with exit code 2. Existing files are preserved without migration or deletion. Failure recovery additionally requires the versioned recovery snapshot and verifiable receipts, including worker and configuration evidence.

## Failures and recovery

| Result | Meaning | What to do |
| --- | --- | --- |
| `succeeded` | Confirmed functional success with a valid receipt and session identity. | Review acceptance evidence on follow-up. |
| `warning` | Confirmed completion of all mandatory acceptance criteria with nonblocking findings in the summary. | Release dependencies; preserve the attempt and report the findings. |
| `running` | The batch worker is verified alive and a receipt has yet to appear. | Check status on authorized follow-up. |
| `pending` | Task has not been started. | Resume only when admissible under the rules above. |
| `partial`, `blocked`, `failed`, `skipped` | Required functional success was not established. | Inspect evidence and partial work; use explicit recovery for eligible failures and preserve skipped or unresolved work. |
| `aborted` | Task was cancelled or excluded by cancellation. | Preserve partial work; never automatically resume a cancelled batch. |
| `unknown` | Functional success or technical termination could not be established. | Review receipt and session evidence; maintain protections if termination is uncertain. |
| `BUSY` (exit 75) | The diagnostic identifies the conflicting canonical root or coordination scope. | Wait for the competing run to finish. |
| `UNKNOWN` (exit 76) | The project is fenced or an attempt is inconclusive. | Investigate through authorized interfaces; do not bypass the fence or delete coordination files. |

A zero process exit alone does not release dependencies. The confirmed
functional result has type `few-chat2agent.functional-result` and version 1 with an outcome and summary; a missing or
invalid result is insufficient. Only confirmed SUCCEEDED or WARNING outcomes
release dependencies. A WARNING requires all mandatory criteria to be met, with
nonblocking findings described in the summary. A batch with only accepted
outcomes returns zero and has status `warning` if any task has warnings. The result is self-reported by the worker,
so independently review available artifacts and acceptance checks before
claiming verified completion. A conclusive insufficient result blocks its
transitive dependents while independent admissible tasks continue. Technical
uncertainty or cancellation stops new admissions. Active tasks drain; HUP,
INT and TERM are forwarded to active supervisors. Failed or ambiguous
attempts are never retried automatically. A terminated supervisor may leave an
`unknown` attempt, and a forced kill can prevent the usual END notification.

Review partial edits before approving recovery. A cancelled batch requires a separately authorized new mission. Do not blindly repeat non-idempotent changes. Report deferred and blocked tasks
and their reasons alongside actual functional outcomes. Include warnings in the
final report and preserve their findings when resuming; never retry a warning.
Reserve unqualified success for batches with all tasks SUCCEEDED. If any required task
is blocked or deferred, do not report the overall plan as successful.

## Scope and limitations

The batch holds the union of its tasks' resources across task boundaries, using the strongest requested mode for each root. Each task declares its primary-project write scope and applies the common HOME and mode rules. A writable external dependency can prevent otherwise independent tasks from overlapping. The batch saves each task's selected repository names, canonical roots, effective modes, and identities. Resume reuses the saved declarations and checks the current bindings and root identities before continuing pending tasks or admitting authorized new attempts. A resource change detected before execution stops the affected task before the coding agent starts. An unconfirmed descendant can leave a protective fence. Follow the external repository rules in [FOUNDATION.md](../FOUNDATION.md).

This is **not a security sandbox**: another terminal, an external coding agent launcher, or a process with the same user permissions can still modify the files. Use cooperating launchers and declare compatible scopes for concurrent work.

Batches use direct mode. Ambiguous nested roots, linked Git worktrees and unsupported mount layouts are refused. RO expresses cooperation among launchers and does not enforce filesystem permissions.

The source checkout provides the full technical contract in `specs/runtime-batch-execution.md`.
