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

Format qualification checks exact type/version pairs for every writer/reader,
errors before use, old formats without type, invalid versions and confusion between
types, without losing barriers. Check manifest and snapshots, receipts, evidence
and functional result, cache and registry; no change to external native streams.
Check that the bare CLI is identical to help without prerequisite checks,
requirements defaults to all and setup defaults to full setup. Verify help without
mutation, preconditions before writing, partial failures, idempotence and absence
of start/enable on setup, exclusively with doubles and isolated environments.
Qualify uninstall solely with fake files and a fake systemd manager: absent
components and idempotence, valid/malformed hook, foreign or customized unit,
links and identity, component-level concurrency, common preconditions before
mutation, partial failure, preservation of unmanaged content and independence
from orchestration storage. Test confirmation refusal and interruption; test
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
exit codes, copyable cancellation commands, batch and tmux launch, configuration,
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

Qualify explicit manual warning notifications using a private registry and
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
