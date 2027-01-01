## Task runner and notifications

```bash
few-chat2agent run /absolute/project --task-file /absolute/task.txt
few-chat2agent run /absolute/project --task "Read AGENTS.md and run the relevant checks."
token=$(few-chat2agent manual start project 'Requested manual work')
# Perform the requested work and capture its status immediately.
result=$?
few-chat2agent manual end "$token" "$result"
# Alternatively, explicitly report a completed manual task with nonfatal issues:
# few-chat2agent manual end "$token" "$result" --outcome warning
few-chat2agent manual status
```

The runner passes task instructions on stdin, loads NVM if present and uses the
configured Codex permissions. The client reports `FEW_CHAT2AGENT_EXIT_CODE=N` when a
started task finishes. For inline instructions use `--task`. For files, use
`--task-file FILE`. Relative file
paths resolve from the caller's directory. Both runner examples use only
the primary project. For an external dependency, place `--repo-ro NAME`
or `--repo-rw NAME` before the prompt source. See the
[handoff contract](runtime-handoff.md#delegate-implementation-or-substantial-project-work-to-codex).

The service owns lifecycle state in SQLite. Random tokens identify manual
and standalone agent notices. Managed work uses submission and attempt IDs.
Delivery follows commit. Concurrent deliveries can arrive out of order.
Keep slow quota reads and terminal writes outside
transactions. Counts include
both manual and Codex tasks and always show
zero, with the count immediately before the status emoji:

```text
[12:00:00] 🤖 1 🚀 START Manual [project] — Requested manual work
[12:00:42] 🤖 0 ✅ END Manual [project] duration: 42s
```

Manual tracking of direct chatbot work is opt-in through
[INLINE_NOTIFICATIONS](../convention/opt-ins/INLINE_NOTIFICATIONS.md), inactive
by default. This is a conversational policy, not a change to the CLI or runtime
notifications for managed tasks.

Manual notices use `Manual`. START writes its notice to stderr and only the token
to stdout; END writes a plain notice to stdout. When visual broadcasts are enabled, sanitized, bounded notices also
go to same-user PTYs with owner checks, no symlink following, color and a
configurable completion bell (ASCII BEL, \a).

`notifications.bell` selects when the terminal rings, independently
of visible notices:

- `all`: standalone, inline/manual and individual batch task completions.
- `final`: standalone and inline/manual completions, plus
  one bell when the batch scheduler returns, including a failed or cancelled
  run. Individual batch task completions do not ring.
- `none` (default when absent): no completion bells.

START, WAIT, RESUME and unconfirmed-termination UNKNOWN task notices remain
silent. Batch status,
admission refusal and a resume that schedules no work do not ring. Batch
completion is a bare BEL on the same terminal channel, not an extra task
notice or a change to the registry, result or exit status. The selected policy
is frozen with the batch settings.

`notifications.broadcast.enabled` (boolean, default false) controls the visual copy
to same-user terminals. When false, command output and registry transitions
remain unchanged, and the configured bell is still sent as a bare BEL when
applicable. The batch freezes this setting at launch as well.
The task monitor is the default observation channel. Broadcasts and bells
are independent opt-ins; command feedback and quota collection remain active.
Keep tokens to finish tasks across remote sessions. Duplicate/unknown END returns
3 without removing another task; invalid input or registry failures return 2.
Failed state writes preserve tasks for retry. Same-user processes are trusted.

Manual END accepts an optional final pair `--outcome warning` only. It
explicitly categorizes a completed manual task with known nonfatal findings
as `⚠️ WARN` instead of END or ERROR. Preserve the actual integer exit
code (0..255) without displaying it in the warning notice, and deliver the
notice through the same terminal notification path with yellow color and the
configured completion bell policy.
The helper exit status describes successful reporting, not the task outcome.
Without the option retain the existing mapping (zero END, nonzero ERROR).
Reject invalid or repeated options and nonmanual/managed task tokens before
changing registry state or notifying. No warning override for unknown
termination, cancellation, or Codex notifications, no change to receipt,
batch, retry, admission, or process exit semantics. Do not infer warning
from numeric exit codes; the caller must select it explicitly.

For managed batch tasks, the public manual override is never accepted. The
runner may derive a yellow ⚠️ WARN notice from a validated
`few-chat2agent.functional-result` WARNING or PARTIAL with native code 0,
confirmed session, successful capture and no cancellation or uncertainty.
Synthetic null uses the same managed lifecycle with its own label and
[sessionless evidence policy](integration-engines.md).
Other insufficient functional results, including missing or invalid functional
declarations on confirmed termination, receive the red ❌ ERROR marker even
when the real native code is zero; a confirmed success retains green ✅ END.
UNKNOWN is reserved for unconfirmed technical termination (silent notice).
On a verified same-worker boot transition, close unfinished notices associated
with the previous boot as ABORTED without a fabricated exit code, clear them
from active counts and retain recorded history according to its retention
policy. New manual notices record the current boot even without a PID. Do not
emit historical completion broadcasts or bells during startup reconciliation.
Notifications omit numeric exit codes for all completion statuses.
PARTIAL remains insufficient for dependency admission; only the notification
severity changes. The configured completion bell policy applies to warning
as well. Preserve
the raw exit code in result evidence and preserve existing metadata/quota
reminders. Notification is best effort; batch receipt
and coordination evidence, not the marker or terminal delivery, determine
admissibility. See the [batch contract](runtime-batch-execution.md).
Read-only status uses the [monitor snapshot](runtime-monitor.md) and its
active count. Each unfinished
standalone row shows local start time, mode (`Codex` or `ChatGPT`), project
and a bounded label. Unfinished batches appear as separate summary lines.
Manual notices leave the active view after 24 hours. A valid END can still
close an open notice. The monitor displays recent completions for 24 hours.
History retention follows the control-plane policy. Uncertain executions
retain their protections. Delivery is best effort.

Managed START notices use a bounded prompt preview. The full prompt remains
in the frozen submission. The compatibility setting
`notifications.broadcast.show_full_prompt` does not expand managed START
notices. Avoid secrets in task prompts.

Managed notices identify the direct submission or batch attempt. Standalone
agent notices show the first 12 hexadecimal characters of the notice token.
A standalone START with a requested session includes its UUID. Standalone
completion can include duration and metadata fields such as tokens and
session. Managed completion uses the committed attempt state. Inspect the
service result for native exit codes, model evidence and session identity.
The runner uses structured Codex execution with `--json` and streams completed agent messages and
errors. Capture failures are reported separately and preserve the Codex exit
status. Managed admission requires `agents.codex.capture_metadata`. Standalone metadata can include the token total from the completed turn
(input and output, including cached input once) and the captured session.
The detailed execution evidence contains model provenance. A first-turn
observation never proves an unobserved resumed turn. Failed or interrupted
runs can have partial metadata.

Collect quota display evidence at managed completion and standalone agent END independently of the display preference. The monitor reads the available cache without collecting; its independent client presentation preferences are defined in [runtime-monitor.md](runtime-monitor.md). When `notifications.broadcast.show_quota` is true (default), append a quota reminder to completion notices; false suppresses only the reminder. The reminder shows the age of the newest trustworthy
snapshot found, for example `Usage snapshot: 2m ago`. Snapshots at least
15 minutes old are marked stale. A snapshot is marked expired as soon as any of its documented windows has reset.
Stale and expired reminders show only age and status, never old percentages.
Fresh reminders show remaining percentages and reset countdowns for each
documented window. Identify windows by `window_minutes`, with labels for 5h
(300) and weekly (10080), or the actual duration for other valid windows.
One or more windows are allowed, independent of subscription name or
primary/secondary ordering. Never invent absent windows, percentages or resets.
All human-readable durations use the two largest nonzero units d/h/m/s
(e.g. `3d 12h`, `2h 15m`, `45m 10s`), with `0s` for zero.
If no reliable compatible snapshot exists, display `Codex usage: unavailable`.

Lookup checks bounded tails of local session logs in `$CODEX_HOME/sessions/`
(default `~/.codex/sessions/`), favoring recent directories and recently
written files. It checks at most 24 directories, 1,024 directory entries,
and 24 file tails of up to 256 KiB each, with a one-second scan budget.
Accept complete structured token-count records with nonfuture timestamps,
strict numeric types, valid percentages and resets within each window.
Reject contradictory duplicate windows. A held-over snapshot is revalidated
every time it is displayed.

The service stores one versioned display cache entry per engine and recorded
Codex home. Ignore obsolete or invalid records without migration. Retain
observed plan and freshness. A detected incompatible plan change invalidates
older percentages even if the newer event contains no usable windows.
Commit cache updates separately from task transitions. Bounded
lookup can miss older snapshots or evidence outside the scan budget.
Lookup and cache failures are best effort and do not change task tracking
or notification delivery. This display cache never authorizes recovery.

Quota waiting writes WAIT and RESUME to the execution log. See
[handoff](runtime-handoff.md#automatic-quota-recovery) for timing and
cancellation.

## Live inspection

The service writes execution output to private logs. The waiting CLI reads
output via the API. The monitor presents status independently. The
`orchestration.live_inspect` setting remains accepted for configuration
compatibility. Service dispatch does not create tmux sessions.
