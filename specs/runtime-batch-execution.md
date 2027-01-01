# Cooperative batch technical contract

BATCH executes a graph of tasks for a single Linux account. It requires
Python 3.11 or later and the Linux primitives of the direct runner. The Codex runner
passes prompts on stdin and uses its usual Codex configuration for transport,
authentication and permissions.

The service owns cooperative reservations. Workers verify their assigned scope
before execution. Coordination provides no isolation profile. Reject private
worker options on the public CLI. Retain independent
Bubblewrap isolation for automated tests.

The manifest requires `type: "few-chat2agent.batch-manifest"`, `version: 2`.
The service commits the typed manifest snapshot and graph in SQLite. Reject
incompatible formats (missing or erroneous type, unsupported version) with
an explicit diagnostic and exit code 2. Preserve existing records
and protections, without migration or deletion.

## Command interface

```text
few-chat2agent batch submit MANIFEST [--id ID]
few-chat2agent batch lookup ID
few-chat2agent batch run MANIFEST
few-chat2agent batch status ID
few-chat2agent batch review ID
few-chat2agent batch resume ID --retry-failed --project PROJECT [--project ROOT ...] [--accept-partial TASK_ID ...] [--resolved-blocked TASK_ID ...]
```

The public CLI loads the common environment including NVM if present and
preserves the calling directory, without a public shell adapter.

- `submit` commits the same admission as `run` and returns the ID without
  waiting. An identical request with the same ID is idempotent. A different
  request with that ID conflicts. `lookup` retrieves the submission receipt.
- `run` validates and snapshots the manifest, acquires the reservation, publishes
  initial state before returning the ID. The client writes `BATCH_ID=<id>` on stdout. This
  identifier consists of 32 lowercase hexadecimal characters. The client waits and reads output through the service.
- `status` requests a read-only service projection. On success stdout contains
  a JSON object and exit code is `0` regardless of batch outcome.
- `review` acknowledges a completed batch through `POST /v1/batches/{id}/review`.
  It returns a `few-chat2agent.batch-review` v1 JSON receipt with `batch_id`
  and `reviewed_at`. An unknown ID returns HTTP 404 and an unfinished batch
  returns 409. Repeating the command returns the original timestamp. Only
  explicit review starts the reviewed retention period.
- `resume` asks the service to verify stored evidence and reserve resources
  as for `run`. It continues the graph without resuming a Codex session.

| Code | Meaning |
| --- | --- |
| `0` | All tasks have confirmed functional success or nonblocking warning for `run` or `resume`, or `status` or `review` succeeded. |
| `2` | Argument, validation, state reading or other error handled by the CLI outside attempt publication. |
| `75` | `BUSY` at admission due to a conflict or bounded contention timeout. |
| `76` | `UNKNOWN` for interrupted result evidence or a barrier blocking admission. |
| `143` | Aborted batch or cancellation requested, subject to uncertainty precedence. |
| Receipt code or `1` | After admissible branches, the first insufficient outcome in manifest order determines the code, except when uncertainty or cancellation takes priority. An insufficient functional outcome with zero technical code returns `1`. Technical uncertainty returns `76`. |

Codes overlap. For example Codex may exit with `75` or `76` and produce a receipt
`kind: "codex"` with a `failed` result. Admission diagnostics and structured
results clarify context. Client loss alone does not cancel accepted work.

## Manifest and admission

The manifest is a regular UTF-8 file of at most 16 MiB. Its JSON object contains
`type: "few-chat2agent.batch-manifest"`, `version: 2`, a nonempty `tasks` array and
optional positive integer `max_parallel`, default 1. Each task contains `id`,
`project`, exactly one of `prompt` and `prompt_file`, and may define `depends_on`,
`repositories_ro`, `repositories_rw` and `write_scopes`. Batch and task engine
overrides follow the [engine contract](integration-engines.md). The `depends_on` list,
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
The experimental engine contract resolves task, batch and configured selections
in that order. The snapshot binds each task to its resolved engine. Workers
inherit one prepared environment, so mixed selections are rejected before
preparation. The v1 recovery record binds the host cap, capture policy and
explicit model options to the frozen settings.
All frozen settings must use the current configuration version and contain
every field. Snapshots using an older configuration version are incompatible
and reported as unavailable by the monitor. Status and resume reject them
without rewriting stored evidence.
The complete serialized snapshot is limited to 16 MiB. The runner verifies
bindings, modes and identities before each task execution. Resumption also checks
all resources before reopening a completed batch. Drift observed by a
supervisor after intent publication causes infrastructure failure before any
Codex launch for that task.

