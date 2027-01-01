## Noninteractive null lifecycle

Outside the bridge, the explicit commands `setup --null-only`,
`start --null-only`, `stop --null-only` and `uninstall --null-only`
authorize only the local null engine and null bridge together. Setup
commissions a fresh instance or upgrades an existing null-only installation,
including necessary restarts. Start activates the installed pair. Stop
quiesces and stops the pair without disabling it. Plain uninstall removes
managed components and retains the binding, database and backups.
The flag is incompatible with purge and hook-only setup. Preview with
`setup --dry-run --null-only` is read-only. No generic approval flag,
privilege escalation or terminal emulation is involved.

Validate the effective configuration, account, canonical runtime and
installed executable, ownership binding, managed units and manager state
before mutation. Only a fresh empty runtime without installed components
or a matching null-only binding qualifies. Reject unknown or mixed
providers, legacy unmarked claims, conflicting bindings, stale native
artifacts, partial pairs, non-null task history and uncertain state. Verify the exact null bridge,
backend and recognized backups. Recheck under existing locks. Retain the
normal process, readiness, admission, quiescence and migration checks.
Use the real user manager, local socket, SQLite, Alembic and child
processes. Only providers are simulated. All ordinary interactive
requirements below apply outside this explicit exception.

## Getting started

The bridge and [control plane](core-control-plane.md) have separate lifecycles.
Explicit service setup starts the foreground backend under the user manager.
Operational commands require a running backend.
Only backend startup performs the database lifecycle defined in the control
plane contract. Bridge startup and plain uninstall preserve databases and backups. Explicit purge includes backups under data/.

## Bridge selection

The v2 handoff configuration accepts an independent top-level string
`bridge`, either "desktop-commander" (default when absent) or "null".
Reject other values before bridge actions. A missing dependency or failed
launch never selects another bridge. The execution backend and its overrides
do not select a bridge. Bridge choice is installation policy, outside frozen
execution settings. Desktop Commander startup, native shell, npm, network,
tmux, optional probe and remote connection instructions apply only to that
bridge. Codex toolchain requirements apply independently to Codex.

Null bridge runs one local foreground process under the existing checkout
lock and runtime ownership checks. Bare bridge and --foreground run locally
with the foreground service exclusion. Reject --inside-tmux. Update and
service-result are local no-ops. Never open a listener, offer remote commands,
invoke native bridge tools or access native configuration or credentials.
Handle SIGTERM, SIGINT and SIGHUP with clean shutdown. The managed null
variant retains desktop-commander.service, process-only termination and
restart policy. Use Type=notify and signal READY=1 from the main process
after acquiring the lock and installing termination handlers. The optional
standalone --readiness query requires a live active managed null service,
never a foreground instance or a remote connection. No network target,
native update, shell preference, probe or result hooks in this variant.

Recognize both exact Desktop Commander v2 variants and the exact null unit
for upgrades and uninstall. Bind managed invocations to the installed
selection, including legacy Desktop Commander invocations. Refuse mismatches
until setup reconciles the unit. Preview a switch in either direction and
require explicit human confirmation before replacing an existing different
bridge, even if inactive. Apply the same backup, quiescence, identity,
execution exclusion and ordered activation rules. Recheck selection before
publication. Null setup and requirements retain common and manager checks
without NVM, Node, npm, native profiles or internet for null plus null.
Label the Null bridge and local-only status in the offline banner, without
remote prompts or native failure history. Report invalid selection as
unavailable. The local control plane remains mandatory for execution.
For offline diagnostics and service-result, validate the configuration
envelope and bridge selection independently of native option values.
A malformed Desktop Commander probe must not prevent recording or
displaying a service failure. Startup and readiness validate the full
configuration before use.

## Installation and upgrade

The human runs setup for both installation and upgrade of the prepared
editable application. Python tool preparation remains explicit. Use the same
component flags and commissioning rules for both. Dry-run checks the
selected runtime, exact managed files and manager state without writes,
activation or consent prompts. Report fresh creation, registered revision
upgrade with backup, current schema or refusal. Unknown experimental and
nonempty unversioned databases are unsupported and never reset by setup.
Show planned service actions and any conditional decisions. Preserve
unknown configuration, registry, history and coordination files. Require
an explicit migration decision for unsupported state.

Accept only the rendered hook and unit variants for this installation.
Recognize the exact managed backend v1 for upgrade to v2, including the
same HOME, runtime root and executable. Version 2 preserves crash recovery
and excludes database startup failure status 78 from automatic restart.
Keep the original v1 backup. An active v1 needs the same verified restart
and explicit approval as any other affected unit.
Validate ownership, links, manager identity, jobs, overrides and stop
dependencies before changes. A pending reload may be retried for verified
inactive units. Preserve unit backups and the native configuration guard.
A change to the bridge unit can disconnect the operator. A changed backend
application or pending schema migration affects the backend. A repeat with
matching components and current backend leaves active services running.
An inactive managed service follows normal activation. Hook-only setup
does not manage services.

