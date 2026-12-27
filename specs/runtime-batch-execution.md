# Cooperative batch technical contract

BATCH executes a graph of Codex tasks for a single Linux account. It requires
Python 3.11 or later and the Linux primitives of the direct runner. The runner
passes prompts on stdin and uses its usual Codex configuration for transport,
authentication and permissions.

Batch workers use cooperative reservations passed by the supervisor. This
coordination is not an isolation profile. The direct CLI rejects internal
options `--reservation-fd` and `--attempt-id ID --receipt PATH` without a verified
profile. No experimental offline Bubblewrap application profile; retain independent
Bubblewrap isolation for automated tests.

The manifest requires `type: "few-chat2agent.batch-manifest"`, `version: 2`.
State carries its own `type: "few-chat2agent.batch-state"`, `version: 2`, and the
typed manifest snapshot. Reject incompatible formats (missing or erroneous type,
unsupported version) with an explicit diagnostic and exit code 2; preserve files
and protections, without migration or deletion.

## Command interface

```text
few-chat2agent batch run MANIFEST
few-chat2agent batch status ID
few-chat2agent batch resume ID
few-chat2agent batch resume ID --retry-failed --project PROJECT [--project ROOT ...] [--accept-partial TASK_ID ...] [--resolved-blocked TASK_ID ...]
```

The public CLI loads the common environment including NVM if present and
preserves the calling directory, without a public shell adapter.

- `run` validates and snapshots the manifest, acquires the reservation, publishes
  initial state, then writes `BATCH_ID=<id>` on stdout before launching tasks. This
  identifier consists of 32 lowercase hexadecimal characters. Runner output follows
  on the usual streams.
- `status` reads state, receipts and worker identities without taking the project
  lock or modifying files. On success stdout contains a JSON object and exit code
  is `0` regardless of batch outcome.
- `resume` reloads the existing batch state. It rereads state under the batch lock
  and checks receipts. If tasks remain pending it acquires the same resource
  reservation as `run`. Resumption continues the task graph without resuming a Codex session.

| Code | Meaning |
| --- | --- |
| `0` | All tasks have confirmed functional success or nonblocking warning for `run` or `resume`, or `status` read succeeded. |
| `2` | Argument, validation, state reading or other error handled by the CLI outside attempt publication. |
| `75` | `BUSY` at admission due to lock conflict or admission mutex timeout. |
| `76` | `UNKNOWN` for interrupted result evidence or a barrier blocking admission. |
| `129`, `130`, `143` | Interruption by HUP, INT or TERM respectively when the supervisor can return cancellation or stop between tasks. |
| Receipt code or `1` | After admissible branches, the first insufficient outcome in manifest order determines the code, except when uncertainty or cancellation takes priority. An insufficient functional outcome with zero technical code returns `1`. Technical uncertainty returns `76`. |

Codes overlap. For example Codex may exit with `75` or `76` and produce a receipt
`kind: "codex"` with a `failed` result. Admission diagnostics and structured
results clarify context. SIGKILL addressed to the batch interrupts the process
without a chosen code or CLI finalization.

## Manifest and admission

The manifest is a regular UTF-8 file of at most 16 MiB. Its JSON object contains
`type: "few-chat2agent.batch-manifest"`, `version: 2`, a nonempty `tasks` array and
optional positive integer `max_parallel`, default 1. Each task contains `id`,
`project`, exactly one of `prompt` and `prompt_file`, and may define `depends_on`,
`repositories_ro`, `repositories_rw` and `write_scopes`. The `depends_on` list,
empty by default, contains distinct task identifiers in the same manifest.
The `repositories_ro` and `repositories_rw` lists, empty by default, contain
external repository directory names to inspect or modify respectively. A name
may appear only once per task. Array order sets rank and may include references
to higher-ranked tasks.

