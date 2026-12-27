# Read-only task monitor

`few-chat2agent monitor` opens a local terminal UI. It reads the bound
checkout's validated task registry and batch state. It has no daemon,
independent task state, write authorization, cancellation, network interface
or dependency on a conversational opt-in. Closing it only closes the view.

The command requires an interactive terminal. Refresh about once per second
and show keyboard actions in a fixed footer, including scrolling and quit.
R forces a full terminal repaint and fresh read in either view without changing
the selected view, scroll position or copy feedback; recover display corruption
from asynchronous broadcasts.
Use P to toggle a temporary view of the same active-conversation refresh
prompt and cyan banner as the SELFCARE completion notice, with a blank line
between heading and prompt. The SSH initialization reminder remains separate.
Esc returns to the monitor. Set curses ESCDELAY to 100 ms where supported;
keep the 150 ms continuation window for raw fragmented focus reports to
distinguish standalone Esc. Wrap for the available width without decorative
prefixes in the prompt text; preserve the monitor scroll position and continue
refreshing its snapshot and title while the prompt is open. C in the prompt
view requests a clipboard write using OSC 52 with the exact unwrapped UTF-8
prompt encoded in Base64, excluding the heading and decorative spacing. Never
read the clipboard or request a write automatically. On successful local
transmission show the optimistic feedback `✅ Copied` (green), or
`❌ Copy unavailable` (red) on write failure, one blank line below the prompt.
Keep the heading fixed and reserve the feedback line even while empty. The
terminal does not acknowledge clipboard acceptance; manual selection remains
available when OSC 52 is unsupported. Clear feedback after five seconds using
a monotonic timer, restart the delay for each copy attempt, and clear it
immediately when leaving the prompt view.
Set a compact terminal title, for example `✓08:32:45 ⚙︎2 ⚐7`, using the
same snapshot: latest confirmed completion time in local HH:MM:SS format or
`--:--:--` if unavailable, active work count, and completions within 24 hours
(all outcomes). Count each batch once; legacy batch update times
may determine eligibility but never supply a completion time. Update the
title only when it changes and restore the previous title on exit where
supported. Title operations are best-effort and must not affect the view.
Request terminal focus reporting while the view is open and disable it on
exit. Only a confirmed focus-loss report arms an ephemeral notice. Prefix a
confirmed completion time with `✓` (omit the symbol when no completion is known). A newly confirmed completion after that loss replaces
`✓` with `🔔︎` immediately before the time;
the next focus-gain report clears it. All outcomes qualify. Do not infer
focus loss from startup or absent reports, or use legacy update times as
completion evidence. No notification state is persisted or sent to the
engine. Terminals without reporting continue to show the ordinary title.
When a verified quota snapshot is available, show a cyan CODEX USAGE section
under the ChatGPT state and before active work. Use the same quota formatting,
window labels, remaining percentages, reset countdowns and freshness labels
as broadcast reminders, adding the local timestamp of the actual metrics
snapshot to the Usage snapshot line. Unlike broadcasts, retain the last known
percentages for stale or expired snapshots, explicitly identifying them as
historical. For an elapsed reset show that it has elapsed, not an estimated
current percentage or a negative countdown. Read only the existing atomically
published quota cache for the effective Codex home. No session scan, collection,
cache mutation, network access or new lock; hide the section if metrics are
unavailable. Revalidate on each refresh.
Display active work and recent completions, each combining standalone tasks
(including manual/inline work) and batches. Use icons and
status colors where supported, with a monochrome fallback. Display real local
completion date and time when available, with a relative age (e.g. `2m 15s ago`)
refreshed each second for both standalone tasks and batches. Preserve task
execution durations; never derive an age from an unverified completion time. Manual/inline activity reports ChatGPT working when a retained
unfinished manual record exists, otherwise idle, or unavailable on read
failure. Do not infer the conversation's inline notification setting.

The registry retains confirmed completions (including standalone/manual) with
finish time, technical exit code and presentation outcome for 24 hours.
History does not count as active and never admits, cancels or resumes a task.
Use existing scope and identity protections. Uncertain tasks are not treated
as finished or age-pruned. Batch children are associated with their batch
independently of conversation scope and are represented by batch state.

For each active batch display a bar and `[current/done/max]`: running workers,
confirmed terminal rows (including aborted, blocked and skipped), and total
manifest tasks. Pending and unknown rows do not count as done. Do not display
a global result while a supervisor lock is held, a worker is running, or
supervisor activity cannot be verified. Obtain lock evidence read-only, before
and after reading the batch report; do not acquire a lock. A pending batch
without live work may be resumable and does not have a final status. Use
existing batch result precedence when stabilized, not a second DAG scheduler.
Recent settled batches and standalone completions share the 24-hour display
window. Use the persisted execution finish time for settled batches; older
batches without it show an unknown date, using directory update time only for
ordering and eligibility. Durable batch receipts are not pruned by the monitor. Incompatible batch
versions are silently ignored by the monitor and excluded from active work and
completion counts; do not migrate or interpret their receipts.
Uncertain or unfinished batches remain visible independently of this window.
A settled UNKNOWN batch belongs to recent completions when its supervisor is
verified inactive and no workers are running; explicitly label its execution evidence as
unconfirmed, without treating it as a failure or a success. Preserve the
existing retention, counts, timestamp and outcome precedence.

A snapshot is a best-effort view with independently read registry and batch
records, not an atomic transaction across projects. Report unavailable
evidence rather than interpreting it as an idle worker or successful result.
Show bounded labels, not raw prompts, conversation or registry tokens.
The monitor does not alter notification settings; visual broadcasts and the
terminal bell are separate runtime preferences.
