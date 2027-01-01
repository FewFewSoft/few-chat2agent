# Batch orchestration

## Purpose

Use a batch when multiple tasks can be specified in advance. Partition work at
relevant human decision points. Use the normal direct runner for ordinary
single-task requests unless they belong to an approved batch plan.

## Activation

Activate BATCH explicitly or through an explicit request for batch execution.
Follow [FOUNDATION.md](../FOUNDATION.md) for all shared authorization and safety
rules. The batch uses the coding agent’s existing authentication.

# Procedure

## Step 1 — Plan and identify decisions

- Prepare an ordered plan with [!plan](#plan). Include permissions, active opt-ins, safety requirements and acceptance checks in each prompt.
- Make reasonable, reversible technical decisions within scope, follow project conventions and document assumptions. Verify prerequisite artifacts and criteria before dependent work.
- Identify relevant human decision points, including required validation or additional permission. Do not turn ordinary lot boundaries into decision points. Mark deferred tasks and all direct and transitive dependents.
- Present the complete plan, decision points, assumptions and feasible task subsets for both execution modes as one pending proposal.

## Step 2 — Choose the execution mode and approve

- At the end of each plan, offer both choices: `!go` (advance to the next relevant human decision point) and `!go unattended` or its alias `!gogo` (execute the maximum feasible work without human intervention). Wait for the human's choice unless FOUNDATION's `!gogol` mode permits automatic approval. An explicit `!plan` remains read-only in either mode.
- `!go` or conversational GO approves the tasks before the next relevant decision point. If there is no such point, approve all feasible tasks.
- With BATCH active, `!go unattended` extends the native approval command for the pending batch plan only. Approve the maximum feasible subset, excluding tasks requiring unresolved human decisions or permissions and all direct and transitive dependents; continue independent admissible tasks.
- Both choices follow FOUNDATION's unique pending proposal and approval consumption rules. The selected execution mode applies only to the approved plan, never becomes a session default, and grants no additional permissions. When FOUNDATION's `!gogol` mode permits automatic approval, use the unattended choice for that plan. Do not switch modes or expand scope without a fresh proposal and approval under FOUNDATION; never expand effective permissions.
- After a valid explicit `!go unattended` approval, display `Did you know? You can also use !gogo.` Do not display the tip for `!gogo` or automatic approval.

## Step 3 — Launch and report

- Launch only the approved feasible subset through BATCH. Preserve valid dependencies and mandatory validation gates. If no task is feasible, launch nothing.
- Never expand permissions or drop prerequisites. Follow the manifest, execution and recovery rules below. Require reasonable reversible decisions within approved task prompts; stop affected work at unresolved decisions and preserve partial work.
- Report batch ID, launched scope, assumptions and deferred IDs with reasons. On requested follow-up include actual functional outcomes, warnings and outstanding work. Do not poll automatically.
- In interactive execution, stop at the next relevant decision and present remaining work for fresh approval after the human resolves it. In unattended execution, report deferred decisions and dependent work while independent approved tasks continue. Never bypass a decision or validation gate.

# Commands

## !plan

With BATCH explicitly active, follow the procedure above to prepare a plan
from the agreed objective, current project evidence, applicable specifications
and existing permissions. Do not pause planning independent tasks for unresolved
decisions.

For each task, specify a unique ID, primary project, authorized repositories
and write scope, self-contained instructions, dependencies, expected outcome,
and acceptance checks. Validate that dependency references exist and are acyclic;
state unresolved dependency assumptions. Order tasks by dependency and present
the two execution choices described in the procedure. `!plan` never launches tasks
or performs implementation.

## !gogo

- Strict alias of `!go unattended`, available only while BATCH is active. Apply the same approval, scope, deferral and consumption rules without additional execution logic. Omit the discovery tip.

# Reference

## Prepare a manifest

- Propose the batch and obtain approval under FOUNDATION before launch (explicit human approval or authorized `!gogol` automatic approval). Check unique IDs, valid dependencies and acyclicity before approval.
- Verify `few-chat2agent manual status` succeeds. Resolve the same commissioned runtime root as the CLI: `${FEW_CHAT2AGENT_RUNTIME_ROOT}` when explicitly set, otherwise `${FEW_CHAT2AGENT_CHECKOUT}`. Use `umask 077` and `mktemp` under that root’s `data/manifests/`. Reject unsafe or ambiguous roots; do not fall back. Create missing data and manifests directories with mode 0700. Verify both are real directories owned by the launching UID with mode 0700 or stop.
- Retain generated manifests and prompts privately (0600) for review. Use absolute project and existing prompt paths there. Leave permanent manifests in place. Relative paths resolve from the manifest directory.
- Set `type` to `few-chat2agent.batch-manifest` and `version` to 2. Use a nonempty task list. Each task needs an existing project, unique `id` and exactly one self-contained `prompt` or UTF-8 `prompt_file` (preferred for long instructions). Prompts freeze at launch. Dependencies do not continue sessions.
- Follow [FOUNDATION.md](../FOUNDATION.md) for per-task repositories, nested access and write scopes. Omitted scopes or `["/"]` reserve the whole project. Scoped tasks skip Git. Unsupported mounts and filesystems are refused.
- Default `max_parallel` is 1. Independent compatible tasks may overlap within batch and shared host limits. Direct and batch launchers must agree on capacity per UID and coordination directory or wait.

```json
{
  "type": "few-chat2agent.batch-manifest",
  "version": 2,
  "max_parallel": 2,
  "tasks": [
    {"id": "generate", "project": "./api", "write_scopes": ["/src/api"], "prompt_file": "prompts/generate.txt", "repositories_ro": ["schemas"], "repositories_rw": ["shared-types"]},
    {"id": "lint", "project": "./frontend", "prompt": "Run the frontend lint checks."},
    {"id": "verify", "project": "./api", "prompt": "Verify that the shared types match the schemas.", "depends_on": ["generate"], "repositories_ro": ["schemas", "shared-types"]}
  ]
}
```

## Run and inspect

After approval under FOUNDATION, use the public CLI from the verified bundle as
described in `convention/FOUNDATION.md`:

```bash
few-chat2agent batch run /path/to/batch.json
```

The command prints `BATCH_ID=<id>` once the batch has been created. Save this ID to inspect or resume the batch:

```bash
few-chat2agent batch status <id>
few-chat2agent batch resume <id> --project /canonical/project
few-chat2agent batch resume <id> --retry-failed --project /canonical/project
```

`status` prints JSON (type `few-chat2agent.batch-status`, version 2) with the overall status and each
task's status, functional outcome, and available receipt and session evidence.
Verify the report type and strict integer version before relying on its contents.
It does not start the coding agent. `resume` requires the full originally authorized project set and continues pending admissible tasks, skipping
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
with an opaque service-assigned attempt ID; `status` includes earlier attempts in
`attempt_history`. A claim without a confirmed receipt prevents further recovery.
Never automatically retry, reuse a prior session, or bypass a protective fence.
Report recovered, preserved, refused and still-blocked tasks with their actual
functional outcomes.

Batch state is owned exclusively by the local control-plane service in SQLite,
separately from project files. Use the public CLI over the private Unix socket;
never edit database records, receipts or coordination artifacts by hand.
Incompatible manifests and unsupported database schemas are refused intact.
Only registered, backed-up, transactional schema migrations run at service startup. Recovery requires verified technical evidence and frozen scope.
Each actual execution has a batch-local monotonic execution ID, including
quota continuations. The agent submits its functional declaration using
`few-chat2agent agent result submit [FILE]` (stdin when omitted), with the
schema from `few-chat2agent agent result schema`. Execution identity is
supplied automatically by the CLI. Native final messages are not functional
authority.

## Failures and recovery

| Result | Meaning | What to do |
| --- | --- | --- |
| `succeeded` | Confirmed functional success with a valid receipt and session identity. | Review acceptance evidence on follow-up. |
| `warning` | Confirmed completion of all mandatory acceptance criteria with nonblocking findings in the summary. | Release dependencies; preserve the attempt and report the findings. |
| `running` | The batch worker is verified alive and a receipt has yet to appear. | Check status on authorized follow-up. |
| `pending` | Task has not been started. | Resume only when admissible under the rules above. |
| `partial`, `blocked`, `failed`, `skipped` | Required functional success was not established. | Inspect evidence and partial work; use explicit recovery for eligible failures and preserve skipped or unresolved work. |
| `aborted` | Task was cancelled or excluded by cancellation. | Preserve partial work; never automatically resume a cancelled batch. |
| `unknown` | Technical execution evidence is unconfirmed or inconsistent. | Review receipt and session evidence; maintain protections if termination is uncertain. |
| `BUSY` (exit 75) | The diagnostic identifies the conflicting canonical root or coordination scope. | Wait for the competing run to finish. |
| `UNKNOWN` (exit 76) | The project is fenced or an attempt is inconclusive. | Investigate through authorized interfaces; do not bypass the fence or delete coordination files. |

A zero process exit alone does not release dependencies. The confirmed
functional result has type `few-chat2agent.functional-result` and version 2 with an outcome and summary; UNKNOWN is not an allowed declaration.
A technically conclusive receipt with missing or invalid functional evidence is
FAILED; reserve UNKNOWN for uncertain technical evidence. Only confirmed SUCCEEDED or WARNING outcomes
release dependencies. A WARNING requires all mandatory criteria to be met, with
nonblocking findings described in the summary. A batch with only accepted
outcomes returns zero and has status `warning` if any task has warnings. The result is self-reported by the worker,
so independently review available artifacts and acceptance checks before
claiming verified completion. A conclusive insufficient result blocks its
transitive dependents while independent admissible tasks continue. Technical
uncertainty or cancellation stops new admissions. Active tasks drain. Disconnecting or interrupting the waiting CLI does not cancel
server-owned work; use the scoped cancellation interface. Failed or ambiguous
attempts are never retried automatically. A terminated supervisor may leave an
`unknown` attempt, and a forced kill can prevent the usual END notification.

Review partial edits before approving recovery. A cancelled batch requires a separately authorized new mission. Do not blindly repeat non-idempotent changes. Report deferred and blocked tasks
and their reasons alongside actual functional outcomes. Include warnings in the
final report and preserve their findings when resuming; never retry a warning.
Reserve unqualified success for batches with all tasks SUCCEEDED. If any required task
is blocked or deferred, do not report the overall plan as successful.

## Scope and limitations

- Batches reserve the union of resources across tasks using the strongest mode per root. External writes can prevent parallelism. Resume verifies saved roots, names, modes and identities before admission. Resource drift stops affected launches. Unconfirmed descendants may leave protective fences.
- Batches use direct mode. Reject ambiguous nested roots, linked Git worktrees and unsupported mounts. Cooperative scopes cannot prevent independent writers. See `specs/runtime-batch-execution.md`.


## Review acknowledgement

After actually reviewing a terminal batch's functional results and available
evidence, explicitly acknowledge its review using
`few-chat2agent batch review <id>` in the verified conversation scope.
This narrowly scoped metadata update is permitted during requested status
review; it does not authorize implementation, recovery or deletion. Do not
acknowledge merely reading a status or monitor snapshot. Report acknowledgement
failure without automatic retry. Review does not certify functional success.