## Resources shared by launchers

The primary project is RW. Each selected name designates a directory directly
under the execution account's `HOME`. Its canonical path must remain strictly
inside that HOME. Mode comes from the task declaration. Empty selection reserves
only the primary project. Declarations designating the same canonical root more
than once, including the primary project, are rejected. An invalid name or
missing directory fails admission. Batch resources must remain outside control
plane storage and private runtime paths.

The service checks identity, overlap, cancellation, policy, capacity and
protection in one all-or-nothing admission transaction. Bound contention by
a monotonic 15-second deadline. Report resource or batch cap conflicts
immediately. RW excludes every other reservation of the resource. RO allows concurrent
cooperative readers. The service reserves the direct task set for its duration.
The batch reserves the union of its resources throughout execution, in the strongest
mode requested for each covered part. Service arbitration allows tasks with
compatible resources to execute in parallel.

Nested project and external repository roots within one reservation are rejected.
Concurrent overlapping tree reservations exclude each other, including when
lexically distinct paths share a Linux identity. Paths beneath another Git tree,
indirect Git metadata such as `.git` files of linked worktrees, subtree mounts on
the path and mount points within a resource are rejected. Mount changes, undeclared
Git redirections and root moves during execution are outside cooperative scope.
All participants must use the same service and shared view of mounts.
Unidentified protection blocks admission. An unknown attempt pauses
dispatch and new admission across the service.
The service commits a durable barrier per resource before probes and launch.
Compatible readers can share a resource. Each execution has its own barrier. An abandoned, unreadable or invalid barrier causes
subsequent admissions on affected roots to be refused. Codex success alone never
clears a barrier. The runner requires proof that descendants have terminated.
The supervisor acts as Linux subreaper and the kernel's `ECHILD`
establishes descendant termination. A verified new Linux boot of the same
commissioned local worker proves prior-boot local processes cannot survive.
Follow the atomic boot reconciliation contract in core-control-plane.md:
terminal ABORTED for interrupted execution and unfinished batch work, release
only proven obsolete protection, retain original evidence without inventing
receipts. A different boot ID without verified same-worker identity, or an
attempt lacking conclusive termination evidence within the same boot, remains
ambiguous and protected. Batches run in direct mode. RO is a cooperative convention.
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
parent. Conflicting tasks within a batch remain pending. An incompatible
reservation at admission produces `BUSY`.

State retains scopes and their identities with each task's resources. States must
follow the current format and required resource evidence; do not admit incomplete
obsolete state. Inconsistent scope declaration and resource capture cause state
rejection. Intents and receipts retain immutable identities per attempt.

## Scheduling and signals

The service selects ready tasks by manifest rank and skips tasks whose resources
are incompatible with an active task. A dependency must have a validated functional receipt with SUCCEEDED or WARNING
before its dependent task can be admitted; technical code zero alone, PARTIAL,
BLOCKED, FAILED, ABORTED, SKIPPED or UNKNOWN never releases a dependency. A
conclusive insufficient result blocks only its direct and transitive dependents;
independent admissible branches may continue under existing guards. Codex start times and
notification order can differ from admission order.

`orchestration.host_max_parallel` sets the shared cap for direct runner tasks,
including resume, and for batch tasks under the same UID and
coordination directory. It accepts a decimal integer from 1 to 999999999 and defaults
to 8. Manual tasks and launches outside the kit are excluded. Former application
variables no longer configure the cap. Incompatible active and requested values
yield `BUSY` with a capacity diagnostic.

