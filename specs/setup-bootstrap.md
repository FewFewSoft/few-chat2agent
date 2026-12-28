## Getting started

1. **Prepare the Linux worker.** See [requirements](../README.md#requirements).
   Provide Bash, Git, uv and Python 3.11 or newer, NVM with a default Node.js
   and npm, authenticated Codex CLI, and any project-specific tools. The user
   connects Remote Desktop Commander on the chatbot side; the product manages
   the worker-side bridge through the existing explicit startup workflows.
   Respect the worker account and permission requirements.

2. **Clone this kit on the VM.** In that account's terminal, replace the placeholder
   with this repository's clone URL:

   ```bash
   git clone REPOSITORY_CLONE_URL ~/few-chat2agent
   ```

   Install the application explicitly from the clone using `uv tool install --editable .`
   from its root. Keep the checkout in place; ensure the uv tool executable directory
   is on your PATH. Development uses `uv sync --locked`.
   No implicit Python dependency installation is allowed during setup, status or execution.

3. **Prepare the reminder and bridge.** The reminder does not launch or download
   Desktop Commander. Preview the optional service and explicitly install either
   component when ready:

   ```bash
   few-chat2agent setup --preview
   few-chat2agent setup
   ```

   Plain `few-chat2agent setup` installs both hook and service after checking
   both profiles before mutation; the individual flags remain available.
   After successful prerequisite checks and before modifying the hook or
   service, commission the checkout's runtime ownership binding. First
   commissioning requires explicit interactive human confirmation; reuse
   the same valid binding without prompting, refuse ambiguous or conflicting
   state, and never commission during preview or requirements. Never
   start or enable the service automatically; report any partial failure.
   Plain `few-chat2agent` performs exactly `requirements all`; explicit
   `requirements hook`, `service`, `tools`, or `all` gives a read-only prerequisite report.
   Distinguish persistent-only and hook-only requirements from one-shot;
   no argument triggers only read-only verification. `--help` does not run checks. OK/KO rows for only the selected profile and a summary
   use bright green/red on a terminal and plain text when redirected. Show
   numerical summaries only on failure. Exit status is 0 when
   the selected profile passes, 1 for missing requirements, and 2 for invalid usage.
   Every profile checks Bash, uv and an available Python 3.11 or newer. The `hook`
   profile also checks Linux procfs. The `service` profile checks node/npm, the
   uv tool installation, and a reachable `systemctl --user` (persistent only).
   The user manager check covers systemctl availability. Do not separately check
   standard utilities such as dirname or a fixed Bash path. The bridge resolves
   Bash from PATH to an absolute executable path and reports a clear error if
   Bash is missing. The `tools` profile checks procfs, Git, and Codex CLI.
   Service/tools resolve the existing NVM environment through the application.
   Nothing is installed or downloaded. Setup runs its relevant profile before any
   mutation. With a supported Python interpreter, preview checks the service
   profile, renders the unit even when that profile fails, returns the check
   status, and writes no files. If the prepared environment is missing,
   instruct the human to run uv tool install --editable . from the checkout; do not create it automatically.

   Hook setup preserves existing `.bashrc` content and writes the managed
   block only when the resulting file differs. The hook runs on interactive Bash
   startup (including login shells whose profile sources `.bashrc`). If your login profile does not source
   `.bashrc`, arrange that yourself. No setup runs automatically from this kit.
   Every eligible interactive human SSH terminal displays the reminder. Use
   `few-chat2agent banner` to display it at any time, without consuming
   the automatic reminder. The displayed prompt uses this checkout's absolute path.
   Both manual and automatic banners use restrained ANSI color on a terminal;
   redirected output stays plain and the copy/paste instruction is unchanged.

   The hook invokes `few-chat2agent banner --hook`. The public banner command
   accepts only the optional `--hook` flag; the former remote-control command
   and its flags are not supported. Automatic display requires Python, a terminal,
   and readable Linux process
   ancestry. The hook stays silent if Python is missing. The ancestry check
   skips Codex and Desktop Commander by executable name and known interpreter script positions.
   SSH titles such as `sshd-session: codex@pts/1` and arbitrary argument text do
   not identify agents. SSH boundaries are verified through matching procfs `comm` and status `Name`,
   `PPid`, and `Uid`: session processes lead through a root session to a root
   `sshd` listener parented by PID 1. SSH processes need not expose `exe` or
   `cmdline`; every non-SSH descendant must expose both for agent inspection. Other unreadable
   ancestry fails closed. Renamed processes,
   unusual launchers, and detached ancestry can evade detection. This is a convenience
   heuristic, not a security boundary.

   Service setup recommends the native Desktop Commander default shell
   `/bin/sh` to preserve the toolchain PATH inherited from the bridge. Ask for
   explicit interactive confirmation `[Y/n]` (Enter accepts); decline, EOF,
   interruption and noninteractive setup do not change the setting. Do not
   prompt if already configured. On an existing valid native configuration,
   update only `defaultShell`, preserving other settings and permissions,
   using the native configuration lock and atomic replacement. If unavailable,
   corrupt, unsafe or concurrently locked, report and leave it alone. For a
   fresh native configuration, never create a partial JSON file: after consent
   give the managed service an initial `SHELL=/bin/sh` so Desktop Commander
   creates its full default configuration itself. The managed unit may retain
   this initial shell preference; uninstall recognizes either managed variant.
   Preview and hook-only setup do not change the native shell preference.
   Service setup compares the full unit content,
   backs up changed units to `.service.backup`, and runs user `daemon-reload`
   after a change or when a pending reload marker exists from an earlier
   installation attempt. Rerunning `--install-service` retries the reload
   without rewriting an unchanged unit or backup. The marker is removed after
   a successful reload. Setup never starts, stops, restarts, or enables the bridge. It
   renders the directly supervised v2 unit with NVM default selection and startup maintenance.
   Keep this checkout at its configured path; rerun setup after moving it. When
   ready, manually start the service with
   `systemctl --user start desktop-commander.service`, or restart an existing one
   with `systemctl --user restart desktop-commander.service`. Restart disconnects
   the current connection. Recommend persistent activation on user manager
   startup with `systemctl --user enable desktop-commander.service`; VM boot
   availability depends on your user-manager/login configuration. Successful
   setup groups remaining human actions under `ACTION REQUIRED`, with copyable
   commands and whitespace separating profiles and action groups. Keep success
   lines contiguous. Where enable and start/restart are both known to be needed,
   show two short instruction lines followed by one contiguous command block,
   enable first. Keep uncertain mutually exclusive start/restart alternatives
   separate and conditional so they are not blindly copied together. Use bounded read-only
   `systemctl --user is-active` and `is-enabled` queries after successful service
   installation: offer start for a confirmed inactive/failed service or restart
   for an active service, warning about disconnection. For uncertain states show
   conditional guidance; omit enable only when persistently enabled and otherwise
   recommend it when disabled or runtime-only, or conditionally if uncertain.
   Never mutate service state automatically. After successful interactive hook
   installation, display the same reminder banner as `banner`
   after the successful setup summary and before any `ACTION REQUIRED` block.
   Remaining human actions must be the final output. No reconnect instruction
   is required. Show only actions applicable to installed components;
   never show the success summary on preview, prerequisite failure or partial
   installation. Use bright green for completed operations, bright yellow for all
   human actions and confirmations, and bright red for failures. Apply ANSI only
   to terminal streams; keep redirected output plain and labels readable.
   ExecStartPre updates a single local npm installation to @latest noninteractively (300s timeout); ExecStart launches it directly, with an optional 45s readiness probe and 420s startup timeout. A valid local installation may be used after update failure; no rollback or legacy migration is supported. Logs go to the user journal.

   For a one-shot launch, run `few-chat2agent bridge --foreground` instead of
   installing the hook or service. It checks for an existing service or named
   tmux session, holds a nonblocking lock on the checkout's convention directory,
   prints the same reminder as `few-chat2agent banner`, and replaces the launcher with the
   foreground executable from the local npm installation, prepared with `few-chat2agent bridge --update` while stopped. The lock applies to one checkout. Coordinate
   starts across checkouts and with the service.

4. **Connect ChatGPT.** In the ChatGPT web app, configure the **Remote Desktop
   Commander plugin** using the bridge's connection information and the plugin's
   instructions. Your account must have access to the plugin; this kit does not
   install or configure it.

5. **Paste the banner's instruction into the conversation.** It tells ChatGPT to
   read [convention/FOUNDATION.md](../convention/FOUNDATION.md) at its actual
   absolute VM path.
   Nothing is sent automatically. ChatGPT acknowledges the instructions and waits
   without starting tasks or changing the environment. Explicitly request a
   read-only connectivity/prerequisite check if wanted.

   The optional [PLAYGROUND opt-in](../convention/opt-ins/PLAYGROUND.md) requires
   explicit activation by name and separate authorization for access and work.
   Worker setup does not configure or grant access to the playground.

6. **Give ChatGPT a task.** Supply your existing project's absolute VM path, the
   desired change, and acceptance checks. Project-specific instructions belong
   to the destination project (for example its root `AGENTS.md`). ChatGPT
   reads those instructions, delegates work to Codex, and
   reviews the result. Keep the existing project directory; do not initialize Git
   for this setup. Check task output and exit status; START/END notifications are
   best effort.

For runner commands and notification examples, see the
[handoff reference](runtime-handoff.md). Confirm absolute bundle and project paths on
the VM before running tasks. ChatGPT's local sandbox paths are separate.

## Desktop Commander startup and update

Both service and one-shot bridge launchers prepend the verified uv tool
executable directory (normally HOME/.local/bin, respect custom installation)
to the bridge process PATH after initializing NVM/Bun. Validate that the
command belongs to the current installed tool and editable checkout; no
Python environment mutation or other installation fallback. Do not modify
the user shell PATH. ChatGPT verifies executable and checkout identity before handoff.
The verified `FEW_CHAT2AGENT_CHECKOUT` bridge variable locates the chatbot
instructions as `${FEW_CHAT2AGENT_CHECKOUT}/convention`; no additional variable
is exported. Keep checkout identity and executable validation authoritative.
The service updates the single dedicated local npm installation to stable
`@latest` before each systemd start, using NVM's default Node.js for both
update and launch. No parallel releases, staging pointer, timer, live update
or additional cooldown. If npm fails, start only with a validated local
installation; otherwise fail with a diagnostic. npm can leave even that
installation unusable. Keep supervision, bounded startup and readiness
checks; see the service installation contract above. Validate with mocks
for first start, failed npm updates and NVM, without network or real service
operations.

## Uninstall

`few-chat2agent uninstall` explicitly requests removal of the application's
managed Bash reminder and managed systemd user unit only. It is a human
terminal operation; the chatbot must not invoke it through the bridge.
`uninstall --help` is read-only. Require confirmation in the human terminal
before mutation (`[y/N]`, default no). Plain uninstall is an explicit human action
with responsibility for any disruption of ongoing work. It operates independently
of orchestration data, even when that data is missing, malformed or incompatible.
Do not inspect batches, tasks, session leases, runtime ownership or receipts;
do not acquire orchestration admission locks or attempt to repair runtime state.
Do not signal coding agents directly. Retain all application data and coordination
records unchanged. Use only component-level preflight and locking to protect
unrelated user files and the identity of the managed service.

Preflight both components before mutating either. Remove only one complete
valid matching managed block from .bashrc, preserving unrelated content,
permissions and user changes; refuse malformed/ambiguous blocks and unsafe
paths. Only stop/disable and remove the unit at its expected user path if
its actual systemd FragmentPath, regular-file ownership, managed marker and
installation identity are verified. Preserve user overrides and customized
unit content rather than deleting them silently; refuse ambiguous or
unmanaged components and symlinks. When required, stop and disable the
verified unit, remove it and reload the user manager; check successful command
completion and revalidate file identity before mutation without repeating the
full systemd preflight after the uninstall's own state changes. Report failures and
partial effects accurately. Never act on an unrelated unit or process. If
neither managed component is installed, succeed without mutation; a repeated
uninstall is safe. Confirm applicable preconditions before changes.
Do not start a service or remove the source checkout, Python tool, local npm
dependencies, external credentials, configuration or systemd backups. Plain
uninstall preserves receipts and coordination data. The human may separately
run `uv tool uninstall few-chat2agent`.
`uninstall --purge` additionally empties the canonical checkout's private `data/`
contents after successful component removal, retaining its directory identity
and the external ownership binding. It must work even without installed
components. Display the exact path and irreversible loss warning, require the
operator to stop all work and maintenance, and accept only explicit `PURGE`.
Do not interpret obsolete history. Hold the account directory lock, refuse
active execution leases, reject unsafe directory or mount traversal, and unlink
symlinks without following them. Preserve everything outside `data/` and report
partial removal accurately. No real purge is performed by the chatbot.
No installation, auto-approval or separate uninstall framework is introduced.

User documentation keeps a concise README with requirements, installation,
configuration and uninstall, with no separate requirements or advanced-usage
page. Keep all links current. Keep only the useful operational
information: configuration example link and copy instruction in README,
live viewing/detachment in the printed inspection instructions,
and pending quota cancellation in WAIT notices. Preserve useful
troubleshooting in startup documents. Put direct write-scope guidance in
FOUNDATION, and other necessary operational mechanics in opt-ins
or technical contracts rather than user documentation. No new docs file.

## SSH banner

After the active-task summary, always show `📊 Monitor tasks: few-chat2agent monitor`
before the initialization prompt, regardless of notification preferences.

## Model catalog in the SSH banner

See [the model catalog contract](integration-models.md) for the nonblocking model warning and local catalog import.