Before interrupting any service, verify the commissioned instance, idle
work and process identities. For ordinary setup, require an explicit restart confirmation from
the human terminal outside the bridge, naming affected services and effects.
Recheck under the exclusive execution gate through shutdown and activation.
Stop only affected active services, bridge before backend, and verify
inactivity. Recheck offline state before backend activation. Publish changes,
reload only when needed, enable and start backend before bridge. Verify
manager state and backend readiness against the new process and schema.
On failure report partial effects and retain recovery evidence. Never
restore or retry a migration automatically. After resolving the reported
failure, rerun setup to resume verified inactive components.

1. **Prepare the Linux worker.** See [requirements](../README.md#requirements).
   Provide Bash, Git, uv and Python 3.11 or newer, NVM with a default Node.js
   and npm for Desktop Commander, authenticated Codex CLI for Codex execution, and any project-specific tools. The user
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
   Desktop Commander. Review the plan and explicitly install the hook, both services or all three:

   ```bash
   few-chat2agent setup --dry-run
   few-chat2agent setup
   ```

   Plain `few-chat2agent setup` installs or upgrades the hook and both services after checking
   both profiles before mutation; the individual flags remain available.
   After successful prerequisite checks and before modifying the hook or
   service, commission the checkout's runtime ownership binding. First
   commissioning outside null-only setup requires explicit interactive human confirmation; reuse
   the same valid binding without prompting, refuse ambiguous or conflicting
   state, and never commission during dry-run or requirements. Explicit
   setup or --install-service authorizes activation after commissioning.
   --install-hook installs only the reminder. Report partial failures.
   Plain `few-chat2agent` displays the same help as `--help` without running
   checks. `few-chat2agent requirements` defaults to `all`; explicit
   `requirements hook`, `service`, `tools`, or `all` gives a read-only prerequisite report.
   Distinguish persistent-only and hook-only requirements from one-shot. OK/KO rows for only the selected profile and a summary
   use bright green/red on a terminal and plain text when redirected. Show
   numerical summaries only on failure. Exit status is 0 when
   the selected profile passes, 1 for missing requirements, and 2 for invalid usage.
   Every profile checks Bash, uv and an available Python 3.11 or newer. The `hook`
   profile also checks Linux procfs. The `service` profile checks node/npm for Desktop Commander, the
   uv tool installation, and a reachable `systemctl --user` (persistent only).
   The user manager check covers systemctl availability. Do not separately check
   standard utilities such as dirname or a fixed Bash path. The bridge resolves
   Bash from PATH to an absolute executable path and reports a clear error if
   Bash is missing. The `tools` profile checks procfs and Git, plus Codex CLI for the configured
   Codex backend. The synthetic null backend needs no Codex CLI, toolchain or
   authentication. The all profile retains independent bridge requirements.
   Service/tools resolve the existing NVM environment only for the corresponding native integration.
   Nothing is installed or downloaded. Setup runs its relevant profile before any
   mutation. With a supported Python interpreter, --dry-run checks both
   profiles, renders both units and intended actions even on failure, returns
   the check status and makes no changes. If the prepared environment is missing,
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

   Desktop Commander service setup recommends the native default shell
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
   Dry-run and hook-only setup do not change the native shell preference.
   Install independent user units few-chat2agent.service and desktop-commander.service
   with the verified absolute CLI, HOME and selected runtime root. Preserve the
   bridge's managed v2 variants. Refuse foreign or customized files, unsafe
   paths and manager overrides. Back up changed managed units to .service.backup without overwriting different backups.
   Record pending reloads before publication and retry on subsequent setup.
   Reload the user manager before activation. Enable persistently and start
   inactive or failed units in backend then bridge order. Verify enabled and
   active states. The backend signals readiness after Uvicorn startup. Bridge
   activation includes its configured readiness step. Stop on errors and
   report completed work. Follow the installation and upgrade contract above.
   Leave linger and system services alone. Boot availability
   depends on user manager configuration. After successful interactive hook
   installation, display the same reminder banner as `banner`
   after the successful setup summary and before any `ACTION REQUIRED` block.
   Remaining human actions must be the final output. No reconnect instruction
   is required. Show only actions applicable to installed components;
   never show the success summary on dry-run, prerequisite failure or partial
   installation. Use bright green for completed operations, bright yellow for all
   human actions and confirmations, and bright red for failures. Apply ANSI only
   to terminal streams; keep redirected output plain and labels readable.
   For Desktop Commander, ExecStartPre updates a single local npm installation to @latest noninteractively (300s timeout); ExecStart launches it directly, with an optional 45s readiness probe and 420s startup timeout. A valid local installation may be used after update failure; no rollback or legacy migration is supported. Logs go to the user journal.

   For a one-shot launch, run `few-chat2agent bridge --foreground` instead of
   installing the hook or service. Desktop Commander checks for an existing service or named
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
managed Bash reminder and managed systemd user units only. Ordinary uninstall
requires a human terminal. Never invoke uninstall through the bridge.
`uninstall --help` is read-only. Require ordinary uninstall confirmation in the human terminal
before mutation (`[y/N]`, default no). Preflight the hook and both units
before any change. Verify exact content, ownership, manager identity, links,
jobs and stop dependencies. Refuse foreign or modified components. With a
managed backend, verify the commissioned runtime and exclude new admissions
and dispatch throughout removal. Require verified quiescence. Stop the bridge
then the backend, verify inactivity, disable enabled units, revalidate and
remove only managed files, then reload the user manager. Preserve the hook
until service removal succeeds. Report partial effects and retain files after
failed stops. Never signal coding agents directly. Missing components are
idempotent. Preserve unrelated .bashrc content, ownership and permissions.
Do not start a service or remove the source checkout, Python tool, local npm
dependencies, external credentials, configuration or systemd backups. Plain
uninstall preserves receipts and coordination data. The human may separately
run `uv tool uninstall few-chat2agent`.
`uninstall --purge` additionally empties the canonical checkout's private `data/`
contents after successful component removal, retaining its directory identity
and the external ownership binding. It must work even without installed
components. Display the exact path and irreversible loss warning, require the
operator to stop all work and maintenance, and accept only explicit `PURGE`.
Hold the account directory lock and exclude service startup. Require verified
offline quiescence. Refuse active leases, unresolved protection and unverifiable
state. Reject unsafe directory or mount traversal and unlink
symlinks without following them. Preserve everything outside `data/` and report
partial removal accurately. No real purge is performed by the chatbot.
Only the documented null-only exception permits unattended plain uninstall.

User documentation keeps a concise README with requirements, installation,
configuration and uninstall, with no separate requirements or advanced-usage
page. Keep all links current. Keep only the useful operational
information: configuration example link and copy instruction in README,
live output through the waiting CLI and independent monitor,
and pending quota cancellation in WAIT notices. Preserve useful
troubleshooting in startup documents. Put direct write-scope guidance in
FOUNDATION, and other necessary operational mechanics in opt-ins
or technical contracts rather than user documentation. No new docs file.

## User service startup at boot

For requirements all, successful setup and the SSH banner, check the effective
user's Linger property once with a bounded, noninteractive, read-only
`loginctl show-user` query. Only a successful `no` warrants a warning about
startup without an active user session and a display-only
`sudo loginctl enable-linger USER` suggestion with the actual username.
Use concise banner wording. When setup displays the banner, give the advice
only at setup completion. Skip the query during dry runs.

Treat missing tools or user information, unavailable systemd, failed queries,
timeouts and unexpected output as unknown. Both unknown and `yes` are silent.
Lingering is optional and independent of manager availability, unit states,
provider selection and exit status. Never change this account setting, including
during uninstall.

## SSH banner

After the model catalog, display a section headed `⚙️ Systemd user services`
using the text-presentation gear (U+2699 U+FE0E) in the terminal foreground.
Under it, show two indented rows in order: `✅ Orchestration backend` and
`✅ Remote Desktop Commander` when active with the default bridge. Use the
configured bridge's functional display name (including Null bridge), never the
technical unit name in the normal rows. An active check mark replaces the
redundant `(Active)` text. Print technical unit names only in diagnostic
commands.
Use the manager description to detect a different installed bridge and
display Unknown for a mismatch. Show the remote prompt and failure history
only for Desktop Commander.
Query ActiveState independently with a one-second timeout per unit. Show
a green check mark for Active; a waiting symbol `⏳` with `(Starting)` or
`(Stopping)` in yellow for transitions; `❌` with `(Stopped)` or `(Failed)` in
red; `⚠` with `(Unknown)`, `(Unavailable)` or `(Not installed)` as applicable.
Use two-space row indentation and indent associated diagnostic lines; retain
explicit non-active labels, terminal color settings and plain-text readability.
Read LoadState in the same query. An explicit not-found unit shows Not installed
and suggests reviewing `few-chat2agent setup --dry-run` instead of starting it.
An inactive installed unit retains its start hint.

Before commissioning, a missing ownership marker with no conflicting runtime
evidence makes bridge history unavailable. Explain this and finish the banner
with exit 0, even without authentication, a catalog or a running service.
Never create storage, commission ownership or activate services. Missing failure
files in verified storage are ordinary absence. Preserve readable failure
evidence and the activation cutoff. Unsafe or conflicting ownership, invalid
runtime paths and unsafe or unreadable records remain errors.

For Starting or Stopping, print only the applicable command
`journalctl --user -u UNIT -f` followed by
`Press Ctrl+C to stop following logs.` Substitute the actual unit name.
For Stopped, suggest `systemctl --user start UNIT`. For other problems,
including unresolved bridge failures, suggest `systemctl --user status UNIT`
and `journalctl --user -u UNIT -n 100 --no-pager`. Keep bridge failure evidence
visible during transitions. Commands are display text only. Banner help
describes both services and the online/offline catalog.

After attempting the active-task summary, always show `📊 Monitor tasks: few-chat2agent monitor`
before the initialization prompt, regardless of notification preferences.

## Model catalog in the SSH banner

See [the model catalog contract](integration-models.md) for the nonblocking model warning and local catalog import.