Each identifier is unique and matches `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`. Each prompt
contains UTF-8 text with at least one non-whitespace character and no NUL. A
`prompt_file` must be a regular UTF-8 file of at most 1 MiB. Duplicate JSON keys,
missing dependencies and cycles are rejected before publication. Relative paths
remain relative to the directory of the supplied manifest path, even if it is a
symlink. The snapshot contains inline prompts, canonical paths, dependencies and
sorted `repositories_ro` and `repositories_rw` lists for each task. The `resources`
object is indexed by task identifier. For each task, `bindings` associates selected
names with their canonical roots, and `roots` contains the effective mode and
identity of every root including the primary project. Subsequent changes to
manifest and prompt files have no effect on the snapshot. The snapshot also
freezes handoff settings, model and effort, and applicable recovery parameters.
The optional additive `notifications.bell` and `notifications.broadcast`
settings default to `final` and true respectively if absent in an existing
snapshot; normalize only these fields in memory without rewriting stored
evidence. All other frozen fields remain mandatory.
The complete serialized snapshot is limited to 16 MiB. The runner verifies
bindings, modes and identities before each task execution. Resumption also checks
all resources before resuming a batch with pending tasks. Drift observed by a
supervisor after intent publication causes infrastructure failure before any
Codex launch for that task.

## Resources shared by launchers

The primary project is RW. Each selected name designates a directory directly
under the execution account's `HOME`. Its canonical path must remain strictly
inside that HOME. Mode comes from the task declaration. Empty selection reserves
only the primary project. Declarations designating the same canonical root more
than once, including the primary project, are rejected. An invalid name or
missing directory fails admission. Batch resources must remain outside the batch
control and project lock trees.

Admission uses nonblocking flock locks acquired in canonical path order. Reservation
is all-or-nothing. A brief shared admission section synchronizes overlap checks
and lock acquisition. The direct and batch runners retry only the internal
`resource-admission` mutex every 50 ms, with a monotonic 15-second deadline per
acquisition. On deadline they return `75` and `BUSY: resource admission timeout after 15s`.
The mutex is released when checks and lock acquisition in the section finish,
before execution. Once the section is reached, resource or batch cap conflicts
are reported immediately. Coordination entries persist in the canonical checkout's private
`data/locks/` directory, protected by the per-UID checkout binding. RW excludes every other reservation of the resource. RO allows concurrent
cooperative readers. The direct runner reserves its set for the task duration.
The batch reserves the union of its resources throughout execution, in the strongest
mode requested for each covered part. Supervisors inherit this reservation and
internal arbitration allows tasks with compatible resources to execute in parallel.

Nested project and external repository roots within one reservation are rejected.
Concurrent overlapping tree reservations exclude each other, including when
lexically distinct paths share a Linux identity. Paths beneath another Git tree,
indirect Git metadata such as `.git` files of linked worktrees, subtree mounts on
the path and mount points within a resource are rejected. Mount changes, undeclared
Git redirections and root moves during execution are outside cooperative scope.
All participants must use this implementation, the same coordination directory
and a shared view of mounts. An old uncertainty marker without an identifiable
root is treated conservatively until associated with a root or a reboot.

Each execution publishes a durable barrier per resource before probes and launch.
An individual RO barrier may coexist with other readers while its supervisor
holds the presence lock. An abandoned, unreadable or invalid barrier causes
subsequent admissions on affected roots to be refused. Codex success alone never
clears a barrier. The runner requires proof that descendants have terminated.
For direct runner tmux inspection, it also requires evidence of session process
quiescence. The supervisor acts as Linux subreaper and the kernel's `ECHILD`
establishes descendant termination. A valid barrier from an earlier Linux boot
may be cleared at admission under lock. An attempt lacking a conclusive receipt
remains ambiguous. Batches run in direct mode. RO is a cooperative convention.
Process permissions and ability to write outside declared resources depend on
the runner and environment.

### Primary project write scopes

Optional `write_scopes` is a nonempty list of directory paths relative to the
project root and prefixed by `/`. Absence and `["/"]` give a whole-project RW
reservation. Duplicate entries and descendants covered by a parent are eliminated.
Components `.`, `..` and `.git` are rejected. Retained directories are traversed
without following symlinks. A missing path retains the identity of its existing
ancestors. Creating missing components is compatible with the reservation if
these identities remain stable. The task may create necessary intermediate
directories and accepts those another task already created, without modifying or
replacing them. Identities are rechecked at admission, before execution and on
resumption. Scopes require a supported local view of mounts (ext2, ext3, ext4,
XFS, Btrfs, tmpfs or OverlayFS).

