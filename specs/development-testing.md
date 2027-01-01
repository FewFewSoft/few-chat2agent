# Tests and qualification

Safety rules and user decisions take precedence over any optimization.
Physically separate unit tests (`tests/unit/`) and integration tests
(`tests/integration/`); pure unit tests do not touch the system or worker resources.
Keep each contract at the lowest test level that can verify it without losing
coverage. Retain integration checks when they add a distinct system-boundary
guarantee. Avoid duplicate fixtures for the same behavior and hard-coded release
versions; compare project metadata with the lockfile. Preserve exact user-facing
text, formatting and convention contracts. Test each public CLI help screen
for its description and the short explanation of each exposed command, action,
argument and option, including batch subcommands, without operational effects. Use representative unsupported-format
fixtures to verify safe rejection, not compatibility.
Inject configuration, coordination paths and notifications before importing the
relevant modules, without import side effects. Use only fixtures, simulated clocks
and simulated Codex, without operational sessions, quotas, terminals,
authentication or state. Defer any test that cannot be isolated and do not
present its result as established.

The isolated integration test launcher, adapted to the package and prepared uv
environment, accepts a standalone source copy without Git metadata or symlinks.
It starts a private Bubblewrap environment per test: mount, PID, network, IPC,
UTS and user namespaces, read-only source, private /tmp and terminals, fake HOME
and CODEX_HOME, no real Codex. It checks boundaries before fixtures. Necessary
Git repositories are synthetic and located in private temporary directories.
Never initialize Git in the source copy to pass preflight. The `private_runtime`
component and catalog tests also use this launcher. No bypass of production
protections or textual substitution of source code.

Qualification requirements cover:
- CLI and configuration, routing, shared command construction, script permissions
  and paths/package ancestry resolution;
- requested/observed session, absent or divergent evidence, exclusive reservation,
  cancellation and quiescence of detached descendants, races, crashes, locks,
  shared slots and durable protection;
- DAG, functional results, transitive and independent dependencies, explicit
  resumptions, history, partial effects and uncertain attempts;
- quota: 5h and 7d windows, plans and cache, structured correlation, evidence
  outside the old 256 KiB tail and streaming limits, cancellation, double claim,
  maximum deadline, broadcasts and durations with a simulated clock;
- catalog: changes, schema errors, freshness and provenance;
- Bash syntax tests after script changes and checks rejecting incompatible formats
  without operational mutation.

Validation of packaged installation, protected profiles not exercised and remaining
limitations is a qualification condition; actual switchover remains out of scope
and requires authorization and quiescence. Report actual results, deferred tests,
risks and discrepancies. Distinguish process success, functional success and full
qualification. Never deploy or publish without separate authorization.

Qualify the [control plane](core-control-plane.md) in private temporary
namespaces with fixture engines. Race service startup and admission. Verify
socket ownership, stale endpoint refusal, no TCP and no implicit startup.
Check fresh and current startup, schema refusal without data loss, and
fixture-only migration chains with private backups, rollback, concurrent
startup and preserved history. Check foreign keys, bounded
contention and event loop responsiveness. Inspect SQL for document parsing.
Verify packaged Alembic resources in editable and wheel layouts, a single
initial revision with an Alembic-generated identifier, exact fresh DDL,
authoritative revision refusal, and backup of committed WAL data and rollback
after a real fixture chain updates the version row, data and DDL.
Exercise a fixture batch rebuild with a broken foreign key. Verify startup
exclusion while an unsupported experimental or nonempty unversioned database
is present; never stamp or reset it.
Use a fake manager and private service fixtures for setup upgrades. Verify
read-only preview, exact managed content, unsupported schema refusal, repeat setup,
active and inactive paths, consent, busy and unavailable replies, identity
drift, gate exclusion, ordered activation, failure recovery and preservation.
Verify exact v1 unit upgrade and the startup failure restart exception.
Compare installed dependency versions with the lock and report differences.
Exercise disconnects before and after commit, duplicate submissions and
conflicting replay. Compare generated schema, stdin and file validation
with server checks. Race batch-local execution allocation and identical and conflicting replays.
Reject stale attempts and delayed submissions and supervisor reports from
the initial execution after quota claim. Verify distinct execution identities
for both receipts, persistence across restart and local socket permissions.
Restart before dispatch, after intent, during execution and after evidence
commit. Verify no duplicate launches or premature fence release. Race
cancellation against probes, launch and quota retry. Check read-only snapshots
and ordered delivery after commit. Replace obsolete file coordination tests
with equivalent invariant coverage. Verify startup refusal with preserved legacy evidence, service-only monitor reads,
unavailable snapshots, notice visibility, no duplicate batch children,
cancellation scope, reservation continuity and frozen recovery checks.
Check that native messages never supply functional declarations and that the
offline banner recognizes the isolated supervisor invocation.
Run the installed banner from a clean synthetic home without an ownership
marker, authentication or either unit. Verify exit 0, unavailable catalog and
history, manager guidance, monitor and exact absolute prompt. Check that the
home, ownership marker and runtime storage remain unchanged. Exercise unsafe
ownership separately and preserve readable bridge failure evidence.

