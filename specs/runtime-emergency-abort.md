# Emergency cancellation
The Task Manager cancels an identified task or batch. `!abort` directly
authorizes this action without further confirmation; select only when ambiguous.
Scope is the conversation and explicitly authorized projects; never signal
arbitrary processes. Persist cancellation before signals and synchronize with
admission and recovery. Preserve partial changes, prohibit automatic resumption
after voluntary cancellation and prevent new admissions of a cancelled batch.
Only confirmed termination permits resource release.

## Task Manager interface

The sole public interface is `few-chat2agent tasks`. The client uses the same
random `FEW_CHAT2AGENT_CONVERSATION` value for launch and control. This value is
a 32-character lowercase hexadecimal string, distinct for every conversation.
It binds the scope between cooperating tools running under the same UID.
Commands accept a canonical project and a full task or batch ID.

```text
few-chat2agent tasks PROJECT list
few-chat2agent tasks PROJECT status task TASK_ID
few-chat2agent tasks PROJECT abort task TASK_ID
few-chat2agent tasks PROJECT status batch BATCH_ID [--batch-project PROJECT ...]
few-chat2agent tasks PROJECT abort batch BATCH_ID [--batch-project PROJECT ...]
```

`list` returns direct tasks in scope. The client retains batch identifiers
announced at launch. Batch workers use the batch ID for cancellation.
Batch status or cancellation requires an exact match of the original conversation
and the set of primary projects. Supply each additional primary project explicitly
with repeatable `--batch-project`; canonical paths and root identities are
rechecked. No implicit scope expansion. Runs without a conversation key and
manual tasks are outside this interface. The host client supplies any selection controls.

The request is idempotent and returns JSON state. A zero CLI exit code means
the operation succeeded. Check the target state in JSON to distinguish a pending
request, completed execution and uncertain termination. Terminal task records
remain available for 24 hours, then may be purged. Batch markers remain in their
state directory. Task finalization remains the responsibility of the supervisor.
It commits terminal state before emitting the single END through the existing
channel. A crash between commitment and notification can prevent delivery.

## Admission and termination

The registry lock serializes the durable request and admission of workers,
Codex executions and automatic resumptions. If admission has already won the
race, the supervisor cancels the admitted execution. A batch request closes
subsequent admission and prevents batch resumption. A cancelled quota wait does
not launch Codex, even if resumption has already been claimed but its process
has not yet passed admission.

The supervisor targets its execution tree, including descendants adopted by the
Linux subreaper. It uses procfs to verify ancestry and identity, then pidfds to
avoid signalling a recycled PID. It remains outside the target, as does the
output capture process. Launch sessions are isolated. Observations are repeated
to cover concurrent forks, and final subreaper verification determines fence
removal. Any uncertain quiescence leaves the fence in place and produces
`unknown` when the supervisor can publish the result.

Uncertain termination remains nonterminal. The registry retains the entry without
a `finished` marker, exposes `unknown`, preserves durable protection and does not
purge the entry due to age. Finalization is committed only after proof of
quiescence. See [notifications](runtime-notifications.md).

After observing the request, the supervisor sends SIGINT, then SIGTERM after
`cancellation.sigint_timeout_seconds` (10 seconds by default), then SIGKILL after
`cancellation.sigterm_timeout_seconds` (5 seconds by default). Both delays are
finite nonnegative numbers. As soon as completion is observed, escalation stops.
The default 15 seconds represent the delay before SIGKILL for observed remnants.
Detection, capture, final verification and publication take additional time.
A process blocked in the kernel can persist after SIGKILL. The mechanism requires
Linux with procfs and pidfd support in the kernel and Python.
