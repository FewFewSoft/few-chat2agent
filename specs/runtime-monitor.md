# Read-only task monitor

`few-chat2agent monitor` opens a local terminal UI. It requests read-only
snapshots from the bound control plane. It has no independent task state,
write authorization, cancellation or opt-in dependency. Closing it only closes
the view.

The command requires an interactive terminal. Refresh about once per second
and show keyboard actions in a fixed reverse-video footer spanning the full
terminal width in both views, including any wrapped footer rows. In the monitor,
keep the title, quota, warnings, ACTIVE heading, active work and RECENT
COMPLETIONS heading vertically fixed. Only the history rows scroll vertically
(Up/Down, PgUp/PgDn). One shared horizontal offset (Left/Right, four terminal
columns per press) applies to active task/batch content rows and history rows,
not the title, quota, warnings, section headings or footer. Compute horizontal
overflow from both active and recent content; preserve full row text before
viewport clipping. Use all available history height; clamp both offsets to
the current viewport and content bounds after refresh or resize. Show a resize
hint if fixed content leaves no history space.
Show only applicable navigation, in this order: `←/→/↑/↓ Scroll` when both
axes overflow, the relevant arrows for one axis, and `PgUp/PgDn Page` only
when vertical scrolling is available. Append `R Redraw | P Prompt | Q Quit`
in that exact order. The prompt view wraps to the available width and supports
vertical navigation only if its wrapped content overflows. Its footer uses
the same conditional vertical navigation prefix followed by
`R Redraw | Esc/P Monitor | C Copy | Q Quit`. Hide navigation hints when
the respective view does not overflow; do not remove keyboard functionality
needed on small terminals.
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

## Terminal title contract

Read the global configuration's `monitor.title` once at monitor startup.
The four strict boolean options `enabled`, `completions`, `working` and
`quota` independently default to true. Missing nested keys use defaults;
invalid types and unknown keys are rejected by the normal configuration loader.
These are client presentation preferences, not frozen execution/recovery
settings. Never modify the configuration automatically or add a CLI switch.

The title consists solely of enabled, available segments in this order, joined
by one ASCII space, without leading/trailing whitespace:

- `🔔N` for a strictly positive unread completion count; absent at zero.
- `🤖N` for the same verified active count as the monitor, or `🤖?` if unavailable.
  Batch summaries add no workers.
- The available quota segments, 5-hour `🕒82%` first and weekly `📅98%` second,
  independently omitted when unavailable; retain last-known percentages.
  Engine-specific quota segments continue to follow the normalized quota view.

Exact examples: `🤖1 📅96%`, `🔔3 🤖2 📅94%`, `🔔1 🤖0`,
`🤖?`. No time, clock placeholder, desktop icon, separator or additional label.
If disabled or no segment is visible, preserve/restore the original title;
never write an empty title. The monitor body is unaffected by any option.
Update only when the text changes and restore the original title on exit
where supported. Title operations are best-effort.

Request terminal focus reporting only when enabled and completions is true;
disable it on exit if requested. No focus reporting or title OSC/save/restore
sequences when enabled is false. Clipboard OSC 52 and prompt interaction
remain available independently. When completions is false, no unread tracking
or focus reporting; other segments remain independently configurable.

Only a confirmed focus-loss report arms the initially zero, ephemeral unread
count. Count every newly observed confirmed standalone task/manual notice or
settled batch with a real completion timestamp strictly after that first loss.
All outcomes qualify. Never count intermediate batch children, active rows,
unknown completion times, legacy update times or historical completions.
Count distinct completion occurrences, including separate rows sharing a
timestamp and indistinguishable projected rows with multiplicity. Deduplicate
across repeated snapshots, reorderings, missing/temporarily unavailable data
and refreshes. Do not lose or increment the accumulated count on repeated
focus-loss reports. Reset the count and tracking on confirmed focus gain;
a new loss starts a new interval. Never infer focus loss at startup or from
absent reports. Count only observed authoritative completions, not inferred
events missed outside the visible history window; no replay, durable state,
new persistent events, polling endpoint or server-side counter. Preserve the
existing API projection contract where possible. Terminals without focus
reporting continue to show the other enabled segments.

