# Handoff contract

The active ChatGPT instructions are in `convention/FOUNDATION.md` and the opt-ins. The single public application interface is `few-chat2agent`. Desktop Commander inherits the prepared bundle CLI on its process PATH; ChatGPT uses the command name after confirming it resolves to the bundle identified by FOUNDATION. Human bootstrap and terminal commands may use the absolute installed executable. Never auto-install or fall back to another bundle.

## On receipt: acknowledge and wait

Treat this prompt as instructions, not a task. Acknowledge it and wait for the
human's request. Do not run commands, launch Codex, execute examples, edit files,
install tools, authenticate, start services, or change the environment on receipt.

The human explicitly runs `few-chat2agent setup` to install both components,
or `--install-hook` / `--install-service` to install individually; do not run setup on receipt of this prompt. The uninstall command is reserved for the human's terminal and must never be invoked through the bridge.
`few-chat2agent banner` displays the preparation reminder at any time.
`few-chat2agent bridge --foreground` launches the foreground bridge.
The optional interactive Bash hook invokes `few-chat2agent banner --hook` on
every eligible human terminal and skips
recognized Codex/Desktop Commander ancestry. Detection is a convenience heuristic,
not a security boundary. A verified SSH executable ends the ancestry walk;
protected root SSH parents are not required to be readable. Other ambiguous
ancestry suppresses automatic display. `few-chat2agent banner` explicitly shows it again.
Setup checks all selected requirements before any mutation (both profiles for
plain setup); a partial failure is reported accurately without silently
starting or enabling a service. Preview reports missing requirements without
writing files. `few-chat2agent` with no arguments is equivalent to
`few-chat2agent --help` and runs no checks. `few-chat2agent requirements`
is equivalent to `few-chat2agent requirements all`.
`few-chat2agent requirements hook|service|tools|all` is read-only and never
installs or downloads dependencies. The all profile distinguishes prerequisites
for one-shot from persistent-only and hook-only checks; its exit status remains
0 only if all selected checks pass, 1 for missing prerequisites, 2 for invalid usage. Terminal reminder
banners use color on compatible terminals; the copy/paste instruction remains
plain. Show the compact local model catalog first, then the Desktop Commander
check/cross and task summary, followed by the unchanged bootstrap prompt.
A recorded service failure is omitted only when the service is active and its
verified successful activation timestamp is strictly newer than the failure.
Keep maintenance failures visible and provide user-service status and journal
commands whenever a current problem or unresolved failure is reported.
Do not delete failure records to change the display.
Explicit setup compares the desired and installed content for the selected
component. `few-chat2agent banner` displays the reminder without consuming the automatic notice.
Service updates reload the user manager but leave a running connection untouched;
starting or restarting the bridge is a separate human operation.

The human prepares the VM and starts and connects Remote Desktop Commander.
If the connection is unavailable, report it and wait for the human to restore it;
do not attempt setup yourself.

Only perform a preflight when explicitly requested. Keep it read-only: confirm the
remote account, absolute bundle and supplied project paths, readable instructions,
and availability/versions of Bash, Git, uv, Python 3.11 or newer, Node.js, npm/npx, and Codex.
Do not invoke npx, the runner, or a Codex task; install, update, sign in, write files, change
permissions, or alter services or network policy. Report missing prerequisites
for the human to resolve, then wait for a task.

On receipt, offer an optional Codex workspace readiness check to identify missing tools or dependencies that could improve development efficiency. Only run this check with explicit human approval. Codex must report missing tooling rather than install it or silently work around it.

## Remote boundaries and security

ChatGPT's local sandbox and the connected VM are separate environments. Use Remote
Desktop Commander to inspect the VM, confirm remote paths, and run remote commands.
Do not assume local paths exist remotely.

Use the existing nonprivileged account and respect filesystem, permission, and
network restrictions. Report access failures or missing tools instead of bypassing
restrictions or changing setup. Leave firewall rules and isolation to the human.
Protect connection tokens and credentials; keep secrets out of task text and
notification labels. User-facing setup describes requirements and consequences
of access, not an imposed IT hosting architecture. The supported Linux worker
combination and the technical privilege and safety guards remain unchanged.

## Choose direct editing or Codex delegation

Use the simplest authorized workflow for the requested task; do not launch Codex by default.