The working directory and reading context encompass the entire project. Writes
are cooperative. A root-level file modification requires `/`. A scoped task
runs neither Git commands nor Git discovery and leaves shared Git metadata intact.
At admission the launcher always checks metadata layout to detect redirection
outside the reservation. For a scoped task it requires `--skip-git-repo-check`
in configured arguments and rejects incompatible configuration without running
`git rev-parse`. See the [commands contract](workflow-commands.md). External
selections remain at whole-root granularity.

Component-wise overlap is symmetric between parent and descendant. Disjoint
directories can be used in parallel. The batch reserves the union for its entire
duration and workers verify that it covers their own scopes. A whole-project read
within the batch may coexist in the union with narrower RW scopes. The scheduler
serializes those tasks relative to each other. An uncertainty barrier is associated
with the scope of the task that started even if its reservation derives from a
parent. `WAITING` identifies conflicting tasks within a batch. An incompatible
reservation at admission produces `BUSY`.

State retains scopes and their identities with each task's resources. States must
follow the current format and required resource evidence; do not admit incomplete
obsolete state. Inconsistent scope declaration and resource capture cause state
rejection. Intents and receipts retain immutable identities per attempt.

## Scheduling and signals

The parent takes ready tasks by manifest rank and skips tasks whose resources
are incompatible with an active task. A dependency must have a validated functional receipt with SUCCEEDED or WARNING
before its dependent task can be admitted; technical code zero alone, PARTIAL,
BLOCKED, FAILED, ABORTED, SKIPPED or UNKNOWN never releases a dependency. A
conclusive insufficient result blocks only its direct and transitive dependents;
independent admissible branches may continue under existing guards. Codex start times and
notification order can differ from admission order.

`orchestration.host_max_parallel` sets the shared cap for direct runner Codex tasks,
including resume and tmux inspection, and batch tasks under the same UID and
coordination directory. It accepts a decimal integer from 1 to 999999999 and defaults
to 8. Manual tasks and launches outside the kit are excluded. Former application
variables no longer configure the cap. Incompatible active and requested values
yield `BUSY` with both values and a reference to [configuration](../conf.samples/few-chat2agent.jsonc).