The service checks capacity before dispatch. Direct and batch tasks remain pending
until capacity is available. Retain slots during automatic quota recovery
(see [handoff](runtime-handoff.md#automatic-quota-recovery)).
The batch also applies its `max_parallel` (default 1). Submission returns
the effective limit.

The shared cap requires one service per verified namespace. Coexistence of incompatible supervisors over shared resources is
forbidden; verify quiescence and preserve protections before any authorized switch.

Each admitted task starts a separate Python supervisor in its own process
group. The service commits intent and protection before external work. It
closes admissions on cancellation or technical uncertainty. Scoped cancellation
uses the service gate and signals verified supervisors. A disconnected client
does not own execution lifetime.

After service loss supervisors may continue. Reconcile attempts, process
identities and evidence before admitting conflicting work. Retain claims
through service restart until verified release. Missing receipts or uncertain
descendants require durable protection unless the verified same-worker boot
transition proves prior-boot termination. Pending work of an interrupted
prior-boot batch must not automatically resume. Never replay committed intent
blindly.

## Evidence, status and resumption

The service stores immutable batch inputs and attempt evidence in SQLite.
The execution directory holds logs, prompts and native capture files.
The scheduler checks the frozen resource structure, graph, settings,
bindings and claims before dispatch. The supervisor rechecks current
resource identities under the batch launch gate.
Private directories use mode `0700` and files `0600`, owned by the current UID.
Rank starts at 1. Bind intent and final technical receipt to attempt, task,
canonical project, backend and settings digest. Reject incompatible evidence
without mutation. Supervisors report through a restricted service interface.
Commit the full receipt only after the runner returns. Keep the functional
declaration separate from technical evidence. The result projection contains a
`result` object with `kind`, `exit_code`, `process_exit`, `signal`, `stage`,
`capture_failed`, `functional` and `model_settings` (configured/observed model and
effort settings with provenance when available). The functional field is null
without a confirmed declaration or contains `type: "few-chat2agent.functional-result"`,
`version: 2`, `outcome` and `summary`.
The control plane uses agent result submit as the functional declaration,
replacing native final-message capture. The private Unix socket is the trust
boundary. The service allocates a positive, strictly increasing execution_id
within each batch in the transaction committing launch intent or claiming a
quota continuation. Allocations survive interrupted launches and restart.
Each execution belongs to one attempt. A continuation retains that attempt
and session, records the initial quota receipt separately and needs a fresh
declaration. The CLI supplies FEW_CHAT2AGENT_BATCH_ID and
FEW_CHAT2AGENT_EXECUTION_ID from the worker environment as path parameters
to POST /v1/batches/{batch_id}/executions/{execution_id}/result. The body
remains the v2 declaration. The v2 result receipt echoes both IDs.
Reject obsolete executions even within the current attempt. A current
identical replay returns the same receipt, including after closure.
Reject conflicting replays. Only the latest task declaration is retained.
A submission alone never releases dependencies. Require matching execution,
technical receipt and any required session identity. Possible outcomes are `SUCCEEDED`, `WARNING`, `PARTIAL`,
`BLOCKED`, `FAILED`, `ABORTED` and `SKIPPED`.
UNKNOWN is reserved for technical uncertainty detected by orchestration; it is
not a valid agent declaration.
SUCCEEDED means all required acceptance criteria are satisfied without material
reservations. WARNING means all mandatory prerequisites and acceptance criteria
are satisfied, with explicitly described nonblocking findings; never use WARNING
to bypass an unmet required check, incomplete work, or an unknown outcome.
The summary reports work and checks (maximum 1000 UTF-8 bytes, bounded serialized
object). An admissible outcome requires a matching receipt with the frozen backend kind,
`exit_code: 0`, SUCCEEDED or WARNING and verified quiescence. Codex requires
a persisted confirmed session. Synthetic null requires absent native identity
and capture as defined in [engine independence](integration-engines.md).
A nonzero native code, capture failure or missing/mismatched identity cannot
be overridden by a WARNING declaration. Preserve the actual process exit code. The declaration
remains worker self-assessment without independent validation. A verified,
technically conclusive receipt with exit code zero but no valid
functional declaration or required confirmed session is FAILED (validation failure).
Preserve the native exit code and receipt. Unverifiable or inconsistent
technical evidence remains UNKNOWN and blocks admission and recovery.

Before launching the runner, the supervisor reports its batch, execution and attempt identities,
PID, Linux start ticks (field 22 of `/proc/<pid>/stat`) and boot identifier.
The service persists these bindings before launch. Missing evidence prevents
safe explicit resumption.

The service records provisional session identity from the initial native
stream and confirms it only after matching capture. The provisional identity
may appear as `provisional_session_id` on an ongoing or uncertain attempt.
Codex requires a confirmed session for functional confirmation.

`status` reads without mutation and returns `type: "few-chat2agent.batch-status"`,
`version: 2`, `batch_id`, `status`, `completed_at`, `reviewed_at` and `tasks` rows in manifest order, with `id`,
`project`, `depends_on` and `status`. Rows with intent or attempt evidence add
`attempt_id`, the latest `execution_id` and, when validated and available, `result` and `session_id`. When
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
attempt. With valid intent and absent receipt, `running` requires a verified
non-zombie worker with matching PID, start ticks and boot identifier.
A worker surviving the service remains visible. An unverifiable worker
appears `unknown`, even if a Codex process survived. The service reads committed evidence in one snapshot. A later update appears on the next read.
`running` status is for display only.

`resume` excludes concurrent execution of the same batch. It rejects all resumption
when an attempt is technically uncertain (76), cancelled or attempt evidence is
inconsistent with dependencies (76). Conclusive failure or absence of functional
declaration on a technically conclusive receipt blocks dependents and leaves
independent branches admissible. An outstanding intent appears pending until the worker starts or reconciliation
marks the outcome unknown. Confirmed SUCCEEDED and WARNING attempts are skipped.
The scheduler handles pending work automatically. Explicit recovery requires
`--retry-failed` and complete frozen settings. No terminal outcome or ambiguous attempt is automatically replayed.

### Explicit resumption after confirmed failure

`resume ID --retry-failed --project ROOT` authorizes a new attempt for confirmed
failures without recreating a manifest. Repeat `--project` for the exact set of
original roots (primary projects and external repositories); supply the original
conversation key. A functionally PARTIAL task requires `--accept-partial TASK_ID`,
a functionally BLOCKED task requires `--resolved-blocked TASK_ID`. Confirmations
are repeatable, targeted and valid only for tasks actually having that status.

In the service admission transaction recheck absence of active or uncertain workers,
historical evidence, current typed receipts, worker and session identities, dependencies,
frozen settings and coordination policy. Refuse any incompatible change, cancelled
batch, ambiguous history or unresolved persistent protection. Never import or invent
evidence. A new attempt receives a unique identifier suffixed `-rN` and immutable
recovery attestation binding the previous attempt and outcome. Retain all
previous receipts, intents and evidence. Preserve confirmed successes and warnings without retrying either, handle
transitive dependencies and continue admissible independent branches. Report
resumed, preserved or pending tasks. Frozen prompts and resources remain applicable;
inspect current state and partial effects before acting, without undoing changes
or blindly repeating work.

The two timestamps are Unix seconds or null. Reopening clears both in the
admission transaction. Retention uses current service policy and changes
to history settings alone do not invalidate recovery.

Explicit batch resumption may launch a new session; it is not implicit Codex session
resumption. Never substitute a new session for explicitly requested session resumption.
The only automatic quota resumption is described in [handoff](runtime-handoff.md#automatic-quota-recovery).
A voluntarily cancelled batch remains nonresumable; a new mission requires separate
authorization.

## Notifications and scope of guarantees

The service orders START after the committed transition. For a batch task,
report validated WARNING
and PARTIAL as ⚠️ WARN (yellow), SUCCEEDED as ✅ END (green), and other
insufficient functional results (including missing/invalid declarations on
confirmed termination) as ❌ ERROR (red), even when the real process exit is 0.
Only technically unconfirmed termination emits UNKNOWN. Completion notices omit numeric exit codes. PARTIAL continues to block dependent tasks; its notification is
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

The [scheduler tests](../tests/integration/test_scheduler.py) use a private service and a simulated Codex executable.

## Emergency cancellation

A conversation-associated batch may be cancelled through the [Task Manager](runtime-emergency-abort.md)
with the exact set of explicitly authorized primary projects (repeatable
`--batch-project`). The durable cancellation flag closes admission and resumption. Status
distinguishes completed attempts, cancelled tasks and attempts whose termination
remains unknown.


## Execution timestamps

The service stores batch start and completion times in SQLite. The first
dispatch sets the start time. Terminal settlement records completion in the
same transaction as the terminal state. An unfinished or uncertain batch
has no completion time. Explicit recovery clears completion and review
timestamps while preserving the original start and prior attempt evidence.