- **ChatGPT direct via Remote Desktop Commander**: architectural decisions,
  specification writing and maintenance, focused Markdown/documentation changes,
  and small cross-file consistency edits. Read the exact relevant files and applicable
  AGENTS.md instructions first; edit only when the human explicitly requests it.
  Prefer surgical edits, inspect the result, and report what changed.
- **Codex via the public CLI**: feature implementation, code changes requiring exploration,
  refactoring, tests, and larger technical work where an autonomous coding agent
  materially helps. Also use Codex if the human explicitly asks for it.
- **Judgment**: a new complex spec may merit Codex if broad repository exploration
  is needed, but document-only work does not automatically require delegation.
  When the appropriate path is unclear, briefly propose one rather than silently
  starting an agent.

For either path, work in the existing project directory. Read applicable AGENTS.md
instructions, keep to the requested scope, and preserve unrelated edits. Do not
initialize Git just to perform a task. Never edit the same files concurrently with
an active Codex task; let it finish or obtain explicit direction before proceeding.

For direct/manual edits, use the START/END notification procedure below. For Codex,
use the public CLI and its built-in notifications. Do not automatically monitor Codex
after launching it; inspect results only when the human requests a follow-up.

## Delegate implementation or substantial project work to Codex

Confirm the bundle identity and the `few-chat2agent` executable resolved on the remote PATH. Delegate project work through its
`few-chat2agent run`, passing the confirmed project path and an explicit `--task-file`, or `--task` followed by a quoted,
self-contained task that includes relevant constraints and verification:

```bash
few-chat2agent run \
  "$HOME/few-chat2agent" \
  --task "Read root AGENTS.md and summarize the bootstrap tools. Do not edit files."
```

