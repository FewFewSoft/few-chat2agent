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
remain visible in direct task status for 24 hours. Batch retention follows
[history policy](core-control-plane.md#history-and-retention). Batch cancellation remains
durable in SQLite. The supervisor reports evidence and the service commits
terminal state before emitting the single END through the existing channel.
A crash between commitment and notification can prevent delivery.

## Admission and termination

The service serializes durable cancellation with admission and final launch
authorization for workers, probes, executions and automatic resumptions.
If launch has already won the race, the supervisor cancels the admitted execution.
A batch request closes
subsequent admission and prevents batch resumption. An accepted wait cancellation prevents continuation. After the claim,
cancel-quota-wait returns 3. Scoped abort still applies and can prevent
launch until the final gate admits the process.

The supervisor targets its execution tree, including descendants adopted by the
Linux subreaper. It uses procfs to verify ancestry and identity, then pidfds to
avoid signalling a recycled PID. It remains outside the target, as does the
output capture process. Launch sessions are isolated. Observations are repeated
to cover concurrent forks, and final subreaper verification determines fence
removal. Any uncertain quiescence leaves the fence in place and produces
`unknown` when the supervisor can publish the result.

Uncertain termination remains nonterminal. The service retains the attempt without
a completion time, exposes `unknown` and preserves durable protection. Finalization
is committed only after proof of quiescence. A verified new boot on the same
commissioned local worker provides proof of termination for prior-boot local
processes, not functional success; reconcile as ABORTED according to
[the control plane](core-control-plane.md). See [notifications](runtime-notifications.md).

After observing the request, the supervisor sends SIGINT, then SIGTERM after
`cancellation.sigint_timeout_seconds` (10 seconds by default), then SIGKILL after
`cancellation.sigterm_timeout_seconds` (5 seconds by default). Both delays are
finite nonnegative numbers. As soon as completion is observed, escalation stops.
The default 15 seconds represent the delay before SIGKILL for observed remnants.
Detection, capture, final verification and publication take additional time.
A process blocked in the kernel can persist after SIGKILL. The mechanism requires
Linux with procfs and pidfd support in the kernel and Python.