Under the admission mutex the launcher checks incompatible policies and takes a
shared lock on `v2-cap-<cap>`. Each task takes one exclusive lock on `v2-slot-<index>`.
The batch passes these two descriptors to the task supervisor, which verifies the
inherited reservation. The parent waits for occupied slots by timed polling. The
direct runner returns `BUSY` if all slots are occupied. In tmux mode the pane
process acquires the slot before starting the task. The supervisor retains the
slot during automatic recovery after quota exhaustion (see [handoff](runtime-handoff.md#automatic-quota-recovery)).
The batch also applies its `max_parallel` (default 1) and reports the effective
limit if the manifest requests more than the host cap.

The shared cap requires compatible launchers using the same coordination names
and roots. Any coexistence of incompatible supervisors over shared resources is
forbidden; verify quiescence and preserve protections before any authorized switch.

Each admitted task starts a separate Python supervisor process via `subprocess`,
with its own process group. The direct runner remains responsible for descendants
and notifications. Conclusive failures block their direct and transitive dependents.
The parent continues admissible independent branches. Uncertainty about a technical
attempt or cancellation closes admissions. On HUP, INT or TERM the parent ceases
admissions and forwards the received signal to all active supervisors. Termination
during initialization may leave an intent without a receipt. After parent SIGKILL,
already launched supervisors may continue and publish receipts. They retain the slot,
full reservation and batch lock until exit. A killed supervisor may leave descendants,
a barrier and a missing receipt. Codex inherits slot and host policy descriptors,
extending their locks if the supervisor is killed for as long as the process retains
the descriptors. In a batch, Codex receives neither resource locks nor the batch lock.

## Evidence, status and resumption

State is stored in `data/batches/<id>/` relative to the canonical checkout. Private directories have mode
`0700`, regular files mode `0600`. All belong to the current UID.

`state.json` contains `batch_id`, `manifest`, `resources`, frozen `settings` and
`recovery` contract; it remains immutable. The attestation `<batch_id>-<rank>.json.started`
is durable intent published before supervisor launch. Rank starts at 1. The
immutable attestation and receipt each carry their own distinct type and version 1;
the receipt uses `few-chat2agent.task-receipt`. Both bind attempt identifier, task
identifier and canonical project. Unsupported receipt formats are rejected without
mutation. The full receipt is published only after the runner returns. The parent
synchronizes the directory before using the receipt of a terminated supervisor.
Resumption also synchronizes it before deciding. Each publication synchronizes a
temporary file in the same directory, creates an atomic link without overwriting
an existing destination, then synchronizes the directory. The receipt contains a
`result` object with `kind`, `exit_code`, `process_exit`, `signal`, `stage`,
`capture_failed`, `functional` and `model_settings` (configured/observed model and
effort settings with provenance when available). The latter is null
without a confirmed declaration or contains `type: "few-chat2agent.functional-result"`,
`version: 2`, `outcome` and `summary`.
The declaration is the last JSON agent message of the completed turn, captured with
matching session identity and no technical or capture failure. Possible outcomes
are `SUCCEEDED`, `WARNING`, `PARTIAL`, `BLOCKED`, `FAILED`, `ABORTED` and `SKIPPED`.
UNKNOWN is reserved for technical uncertainty detected by orchestration; it is
not a valid agent declaration.
SUCCEEDED means all required acceptance criteria are satisfied without material
reservations. WARNING means all mandatory prerequisites and acceptance criteria
are satisfied, with explicitly described nonblocking findings; never use WARNING
to bypass an unmet required check, incomplete work, or an unknown outcome.
The summary reports work and checks (maximum 1000 UTF-8 bytes, bounded serialized
object). An admissible outcome requires a matching receipt, `kind: "codex"`,
`exit_code: 0`, SUCCEEDED or WARNING and a persisted confirmed session.
A nonzero native code, capture failure or missing/mismatched identity cannot
be overridden by a WARNING declaration. Preserve the actual process exit code. The declaration
remains worker self-assessment without independent validation. A verified,
technically conclusive receipt with exit code zero but no valid
functional declaration or confirmed session is FAILED (validation failure).
Preserve the native exit code and receipt. Unverifiable or inconsistent
technical evidence remains UNKNOWN and blocks admission and recovery.

After validating the attestation and before launching the runner, the worker
publishes `<batch_id>-<rank>.json.worker` with the same attempt identity, its PID
(`pid`), Linux start time in ticks (`start_ticks`, field 22 of `/proc/<pid>/stat`)
and system boot identifier (`boot_id`). Publication follows the same atomic and
immutable conventions as the receipt. On failure, the worker reports the error;
missing evidence does not permit safe explicit resumption.

If the Codex JSON stream supplies an initial session identifier, a provisional
identity can be retained in `<batch_id>-<rank>.json.provisional`. The immutable
`<batch_id>-<rank>.json.session` file contains the confirmed identity after matching
capture. The former may appear as `provisional_session_id` on an ongoing or
uncertain attempt without allowing confirmation of functional result. The latter
is necessary for confirmation.

`status` reads without mutation and returns `type: "few-chat2agent.batch-status"`,
`version: 2`, `batch_id`, `status` and `tasks` rows in manifest order, with `id`,
`project`, `depends_on` and `status`. Rows with intent or attempt evidence add
`attempt_id` and, when validated and available, `result` and `session_id`. When
multiple attempts exist, `attempt_history` exposes earlier attempts and the current
row describes the latest. Overall status takes the first present condition in the
order `running`, `unknown`, `pending`, `aborted`, `failed`, `blocked`, `partial`,
 `skipped`, `warning`, `succeeded`. A confirmed WARNING row has status `warning`
and retains its functional result and summary. Once all tasks are admissibly
finished, any warning makes the overall status `warning`; run/resume returns 0.
Other insufficient outcomes and uncertainty retain their precedence and codes.
Running work takes precedence over any result; technical uncertainty and pending
work precede terminal results. Confirmed errors precede warnings and success.
Each row exposes `functional_outcome` (null for pending, running or technically
unknown work); validated declarations carry `functional_source: "self_reported"`.
Unattempted dependents are blocked with
`blocked_by`, derived from immutable receipts and graph, without creating a fake
attempt. With valid attestation and absent receipt, `running` requires a valid worker
file and a non-zombie process with matching PID, start ticks and boot identifier.
A worker surviving the supervisor remains visible. An attempt without a verifiable
worker appears `unknown`, including if a Codex process survived it or the attempt
predates the worker file. The receipt takes precedence and is reread after worker
verification to cover concurrent publication. Reading remains a snapshot.
`running` status is for display only.

`resume` excludes concurrent execution of the same batch. It rejects all resumption
when an attempt is technically uncertain (76), cancelled or attempt evidence is
inconsistent with dependencies (76). Conclusive failure or absence of functional
declaration on a technically conclusive receipt blocks dependents and leaves
independent branches admissible. Intent without a valid receipt remains `unknown`
even if no Codex process started. Confirmed SUCCEEDED and WARNING attempts are skipped. Without `--retry-failed`,
only still-pending tasks are admissible. Missing frozen settings prohibit resuming
pending tasks. No terminal outcome or ambiguous attempt is automatically replayed.

### Explicit resumption after confirmed failure

`resume ID --retry-failed --project ROOT` authorizes a new attempt for confirmed
failures without recreating a manifest. Repeat `--project` for the exact set of
original roots (primary projects and external repositories); supply the original
conversation key. A functionally PARTIAL task requires `--accept-partial TASK_ID`,
a functionally BLOCKED task requires `--resolved-blocked TASK_ID`. Confirmations
are repeatable, targeted and valid only for tasks actually having that status.

Under batch and resource locks, recheck absence of active or uncertain workers,
historical evidence, current typed receipts, worker and session identities, dependencies,
frozen settings and coordination policy. Refuse any incompatible change, cancelled
batch, ambiguous history or unresolved persistent protection. Never import or invent
evidence. A new attempt receives a unique identifier suffixed `-rN` and immutable
`.json.recovery` attestation binding the previous attempt and outcome; retain all
previous receipts, intents and evidence. Preserve confirmed successes and warnings without retrying either, handle
transitive dependencies and continue admissible independent branches. Report
resumed, preserved or pending tasks. Frozen prompts and resources remain applicable;
inspect current state and partial effects before acting, without undoing changes
or blindly repeating work.

Explicit batch resumption may launch a new session; it is not implicit Codex session
resumption. Never substitute a new session for explicitly requested session resumption.
The only automatic quota resumption is described in [handoff](runtime-handoff.md#automatic-quota-recovery).
A voluntarily cancelled batch remains nonresumable; a new mission requires separate
authorization.

## Notifications and scope of guarantees

The runner publishes START. For a batch task, report validated captured WARNING
and PARTIAL as ⚠️ WARN (yellow), SUCCEEDED as ✅ END (green), and other
insufficient functional results (including missing/invalid declarations on
confirmed termination) as ❌ ERROR (red), even when the real process exit is 0.
Only technically unconfirmed termination emits UNKNOWN. Display the functional
outcome for native code 0 when it is not
SUCCEEDED; omit numeric exit codes from notifications. PARTIAL continues to block dependent tasks; its notification is
not evidence of acceptance.
Do not advertise a warning when a technical error, uncertainty, cancellation
or invalid capture takes precedence. Receipt validation remains authoritative
for admissions. Direct ordinary tasks retain the existing behavior. Already
accepted tasks skipped on resumption produce no notification. Delivery is best effort,
particularly during crashes. A notification, stdout exit marker or file produced
in the project cannot replace a receipt. See [notifications](runtime-notifications.md)
and [handoff](runtime-handoff.md).

Guarantees cover cooperative launchers and descendants tracked by the supervisor.
Writes delegated to external processes and writes of other accounts or hosts
are outside this coordination.

The [offline CLI tests](../tests/integration/test_batch_cli.py) and [persistence tests](../tests/integration/test_batch_state.py)
use temporary states and a simulated Codex executable for launches.

## Emergency cancellation

A conversation-associated batch may be cancelled through the [Task Manager](runtime-emergency-abort.md)
with the exact set of explicitly authorized primary projects (repeatable
`--batch-project`). The durable marker closes admission and resumption. Status
distinguishes completed attempts, cancelled tasks and attempts whose termination
remains unknown.


## Execution timestamps

The batch supervisor records the latest actual execution in a private,
versioned `execution.json` in the batch directory. Before scheduling work,
atomically publish the start time and clear any prior finish time. If this
publication fails, do not start a new execution. After the scheduler returns,
including a nonzero result, atomically record the actual finish time. A crash
or exception before that publication leaves the finish time unknown. Report
a failed finish publication without replacing the scheduler exit code. This
record is read-only presentation evidence, not a task receipt or a DAG
decision. Existing batches without it remain valid; no dates are backfilled.