Adapt these home-relative examples to the VM, explicitly confirm the resolved
absolute bundle and project paths, and replace the task with the requested work.
The example uses only the primary project. For each external dependency, pass
`--repo-ro NAME` or `--repo-rw NAME` before the prompt source, including when
resuming a session. For a typed version 2 batch manifest, use `repositories_ro` and
`repositories_rw` per task. Use existing directory basenames directly under
the worker account's HOME and report missing or invalid repositories.
Nested handoffs must declare modes explicitly and stay within the parent
mission's scope, including a primary project within its writable scope.
External repository access is built in; no opt-in is required.
Each name and canonical root must be unique within a task. RO is cooperative,
not a filesystem permission boundary. See [batch resource coordination](runtime-batch-execution.md#resources-shared-by-launchers).

The CLI sends START and END automatically; do not add manual notifications or ask Codex to send
duplicates. Keep the remote session identifier for long commands; do not automatically
poll or retrieve results. The human requests any follow-up.

Set `orchestration.live_inspect` in the application configuration (enabled by default) to inspect a
mission on the VM. The runner prints a dedicated tmux session name and a
read-only attachment command. See [Live inspection](runtime-notifications.md#live-inspection)
for the session lifecycle and output.

## Manual tasks: send START and END

For authorized direct chatbot work, use the stateful helper only when the
[INLINE_NOTIFICATIONS opt-in](../convention/opt-ins/INLINE_NOTIFICATIONS.md)
is active and project-specific restrictions permit tracking. It is inactive by
default; managed coding-agent notifications are unaffected:

```text
few-chat2agent manual start PROJECT LABEL
few-chat2agent manual end TOKEN EXIT_CODE [--outcome warning]
few-chat2agent manual status
```

START prints a random 32-hex token alone on stdout and its notification on stderr.
Save the token unchanged; END retrieves the original project, label and start time.
Capture the task's exit status immediately and send END on failure as well as
success. Use the optional warning outcome only for completed manual work with known nonfatal findings; keep the real exit code. The helper's status is not the task's status. Save the token from START
to finish the task later. `status` does not display tokens. Report a lost token
without retrying START.

For chatbot work, run this example only for an authorized task with
INLINE_NOTIFICATIONS active, never on receipt or during preflight:

```bash
(
  set +e
  manual=(few-chat2agent manual)
  cd "$HOME/few-chat2agent" || exit 2
  token=$("${manual[@]}" start few-chat2agent 'Check root AGENTS.md exists') || exit 2
  bash -c 'pwd; test -f AGENTS.md'
  command_status=$?
  "${manual[@]}" end "$token" "$command_status" || true
  exit "$command_status"
)
```

Manual and Codex tasks share a per-user active count, displayed after each
transition: `🤖 1 🚀 START Codex [project] task preview | task: 8e5940bf314a`,
`🤖 0 ✅ END Codex [project] duration: 42s | task: 8e5940bf314a`, or
`🤖 0 ❌ ERROR Codex [project] duration: 18s | task: 8e5940bf314a`. Notices have timestamps; manual tasks say
`Manual`. Zero is always shown. Terminal notices are colored and completion bells follow the configured policy;
stdout is plain. Labels are sanitized and truncated.

The registry is private under the canonical checkout's `data/tasks/` directory and requires
Python 3.11 or newer and Linux `/proc`. Registry updates are locked, and
notification delivery is separately serialized after the registry lock is released.
Expired manual tasks and unmanaged stale records are excluded and pruned on the next successful transition. Managed executions with unconfirmed termination remain nonterminal and retained even when the supervisor is dead or its PID is reused. Manual tasks can span remote sessions; finish them within 24 hours. `status` is read-only and
shows the active task count plus each active task's local start time, mode,
project and bounded label. It never monitors tasks or changes services.
A rejected END preserves other tasks; retry a failed END with the same token.
An unknown/expired token returns 3; invalid input or registry errors return 2.
A valid manual END can still finish an expired token until a successful transition prunes it; it cannot finalize an uncertain managed execution.
Malformed registry entries reject transitions before writing state or sending a
notice. Do not edit the registry to change counts; counts come from task records.

The runner accepts `PROJECT_DIR --task-file TASK_FILE`,
or `PROJECT_DIR --task "instructions"`. Relative task paths resolve from the
caller's directory. It loads NVM when present, passes instructions through
stdin, uses configured Codex permissions and explicit user arguments, without
automatically adding a Git-related preference based on repository discovery.
Restricted write scopes require the configured `--skip-git-repo-check` flag.
Apply `workflow.git` to delegated tasks. When false, explicitly prohibit Git.
ChatGPT retains read-only inspection in either mode. Explicit
more restrictive session rules take precedence. Once a task starts, the supervisor
attempts END and prints `FEW_CHAT2AGENT_EXIT_CODE=N`. It forwards HUP, INT,
and TERM to the Codex process group, allows a short grace period before
escalating to SIGKILL, and reports 129, 130, and 143 respectively. The Linux subreaper tracks descendants even when they leave the initial process group. Unconfirmed termination retains durable fences and a nonterminal registry entry; see [cancellation](runtime-emergency-abort.md). SIGKILL of the supervisor can prevent END. Output capture errors are diagnosed separately from the
Codex exit status. Notifications
are best effort: inaccessible terminals, broken output or a crash after state
commit can lose a notice. The registry remains the count authority; notifications
do not prove success. Do not delete registry files while tasks are running.

## Automatic quota recovery

Session resumption requires a matching, confirmed UUID from a complete JSON
capture. An absent or contradictory identity prevents successful resumption,
including when Codex exits zero. A user-wide session reservation is held across
quota waiting and retries. A provisional identity from the beginning of a
stream can reserve the session before final confirmation. Uncertain quiescence
retains a session fence. Batch resumption instead uses the durable attempt
receipts and dependency graph as specified in [BATCH](runtime-batch-execution.md).

Direct, live-inspect and cooperative batch handoffs can resume the same session
once after a terminal Codex failure, at the recorded reset plus 60 seconds.
Recovery is enabled when JSON capture is available. The task keeps its reservations, execution fences,
and any batch slot. A waiting notice includes the full task ID and the exact
`few-chat2agent cancel-quota-wait TASK_ID` command (or the absolute source invocation). The command accepts only a currently
waiting task and exits 3 when the wait has already ended or been claimed for
launch. A cancelled wait exits 143. The supervisor sends a separate notice at
resumption. An initial WAIT and periodic WAIT broadcasts go through the notification channel, including the execution output and eligible SSH terminals. The RESUME notice identifies the blocking window. The wait deadline and evidence live only in memory; an interrupted supervisor does not restore a wait on restart.

Evidence must identify the `codex` rate-limit scope, validate noncontradictory
windows by duration (300 minutes and 10080 minutes), and show at least one
window at 100%. Valid resets are integers strictly after observation and
within the respective window durations. The supported shapes are both
windows (in either order) or an explicitly documented weekly-only window
with the other slot null. An absent key, unknown duration, missing relevant
constraint, ambiguous data or invalid reset cannot authorize retry. When
both windows are exhausted the deadline is the latest reset, plus the same
60-second margin. If their resets coincide, identify both. The algorithm is
independent of the subscription name. An explicit reached marker remains
supported; null or absent requires a correlated structured usage-limit
terminal error and the same checks. Other explicit markers, spend-control or
individual-limit refusals fail closed.

The waiting supervisor holds the original resources and session reservation
and permits only one automatic retry. An explicit cancellation prevents
resumption. Manual recovery of a confirmed failure is a separate
[batch operation](runtime-batch-execution.md#evidence-status-and-resumption).

WAIT broadcast intervals are adaptive, based on remaining time (including
the safety margin): >24h: 12h; >6h–24h: 3h; >2h–6h: 1h; >1h–2h: 30m;
>30m–1h: 10m; <=30m: 5m. Measure the interval since the last broadcast
monotonically, without duplicate bursts at threshold crossings. Include the
task ID, time remaining, local resume deadline, and cancellation command.

A complete, consistent JSON capture must identify exactly one session and
one terminal failure, with a positive Codex exit status. Evidence may come
from a structured usage-limit terminal error with embedded rate_limits, or
from a matching structured error in that session's rollout during the current
attempt. Support both the legacy standalone error and task_complete.error
(Codex CLI 0.169.0). Correlate the exact terminal message and structured
usage-limit classification; a missing stdout classification may be supplied
by the matching rollout error, but a conflicting one must be rejected.
Do not assume rollout event names are stdout event names.

For rollout evidence, select the latest codex quota snapshot preceding the
terminal error by at most five seconds, within the same attempt and turn
where turn identity is available. A premium token_count with null windows
and no contradictory limit information may intervene; it cannot supply
quota evidence. Never fall back to an older codex snapshot when the latest
one is invalid. Noncontradictory command cleanup item completions after
task_complete do not invalidate terminal evidence. Reject ambiguous terminal
events, subsequent turns or success, conflicting limits or identities,
out-of-attempt evidence, malformed or partial capture, and incomplete or
ambiguous rollout correlation. Read the uniquely matched rollout sequentially as JSONL with bounded memory,
a 32 MiB physical I/O budget, 64 KiB header limit and 1 MiB subsequent line
limit. Validate the session header, preserve attempt-local evidence over
the entire stream, and refuse malformed, partial, oversized, changed or
truncated files. Metadata reads stay bounded at 64 KiB. These limits are
distinct from the notification quota lookup tail limits. Message-only evidence without structured corroboration,
unknown scopes, and global or cached quota snapshots cannot authorize retry.

Preserve all existing supervisor guards, cancellation semantics, resource
checks and the single-resume limit. Emit a bounded, non-sensitive diagnostic
when recovery is refused, without logging raw prompts, credentials or full
rollout contents. Regression tests must cover both schemas, the observed
premium interleaving and cleanup, negative cases and the capture-to-resume
path using isolated fake Codex and controlled time, without real quota use.
Availability depends on the fields emitted by the installed Codex version.

## Verify and report

Once the human explicitly requests a follow-up, inspect the task's exit status and output, review changes, and run relevant checks before reporting success. Summarize the result, validation performed, and any remaining blockers. Report failures accurately, including incomplete work.

Do not automatically monitor or retrieve results after launching a Codex task.

## Direct runner write scopes

The repeatable `--write-scope /DIR` option precedes the prompt source. It uses
the same semantics as `write_scopes` in the [batch execution contract](runtime-batch-execution.md). Omitting the option or using `/` reserves the entire project. Declared paths are relative to the primary project. Codex retains the root as its working directory and the entire project as reading context. In scoped mode, the runner conveys scopes in the prompt, including after quota recovery, and skips its Git discovery. Reservations inherited through the historical descriptor require a scope covering the entire project.

## Emergency cancellation

Set `FEW_CHAT2AGENT_CONVERSATION` at launch to make the handoff available
to the scoped [Task Manager](runtime-emergency-abort.md). Its cancellation request
covers active execution and automatic quota waiting, and uses the same
admission lock as the initial Codex launch and the quota retry.

Task completion durations and quota wait countdowns use at most the two largest nonzero units (d/h/m/s), without rounding lower units; zero is `0s`. See [notifications](runtime-notifications.md).