When a verified quota snapshot is available, show a cyan CODEX USAGE section
before active work. Use the same quota formatting,
window labels, remaining percentages and reset countdowns as broadcast
reminders. The snapshot heading is exactly `⏳ Usage snapshot: 17m ago` (example):
one space after the hourglass and colon, relative age with only its largest
nonzero unit, truncated without rounding (`0s` for zero), no local timestamp,
freshness/status suffix or additional marker. Preserve two-unit duration
formatting for reset countdowns and broadcast reminders.
Use the identical template for fresh, stale and expired snapshots; retain the
internal status and all existing broadcast reminder semantics. Unlike broadcasts, retain the last known
percentages for stale or expired snapshots. For an elapsed reset show that it has elapsed, not an estimated
current percentage or a negative countdown. Read only the existing atomically
published quota cache for the effective Codex home. No session scan, collection,
cache mutation, network access or new lock; hide the section if metrics are
unavailable. Revalidate on each refresh.
Display active work and recent completions, each combining standalone tasks
(including manual/inline work) and batches.
For project path display only, replace the current user's home directory
prefix at a complete path-component boundary with `~/` in both sections,
for standalone tasks and each project in a batch inventory. The home
directory itself is `~`. Preserve outside-home paths, relative labels,
prompt text and canonical API/persisted paths unchanged. Do not resolve
symbolic links or shorten other users' home directories. Use icons and status
colors where supported, with a monochrome fallback. Do not duplicate the
title counter in the ACTIVE heading. Display real local completion date and
time when available, without relative completion age for tasks or batches.
Use uppercase textual outcome labels and existing status colors for batches
and standalone tasks alike (including SUCCEEDED and FAILED).
Display history columns in this order: local completion timestamp, existing
type icon and mode, final outcome, acceptance ratio, elapsed duration, and
project inventory. The ratio is `✅ a/b` when all tasks are functionally accepted
and `❌ a/b` otherwise; count only SUCCEEDED and WARNING in the numerator and all
manifest tasks in the denominator. A standalone task uses the same rule with
a denominator of one. Do not equate terminal state with functional acceptance.
Preserve unknown evidence and never invent an acceptance result.
Prefix final durations with `⌛ `; use the actual completion timestamp minus
the start timestamp, with the original committed submission timestamp as
the origin for a batch. Do not fabricate missing historical timestamps or
durations. Use the existing shared duration formatter: up to two largest
nonzero units, truncated without rounding, natural spacing, and `0s` for zero.
Size history columns to their actual content using terminal cell widths.
Keep one row per completion (plus existing unconfirmed evidence notes),
accessible by horizontal scrolling, and all eligible history without a
fixed row-count cap.

### Work row display

Do not show task prompts, notice labels or prompt-unavailable placeholders in
ACTIVE or RECENT COMPLETIONS, for standalone tasks or batches. Do not display batch identifiers or introduce short descriptions.
Keep one row per active standalone task and two rows per active batch
(heading and progress). Show `⏳ Started 12m ago` (example) on the standalone
row or after the batch progress counters. Use the actual standalone start
timestamp or the batch's original committed submitted event, including
scheduler waiting time. Show one largest nonzero unit without rounding
(`0s` for zero); use the existing shared duration formatter. If the origin
is unavailable, omit the age instead of substituting the current time.
Keep completion rows and their existing evidence notes. Preserve the full
project inventory, horizontal scrolling, status, quota, ordering, counts and
the separate P refresh-prompt view. Stored prompts and notification/broadcast
labels are unchanged.

Show manual/inline work only as individual task rows. Do not infer global
ChatGPT activity, idleness or the conversation's inline notification setting.

The service projects committed tasks, batches and notices through
`GET /v1/monitor` as `few-chat2agent.monitor` v2. Retain the existing optional prompt fields
in the API projection; the local monitor does not render them. Do not change
admission, frozen manifests, persisted history, database schema or
task/notification contracts. A failed request or incompatible
snapshot yields an unavailable view without a file fallback. Derive selected
prompts from the committed frozen manifest and task identity/order in the same
snapshot as status. Do not scan other provider sessions, expose credentials, conversation or
registry tokens, or fetch missing prompt material. Respect the existing
bounded transport contract: do not make an otherwise valid monitor snapshot
unavailable because optional full-prompt payloads exceed its response budget.
If necessary, provide an explicit per-row unavailable indication rather
than silently shortening a prompt or raising an unbounded response. No new
persistent state or background collection.
The 24-hour window limits visibility. It does not expire records. Manual
notices without completion leave the active view after 24 hours. An
unverified unfinished agent notice appears as unknown. Batch children
contribute to their batch summary without separate task rows.

For each active batch preserve the existing progress bar and replace the
triplet with `🔄 1 ✅ 2 🕒 2` (example): running tasks, confirmed terminal tasks
(including aborted, blocked and skipped), and pending tasks. Always display
these three counters, including zero. Separate each counter and history ratio
emoji from its value with one ASCII space; keep the terminal title unchanged.
Show `❓ N` only for a positive number of
unknown tasks. Derive counts from authoritative projected task states, not
by assuming all non-running, non-terminal tasks are pending. Retain the total
internally for the progress bar, but do not display a redundant total.
Pending and unknown rows do not count as done. Do not display
a global result while execution is active, a worker is running or
supervisor activity cannot be verified. Use service evidence. A pending batch remains under scheduler control and has no final status.
Use the service projection for result precedence.
Recent settled batches and standalone completions share the 24-hour display
window. Use the persisted completion time. Unfinished batches remain visible
without a final result. The title and read-only status share the snapshot's
active count. Count each verified running worker once, including quota waits,
each verified unfinished provider notice and each visible unfinished manual
notice. A missing functional receipt does not establish activity. Pending,
terminal and unknown rows contribute zero, including prior-boot executions
and unverified provider notices. Keep unknown executions protected and report
unconfirmed evidence. Invalid batch evidence makes the count unavailable.
The monitor never acknowledges,
prunes or repairs records.

The service reads the task and batch projection in one short transaction.
Live process observations can change after the snapshot. Report unavailable
evidence rather than interpreting it as an idle worker or successful result.
Keep notification and broadcast previews bounded. Do not
expose conversation or registry tokens. The monitor does not alter
notification settings; visual broadcasts and the terminal bell are separate
runtime preferences.