Format qualification checks exact type/version pairs for every writer/reader,
errors before use, old formats without type, invalid versions and confusion between
types, without losing barriers. Check manifests, frozen snapshots, technical evidence, functional results,
caches and service projections. Keep external native streams unchanged.
Check that the bare CLI is identical to help without prerequisite checks,
requirements defaults to all and setup defaults to full setup. Verify help without
mutation, preconditions before writing, partial failures, idempotence, dry-run immutability,
ordered activation, readiness, active-unit preservation and failure handling, exclusively with doubles and isolated environments.
Qualify uninstall solely with fake files and a fake systemd manager: absent
components and idempotence, valid/malformed hook, foreign or customized unit,
links and identity, component-level concurrency, common preconditions before
mutation, partial failure, preservation of unmanaged content and verified
quiescence before stopping either unit with a managed backend. Test confirmation refusal and interruption; test
purge only with temporary fixture data, including active leases, foreign
symlinks, retained directory/binding identity and unchanged external files.
No real uninstall or purge tests.

Configuration qualification also checks structural equality of Python defaults
and sample file, missing file and partial overrides, null model/effort combinations,
types and bounds, rejection of old schemas, absence of dependency on former
variables and uniform application of settings across all modes. Test actual
transmitted parameters, shared cap, capture, notifications, inspection, signal
timeouts and mocked probe in isolation. Compatibility tests check safe rejection
of obsolete states and preservation of protections, not migration.

Single entry point qualification covers all subcommands through the installed
entry point in an isolated uv environment. Check absolute paths, preservation of
calling directory, complex arguments, environment loading, PID/identity/signals/
exit codes, copyable cancellation commands, direct and batch service dispatch, configuration,
packaged resources, FOUNDATION and opt-in instructions. Check absence of removed
wrappers and public syntax everywhere. Test safe rejection of old schemas,
removed aliases and unknown coordination evidence. No test may use the operational
instance or a real Codex.

Qualify lockfile, nonoperational installation, startup using the prepared executable
without synchronization or venv creation, application root resolution outside cwd,
signals and identity through the installed executable, imports without external
effects, JSONC (single-line and multiline comments, strings containing markers,
rejection of duplicates and forbidden extensions), and ignoring unrelated
configuration filenames without reading their content. Integration tests run the prepared packaged
environment in verified private namespaces; no network, user cache or real profile.
Responsibility and dependency checks must prevent reverse imports and cycles.

Keep Bubblewrap for independent integration tests; the OfflineBubblewrap application
profile and its dedicated tests are not a distributed feature. Validate extra_args,
conflicts, reserved arguments, default and explicit Git policy, and frozen
configuration on resumption. Check pyproject/lockfile consistency, CLI paths and
new markers. Verify --version uses installed distribution metadata, is read-only,
and runs without toolchain, checkout discovery, or prerequisite checks; verify
release is no longer an accepted command. The only GitHub Actions workflow
creates a draft upon tag push, with no test or installation job. Never execute
a real release.

Qualify service and standalone bridge PATH with fake NVM and fake Desktop Commander:
priority of the verified uv tool command directory over other installations,
preservation of NVM/Bun, no global mutation and diagnostic if the environment is
unprepared or the executable differs. Qualification of PATH inheritance in a real
remote command is reserved for the user.

Qualify uv_build and editable installation via uv tool in private HOME, UV_TOOL_DIR,
UV_TOOL_BIN_DIR and cache (no modification to user tools). Verify env.sh resources
are also included in the noneditable package, checkout and conf/convention resolve
correctly with an independent cwd, service/hook/worker paths follow the installed
tool and no old build artifact is required. No publishing or distribution build
in the checkout.

