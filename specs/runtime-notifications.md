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

The runner reads task instructions through stdin, loads NVM if present, uses the
configured Codex permissions, and reports `FEW_CHAT2AGENT_EXIT_CODE=N` when a
started task finishes. For inline instructions use `--task`. For files, use
`--task-file FILE`. Relative file
paths resolve from the caller's directory. Both runner examples use only
the primary project. For an external dependency, place `--repo-ro NAME`
or `--repo-rw NAME` before the prompt source. See the
[handoff contract](runtime-handoff.md#delegate-implementation-or-substantial-project-work-to-codex).

All launchers for the bound checkout share a private registry at
`data/tasks/` (Bash, Python 3.11 or newer, and Linux `/proc` required).
Random tokens identify tasks; `flock` and atomic replacement protect updates.
The registry lock commits state transitions and assigns delivery order. A
separate delivery lock serializes notifications after release of the registry
lock, including potentially slow quota reads and terminal writes. Counts include
both manual and Codex tasks and always show
zero, with the count immediately before the status emoji:

```text
[12:00:00] 🤖 3 🚀 START Codex [project] task preview | task: 8e5940bf314a
[12:00:42] 🤖 2 ✅ END Codex [project] duration: 42s | task: 8e5940bf314a | model: gpt-5.4 | tokens: 1,025 | session: 01234567-89ab-4def-8123-0123456789ab
[12:00:44] 🤖 1 ❌ ERROR Codex [project] duration: 18s | task: f260a31cd2b4
[12:01:35] 🤖 0 ✅ END Codex [project] duration: 1m 35s | task: 50d6f124a3e7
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
Other insufficient functional results, including missing or invalid functional
declarations on confirmed termination, receive the red ❌ ERROR marker even
when the real native code is zero; a confirmed success retains green ✅ END.
UNKNOWN is reserved for unconfirmed technical termination (silent notice).
For a non-success functional outcome with native code 0, display the outcome.
Notifications omit numeric exit codes for all completion statuses.
PARTIAL remains insufficient for dependency admission; only the notification
severity changes. The configured completion bell policy applies to warning
as well. Preserve
the raw exit code in result evidence and preserve existing metadata/quota
reminders. Notification is best effort; batch receipt
and coordination evidence, not the marker or terminal delivery, determine
admissibility. See the [batch contract](runtime-batch-execution.md).
Malformed registry entries reject a transition before any state write or notice;
project names and labels are sanitized again when read. Do not edit registry files
to adjust the count: it is derived from task identities, never stored separately.

Read-only `status` shows the active task count without revealing tokens. Each active task uses two lines:
`YYYY-MM-DD HH:MM Codex [project]` or `YYYY-MM-DD HH:MM Manual [project]` in local
time, followed by its label indented by two spaces. The label uses up to 120
characters with `...` appended when truncated. Status uses the same label
whether or not full START prompts are enabled. Dead Codex runners are
recognized by PID, process start identity and boot ID; manual tasks expire after
24 hours. Confirmed completions (including standalone and manual tasks)
remain in the same registry for 24 hours with finish time, actual exit code
and presentation outcome; they never count as active. Expired completed,
manual and ordinary stale records are excluded and pruned on the next
successful transition. Managed executions whose termination is uncertain
remain nonterminal, count as unresolved and are not age-pruned; their fences
remain intact. A valid END can still finish a stale entry before pruning.
Keep manual work within 24 hours and do not
remove registry files while tasks run. Crashes after an atomic state commit may
lose a notification, and SIGKILL can prevent the supervisor from sending END. Terminal
delivery is best effort; use task output and confirmed functional evidence to assess success. An uncertain managed termination emits UNKNOWN instead of END or ERROR.

With `notifications.broadcast.show_full_prompt` enabled (the default), START shows
only the START header on the first line and the full task prompt below it in
the SSH terminal. The prompt keeps its line breaks and backslashes and is
written as plain text. The registry stores only the bounded label. When disabled, START shows the single-line preview of up to 120 characters, with `...` when truncated. Full prompts can contain sensitive text; do not include secrets in tasks.

Codex START, END and ERROR summaries show `task:` followed by the first 12
hexadecimal characters of the registry token, or the full task ID for scoped Task Manager launches. Confirmed terminal task outcomes remain available for up to 24 hours. A START with `--resume` ends
with `resume:` and the requested UUID. Codex END and ERROR summaries show the
duration, the task identifier, and any available `model:`, `tokens:` and
`session:` fields, in that order, with ` | ` between fields. The `session:`
field comes from the session reported by Codex. By default
the runner uses `codex exec --json` when supported and streams completed agent messages and
errors. Capture failures are reported separately and preserve the Codex exit
status. Set `agents.codex.capture_metadata` to false to disable capture and use the
usual Codex tool and progress display. The token count
adds input and output from the completed turn, with cached input already
included. Notifications show one concise model field, for example
`model: gpt-6.2-sol (medium)`. Display configured model and effort when
explicitly selected (including application defaults); for a null setting,
show matching observed information if available, otherwise `native default`
for the model and omit unknown effort. Mark observed native model as
`(native)` when no effort is available, or include the native indication
alongside its effort when available. Keep a concise warning that native defaults
may change and affect quotas when settings delegate to the native client.
Do not display configured/observed/source debug fields or duplicate the
model field. No special divergence warning. Preserve the existing full
prompt display preference, other notification fields, outcomes, and detailed
configured/observed records with provenance internally; see
[model catalog](integration-models.md). A first-turn observation never proves
an unobserved resumed turn. Failed or interrupted runs can have partial metadata.

Collect quota evidence on every confirmed Codex task completion, independently of notification delivery or preferences. The monitor has no configuration section and reads the available cache without collecting. When `notifications.broadcast.show_quota` is true (default), append a quota reminder to Codex completion notices on stdout and the same terminals; false suppresses only the reminder. The reminder shows the age of the newest trustworthy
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

The private task registry keeps one atomically replaced, versioned cache
entry scoped to the recorded Codex home. Only the current versioned format is read; obsolete cache records are ignored without migration or fabricated values. The cache retains observed plan and freshness;
a detected incompatible plan change invalidates older percentages even if
the newer event contains no usable windows. Cache lookup and writes use a dedicated quota cache lock after the registry lock is released; malformed or unsafe cache files are ignored. Bounded
lookup can miss older snapshots or evidence outside the scan budget.
Lookup and cache failures are best effort and do not change task tracking
or notification delivery. This display cache never authorizes recovery.

Quota waiting uses initial and periodic WAIT broadcasts and RESUME on the
existing notification channel. The adaptive cadence, exact evidence, and
cancellation policy are specified in [handoff](runtime-handoff.md#automatic-quota-recovery).
Tests use private callbacks, state and terminal namespaces as described in
[testing](development-testing.md).

## Live inspection

With `orchestration.live_inspect` true (default), each runner launches Codex in a
dedicated tmux session and prints `FEW_CHAT2AGENT_TMUX_SESSION` and a
`tmux -S … attach -r -t …` command on stdout. Run that command on the same
host as the runner. Print concise human-facing detach instructions (Ctrl+B,
then D); detaching does not stop the coding task. Use tmux copy mode for
recent scrollback. The pane
displays Codex stderr and, in JSON mode, agent messages, errors, and tool
command and output events. The runner still reports START and END, the
Codex exit code, and the Codex session UUID when captured. Use that UUID
for `--resume`.

The session uses tmux's default bounded scrollback and closes when the
mission ends. The runner cleans up the dedicated server and temporary
files on exit, including on handled signals. The pane has no interactive
shell after Codex completes. tmux must be installed for this opt-in mode.