Qualify explicit manual warning notifications using private SQLite notices and
simulated delivery: actual code preserved, warning marker/color/bell, default
success/error unchanged, invalid arguments and nonmanual token rejection
without mutation, normal duplicate/unknown semantics, and no effect on
managed task outcomes, cancellation or recovery.

Qualify confirmed functional WARNING with the same strict receipt, session and
capture validation as SUCCEEDED. Test warning-to-dependent and transitive
admissions, independent branches after conclusive failures, warning global
status and exit 0 only for all-admissible outcomes, failure precedence,
history preservation and resume skipping warnings, no retry of warnings,
technical failure/cancellation/UNKNOWN precedence, and red/green/yellow
notification colors with actual codes and simulated delivery.

Exercise explicit review and concurrent replays, read-only status and monitor,
reopening, default and custom expiry boundaries, and startup and periodic purge.
Verify protection and uncertainty checks, dependent record removal, retired
ID refusal and preservation of foreign files and substituted links.

## Runtime storage qualification

Verify canonical checkout-relative paths independently of cwd, private ownership
and permissions, refusal of symlinks and unsafe identities, and no mutation by
read-only inspection. Qualify simultaneous ownership claims from two checkout
fixtures, refusal of a conflicting or unverifiable per-UID binding, restart
persistence, and preservation of resource fences and task identities. Verify
that isolated tests never touch any operational data, binding, npm installation
or native credentials. Validate all storage consumers and manifest generation
against the same layout. Verify setup first commissioning only after
successful preflight and interactive consent, idempotent subsequent setup,
refusal upon cancellation, absent consent, unsafe/existing coordination
evidence or conflicting binding, and absence of hook or service writes on
commissioning failure. Do not exercise cutover on the operational worker.

## Static development checks

Qualify application sources using Ruff lint and format checks (src and tests)
and ty static type checking (src), from a prepared uv environment without
automatic dependency installation. All three checks must pass for release.
Prefer focused annotations, validated data narrowing, and explicit contracts;
do not weaken runtime guards, introduce broad suppressions, or make unrelated
changes. These are local development checks, not a workflow CI job or
requirements for the destination project.

## Control plane test runs

Use tests/runs/<run-id>/ for each independent execution, with private home,
configuration, runtime data, fixture executables and projects. Ignore tests/runs/
in version control. Never use operational runtime paths or native profiles.
Process-spawning scheduler and supervisor tests are integration tests and must
run through the verified private namespace launcher, not ordinary unit discovery.
Keep pure unit coverage separate. Adapt the existing launcher to provide a
private writable run directory without weakening its read-only source boundary.
Track fixture process identities and guarantee cleanup even on assertion failure,
timeout or service crash. Verify all descendants are terminated before removing
run artifacts. Preserve failed or uncertain run directories for diagnosis.
Never kill unrelated processes or clear operational fences. If isolation cannot
be established, defer the affected checks and report the reason.

### Test environment preparation

Make the isolated launcher self-contained for a prepared development checkout.
Locate all generated source snapshots, relocatable Python environments and
runtime artifacts under tests/runs/<run-id>/. Prepare a sanitized source snapshot
excluding .venv, caches, Git metadata, private configuration, operational data
and previous runs; reject unexpected links in maintained source. Use uv and the
locked dependencies to prepare a private relocatable environment, without
global installation or modifying the operational CLI. The launcher must not
require the human to manually set FEW_CHAT2AGENT_TEST_ENV for the normal path.
Keep namespace and process termination verification mandatory. Fail closed if
preparation or namespace setup fails. Preserve diagnostic artifacts on failure.

Run the unit suite with and without a checkout null/null configuration.
Use explicit private configuration and runtime roots for default-provider
fixtures. Verify null-only lifecycle commands without a terminal, including
dry-run immutability, rejection of mixed and uncertain state, and retained
data on uninstall. Use the fake manager for automated lifecycle tests.
Real user manager qualification requires a separately authorized host.

Qualify explicit null execution through the isolated public CLI, service,
scheduler, supervisor and monitor without a provider executable. Verify
synthetic declarations, real process exit and quiescence, dependency release,
unchanged projects, absent native capabilities, rejected resume, conflicting
replay and failed submission. Recheck ordinary Codex with the fixture engine.

Qualify both mixed bridge and engine selections, strict rejection, null
foreground and service signals, local notification, readiness refusal,
restart, exclusion, no native or network invocation, offline banner,
dry-run immutability, managed switching and uninstall with a fake manager.
Exercise null plus null through the same isolated CLI, service and supervisor.
Reserve real user-systemd qualification for separately authorized testing.
