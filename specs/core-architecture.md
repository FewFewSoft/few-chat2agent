# Architecture

The human operates ChatGPT and a terminal connected to an isolated,
unprivileged Linux worker VM.
Remote Desktop Commander gives ChatGPT access to that VM. ChatGPT may make
small authorized edits directly or delegate implementation to Codex CLI through
the public CLI. The human reviews task results and integrates changes. Explicit human decisions take precedence over agent recommendations; autonomy is limited to implementation within the authorized scope. Report incompatibilities and defer affected tasks rather than silently relaxing requirements or removing existing capabilities.

The VM and ChatGPT local sandbox are separate filesystems. The bridge connection
does not replace external firewall isolation. The terminal notifications are
best-effort signals, not proof that a task succeeded.

The optional [PLAYGROUND opt-in](../convention/opt-ins/PLAYGROUND.md) describes
a separate, human-prepared, dedicated SSH-accessible VM for authorized Codex
work with sudo or Docker. Its task and cleanup authorization and target and
isolation verification are independent of worker access. The kit supplies
conversation guidance only. Provisioning and access configuration remain with
the human.

The convention directory contains collaboration guidance only.
`convention/FOUNDATION.md` is the permanent foundation of the human/chatbot
collaboration, including native conversational commands
and explicit coding-agent session resumption. Manual tracking of direct chatbot
work is optional through INLINE_NOTIFICATIONS. `convention/opt-ins/` contains
voluntarily activated, context-specific conventions. They can declare their own
conversational commands without adding an application plugin mechanism.
These documents are independent of native agent skill discovery and API message
roles. The application is the packaged Python CLI. The canonical paths are
exclusive; there are no aliases, fallback directories or compatibility copies.
The supported combination remains unchanged.

The optional [SPEC_FIRST opt-in](../convention/opt-ins/SPEC_FIRST.md) requires
ChatGPT to directly integrate and verify required specification changes before
implementation handoff. It is explicitly activated for the conversation and
adds no runtime enforcement or new execution permissions.
The optional [SELFCARE opt-in](../convention/opt-ins/SELFCARE.md) governs
explicitly approved direct maintenance of the active orchestrator via Remote
Desktop Commander and optional delegated maintenance on a separate development
copy. Delegated maintenance cannot change `convention/`, `AGENTS.md` or
`README.md`; integration is separately approved. These are conversational
restrictions, not new runtime permissions or CLI commands. The active checkout
remains inadmissible as a coding-agent target.
The [local control plane](core-control-plane.md) governs operational state.
The sole executable exposes explicit foreground `serve`. Operational commands
use a shared private Unix socket client and fail clearly if the service is
unavailable. Help, version, local result schema and validation, and suitable
offline administration remain local. Human bootstrap commands
prepare the bridge and SSH reminder without automatic Python dependency syncing.

![Architecture](../architecture.svg)

See [Handoff security](runtime-handoff.md#remote-boundaries-and-security), [Bootstrap](setup-bootstrap.md), and
[Notifications](runtime-notifications.md) for operational contracts. The
[BATCH contract](runtime-batch-execution.md) covers DAG scheduling and shared resource
coordination with the direct runner.

The persistent bridge is directly supervised by systemd. The default Desktop Commander bridge updates one local npm installation before startup and selects NVM’s default Node.js version. The [Null bridge](setup-bootstrap.md#bridge-selection) runs locally without these steps. The scoped [Task Manager](runtime-emergency-abort.md) coordinates cancellation with task admission and recovery.

## Product identity

- Name: Few chat to agent.
- Repository and Python distribution: `few-chat2agent`.
- Python module: `few_chat2agent`.
- Sole public CLI: `few-chat2agent` (no alias or compatibility layer).
- Application-specific technical prefix: `FEW_CHAT2AGENT_`.
- Initial version: `1.0.0`. Product-specific JSON/JSONC contracts evolve
  independently and carry a type identifier and strict integer version.
- License: Apache 2.0; preserve existing copyright notices.
- Description: The missing link between AI chatbots and coding agents.
- Slogan: Why choose one when both work better together?

The product connects a chatbot to a user-directed coding agent. It is not a
general agent-to-agent communication platform. The supported combination is
ChatGPT, Remote Desktop Commander and Codex CLI on the Linux worker; do not
present other agents, platforms or integrations as validated. Conversation
instructions (`convention/FOUNDATION.md` and all opt-ins) use consistent generic
roles: human, chatbot, coding agent, worker and orchestrator. Name providers
only to identify the supported combination or describe genuinely specific
interfaces, constraints and behavior. Editorial neutrality changes no permission,
precondition, command, notification or safety rule; it introduces no new provider,
execution abstraction or Python feature. Generic instructions do not impose target
projects' development rules, tools or technical choices.
The product distributes neither instruction templates for target projects nor
general IT architecture or development methodology guides. It consumes project-specific
instructions without imposing them. Retain the functional conventions, prerequisites,
safety rules and technical documentation needed for operation. Distributed examples
are generic, without personal information or secrets, and configuration examples
match Python defaults. Local user configurations remain private and are not changed
by this cleanup. Product identity is consistent across sources, resource names,
messages, metadata, examples, documentation and illustrations. References to
native Codex or ChatGPT products and interfaces remain accurate. Retain no historical
identifiers as aliases, adapters or name compatibility. Renaming does not authorize
operational migration or functional or architectural redesign.

## Python architecture and distribution

The product is a PEP 621 packaged Python application with `src/few_chat2agent/`
layout and real packages (qualified or relative imports, standard package discovery).
Application code no longer lives in a bootstrap directory and is not distributed
as Python scripts in resources. No imports by modifying sys.path, public dispatch
to a Python file or compatibility aliases. The authoritative version is
`project.version` in `pyproject.toml`, synchronized with `uv.lock`; no redundant
version file. Standard installed distribution metadata remains necessary.
`few-chat2agent --version` prints `few-chat2agent <installed version>` from
the distribution metadata (importlib.metadata), exits 0 and does not resolve
the checkout, run prerequisite checks, access Git, use the bridge, or modify
anything. A missing distribution is reported without guessing a version.
Help lists --version; extra arguments to --version are invalid.

Normative code tree (internal files and submodules may be organized according to
their responsibilities):

```text
src/few_chat2agent/
    __init__.py
    __main__.py
    dispatch.py
    client/
        cli/
        transport.py
        banner.py
        monitor.py
    server/
        api/
            application.py
            routes/
        orchestration/
        coordination/
        persistence/
            migrations/
        service.py
    worker/
        supervisor.py
        execution.py
        engines/
            codex/
            null/
    bridges/
        desktop_commander/
        null/
    shared/
        contracts/
        config/
        runtime.py
    deployment/
convention/
    FOUNDATION.md
    opt-ins/
conf/
conf.samples/
tests/
    unit/
    integration/
```

Keep one Python distribution, one dependency lock and one public executable.
The internal packages define responsibility and dependency boundaries, not
separate deployable services at this stage. The public CLI, wire contracts,
state formats, paths, migration revisions and existing safety behavior remain
unchanged by this organization.

- Client: CLI argument parsing, local HTTP transport, terminal presentation,
  banner and monitor. Operational commands use the Unix socket API, not direct
  access to server persistence or scheduler implementation. Local schema and
  validation remain available offline. The public dispatcher may invoke explicit
  service, worker, bridge and deployment entry points; keep that wiring separate
  from operational client commands.
- Server: FastAPI routes delegate to orchestration and coordination; the server
  owns durable task state, admission, scheduling, recovery, history and retention.
  SQLite and Alembic live in server persistence. Preserve atomic safety invariants
  and the private socket. Server handlers use shared contracts, not client
  transport or presentation. Engine capabilities may be used through the engine
  contract for server-side selection and policy without importing a CLI.
- Worker: child process supervision, launch, execution and engine-specific
  evidence. Report execution state through the existing API transport; no direct
  database access. Share narrowly scoped process and coordination primitives
  where required by verified identity and locking; do not import the scheduler
  wholesale merely to access a lock. Engine implementations and capabilities
  belong under worker/engines, with native Codex details isolated there.
- Bridges: independently supervised provider adapters and their shell resources.
  Keep bridge-specific implementation out of engine and server code.
- Shared: versioned Pydantic wire and result contracts, pure validation,
  configuration and genuinely shared runtime/OS primitives. No dependency on
  client, server, worker or deployment business implementation. Split transport
  from contracts; keep provider-specific validation at integration boundaries.
  Do not use shared as a catch-all for unrelated logic.
- Deployment: setup, requirements, service management, bundle verification and
  uninstall. Explicit offline administration may use narrowly defined verified
  persistence inspection/migration interfaces; do not allow this exception for
  operational client commands. No automatic sudo or expanded privileges.

The public dispatcher owns only the declarative command registry (including
help groups, descriptions and deferred handlers), global argument selection,
existing runtime identity guards and common error/exit handling. Each owning
domain handles its own command-specific parsing and behavior. Preserve lazy
imports for help, version and private runtime checks; do not make a second
registry for help or introduce a plugin framework. Keep the existing public
entry point and command/argument/exit/output contracts, including the special
verified maintenance quiescence command. Deployment owns lifecycle and
requirements parsing; bridges own provider selection and bridge CLI parsing;
server owns the foreground serve CLI; client owns its presentation and agent
commands. Do not move domain policy into the dispatcher.

Assemble FastAPI in server/api/application.py with native APIRouter modules
organized by existing URL root (submissions, batches, tasks, attempts,
notices, models, monitor and service). Preserve the full existing HTTP path,
method, validation, response, error, conditional route availability and
admission/transaction behavior. Common error handling and request dependencies
may be shared within the API package without introducing a generic framework.
Use existing services and explicit composition; no domain object redesign in
this pass.

Use a small composition boundary for dispatch and assemble dependencies at
service or private worker entry points. No circular imports, compatibility
aliases for renamed internal modules, speculative abstraction frameworks,
implicit mutable singleton switching profiles, or import-time coordination
side effects. Prefer actual responsibility boundaries over splitting by line
count. Preserve private process boundaries and verify new qualified module
identities, package resources, editable checkout resolution, fingerprint and
Alembic revision discovery. Do not weaken existing protections to make moved
modules work. Test the main directional import invariants as well as existing
functional contracts. Offline deployment and explicit dispatch are deliberate
exceptions, not general access to server internals.

Prefer cohesive typed internal parameter and result structures when repeated
long argument lists represent one verified context or related values, or when
positional tuple results obscure meaning. Use small frozen dataclasses or
NamedTuple for immutable values, and mutable dataclasses only for genuinely
mutable state. Keep pure functions and existing stateful classes; do not
introduce service classes, generic context bags or inheritance merely to
reduce argument counts. Explicitly preserve transaction and lock lifetimes,
identity verification and revalidation, provider contracts and serialization.
No change to the public API, CLI, persisted formats or capability semantics
is implied by internal signature simplification.

uv is the official environment, dependency and command manager. The package
backend is `uv_build`, without setuptools or a build/publishing pipeline to
maintain. Both env.sh files are included in the package. `uv.lock` is distributed
for development (`uv sync --locked`), and .venv/ remains a private development
environment excluded from source. User installation is explicit from the retained
checkout:

```bash
uv tool install --editable .
few-chat2agent
few-chat2agent setup
```

Editable mode binds the code to the checkout root containing convention/, conf/ and
conf.samples/; do not move or remove this checkout while the tool is installed.
The root derives from the code and is verified independently of cwd and uv tool
environment location. The target project and application checkout are independent.
The user updates explicitly after quiescence; no code updates during tasks or
implicit reinstall. Do not claim uv tool install consumes uv.lock; the lockfile
serves development.

Desktop Commander prepares its own PATH using the verified uv tool
command directory (default HOME/.local/bin, respect UV_TOOL_BIN_DIR or the path
resolved during preparation), and verifies that few-chat2agent points to the
executable of THIS application's current Python environment. After NVM/Bun
initialization, prepend this directory to service and standalone bridge PATH,
without global mutation. No fallback to another installation, fixed personal
path or uv invocation during execution. If absent, colliding, moved bundle or
incompatible noneditable distribution, provide an actionable diagnostic requesting
human installation; do not create an environment. Paths for private workers, service,
hook and copyable commands requiring stable identity resolve from the installed
package and environment, not a checkout .venv. ChatGPT uses few-chat2agent by name
after nonmutating verification of installation and checkout identity corresponding
to its FOUNDATION; rely on expected path and identity passed by the bridge
without treating that information as authorization to expand scope. Verification
must not require launching a task or consulting real configuration. Do not modify
the user shell or installed instance during development. Qualify effective transport
inheritance with fixtures then human acceptance. Preserve calling directory, arguments,
exit status, NVM/Bun access, actual supervisor identity and signal propagation
including under systemd and tmux. Human setup/reminder, prerequisite checking,
bridge and maintenance functions are subcommands of the same CLI: setup, start, stop, uninstall,
requirements, banner and bridge; maintain their behavior without Shell
dispatch wrappers. Small Shell fragments genuinely necessary for NVM/Bun preparation
and Bash integration may remain with justification. Each integration owns its fragment:
`src/few_chat2agent/worker/engines/codex/env.sh` (optional NVM and Bun) and
`src/few_chat2agent/bridges/desktop_commander/env.sh` (mandatory NVM default
and Bun). Their behaviors remain distinct. These files are resources of their Python
packages, included in the package and resolved from installed modules independently
of cwd and source root. No former bootstrap directory or aliases. The CLI delegates
preparation to the relevant integration without knowing its resource paths. Release
maintenance is external to the distributed product; no release subcommand,
compatibility alias or bundled version-bump/publish implementation. The service
uses the preinstalled environment without implicit Python synchronization.

Use FastAPI, Pydantic and Uvicorn for the control plane. Other dependencies
require explicit approval and must simplify code, strengthen
a contract or improve tests; distinguish runtime and development, resolved versions
in lockfile, no superfluous dependencies. Ruff (lint and format) and ty
(static typing) are uv development-only dependencies for this project.
Target the supported Python 3.11 minimum. Type-check maintained application
sources with `uv run --no-sync ty check src`; a zero-diagnostic result is
required for qualification. Prioritize data contracts and intercomponent
interfaces, preserve robust runtime validation at untrusted boundaries, and
avoid unnecessary exhaustive annotations, suppression baselines, broad Any
casts or behavior changes just to satisfy the checker. They are project-specific
choices, never requirements imposed on destination projects or runtime users.
No new CI job or per-edit automatic checks. Linux, Bash, uv, a supported Python (common minimum 3.11),
Git and Codex remain system prerequisites; tmux is optional. Python 3.13 is available
on the development worker. Installation qualification and coordination states remain
subject to [tests and qualification](development-testing.md). Real user configuration
and installed instance are not modified by the redesign.

## Application runtime storage

The installed checkout supplies the default instance root. An explicit
`FEW_CHAT2AGENT_RUNTIME_ROOT` selects an existing absolute, user-owned 0700
directory for configuration and state. Reject invalid overrides without fallback.
The service, clients and workers use the same root. Installation identity,
convention resources and provider profiles retain their installed locations.
Separate instances coordinate independently. Avoid overlapping project or
session use across them.

Keep private runtime state under the instance's `data/`, excluded from version
control and synchronization. The service owns `control.sqlite3` and the private
`control.sock` with its identity witness. SQLite holds tasks, batches, claims,
leases, execution evidence, history and the service model cache. Keep native
logs and per-execution artifacts under `data/execution/`. The monitor reads the
engine quota cache from the data root through the service. The offline banner
uses its own model catalog. Retain `data/manifests/` for generated manifests
and prompt files and `data/desktop-commander/` for bridge diagnostics.
Keep native Codex state and the existing Desktop Commander npm installation and credentials unchanged.
Create private paths only on authorized mutations; read-only status must
not create or repair storage. Preserve owner, mode, symlink, identity, atomic
publication, and isolated-test checks. Refuse unsafe paths.

The default instance uses a private per-UID binding outside the checkout.
An explicit checkout root uses the same binding. Other instances keep their
binding under the selected root. The record binds the checkout, instance and
data identities to the service and its private workers. It applies to all
supervisors. Any conflicting or uncertain binding refuses mutation/admission.
The binding remains durable across reboot and cannot be changed from within
a running mission or silently recreated to evade prior protections. Protect
initialization against concurrent claims. Read-only inspection does not create
the binding; on an uninitialized checkout report uninitialized/empty only
when that is provable, otherwise refuse. Isolated fixture runtimes must never touch the real binding.
The binding itself contains only coordination identity, not task or batch data.
Reject legacy coordination entries at service startup without migration.
The service refuses existing `tasks`, `locks` or `batches` directories and unknown
entries before opening the database. Keep their contents intact. The instance
directory lock, socket witness, execution directory gates and SQLite claims,
barriers and leases protect live work. Preserve offline purge checks for
legacy leases and any maintenance marker. The human commissions
the layout through an explicit successful setup invocation, before hook or
service mutation. If the binding is absent, setup requires one interactive
confirmation that no other installation is using the worker and that prior
coordination state has been resolved. The sole exception is explicit
[null-only setup](setup-bootstrap.md), which records a distinct null-only
provider identity in the ownership binding at first commissioning. Never
infer it from configuration or convert an existing claim. Enforce both
null selections at service startup, bridge dispatch and work admission,
including per-task overrides. Refuse other noninteractive initial commissioning, existing execution evidence without a valid binding,
conflicting or malformed bindings, and cancelled confirmation. Serialize
creation and claiming, preserving strict UID, canonical root and data
identity checks; never overwrite or automatically reset an existing binding.
Repeat setup for the same valid binding without prompting again. Requirements
and setup --dry-run remain read-only. Commissioning a replacement requires
quiescence of all previous-generation processes, tasks and reservations and
preservation of unresolved state. No operational state migration or deployment
is part of development.

## Application configuration

The single loader reads `conf/few-chat2agent.jsonc` at the bundle root, independently
of cwd and mode (service, standalone, CLI, direct, batch or resumption). The private
test context imposes its own conf directory. UTF-8 JSONC: strict JSON with // and
/* ... */ comments outside strings, without trailing commas or JSON5 extensions;
maximum raw size 64 KiB, reject duplicates, unknown fields, invalid types, NaN/Infinity
and unsafe links. Comments do not affect values. The file must contain
`type: "few-chat2agent.config"` and `version: 2` (strict integer) even for a partial
override. Single structure; only the current file is read. Other filenames are
ignored regardless of their presence or contents. Missing file: Python defaults; partial
file: merge sections then strict validation. Never automatically modify user
configuration.

`conf.samples/few-chat2agent.jsonc` exactly represents complete defaults without
secrets. It is the sole commented user reference: values, conditions, constraints,
reserved Codex arguments, reasons and conditions for injection. Docs instruct users
to consult conf.samples/, copy the file to conf/ and customize it; do not duplicate
settings or values. One configuration file. Options are structured:

```jsonc
{
  "type": "few-chat2agent.config",
  "version": 2,
  "backend": "codex",
  "bridge": "desktop-commander",
  "agents": {
    "codex": {
      "model": "gpt-6.2-sol",
      "model_reasoning_effort": "medium",
      "model_reasoning_summary": "auto",
      "model_verbosity": "medium",
      "color": "never",
      "capture_metadata": true,
      "extra_args": ["--skip-git-repo-check"],
      "model_catalog": {"cache_hours": 24}
    }
  },
  "workflow": {"git": false},
  "monitor": {
    "title": {
      "enabled": true,
      "completions": true,
      "working": true,
      "quota": true
    }
  },
  "orchestration": {
    "host_max_parallel": 8,
    "probe_timeout_seconds": 3,
    "live_inspect": true
  },
  "history": {
    "retention_unreviewed_days": 30,
    "retention_reviewed_days": 7,
    "purge_interval_minutes": 60
  },
  "notifications": {
    "bell": "none",
    "broadcast": {
      "enabled": false,
      "show_full_prompt": true,
      "show_quota": true
    }
  },
  "cancellation": {
    "sigint_timeout_seconds": 10,
    "sigterm_timeout_seconds": 5
  },
  "desktop_commander": {"readiness_probe": null}
}
```

The monitor section contains only client presentation preferences, excluded from frozen execution and recovery settings. See [monitor title contract](runtime-monitor.md#terminal-title-contract).
The agents node contains only Codex options. The backend field selects Codex
by default or the synthetic null engine without native options. See
[engine independence](integration-engines.md). The bridge field independently
selects Desktop Commander or the local-only Null bridge. See [bridge selection](setup-bootstrap.md#bridge-selection).
The minimal example in conf.samples/null.jsonc selects both null options.
Model and effort may be null as
before; null model requires null effort, null effort with explicit model delegates
to Codex. Preserve provenance of defaults and warnings when choice is delegated
to Codex. Existing defaults do not change outside explicitly stated structure
and options.

### Codex arguments and user policies

The user chooses native preferences, including model, inference settings, optional
additional arguments and native sandbox. No convenience argument or implicit user
policy injected through repository detection. `agents.codex.extra_args` is a list
of argv arguments (one item per argument), passed without shell, interpolation or
splitting; the application does not maintain an exhaustive catalog of native options.
Existing typed fields retain priority only if they do not conflict: every duplicate
or conflict with them or a reserved technical argument is rejected with an actionable
diagnostic, never silently overwritten. Reserve subcommand, prompt/stdin, target
and session, capture and evidence format, isolation/resource options necessary to
preserve invariants. Cover aliases, equals forms, nested config and ambiguous end of
options; if safety of a form cannot be determined, reject that specific form rather
than all unknown native options. Native sandbox option is an explicit user choice,
not silent escalation; respect environment permissions and product protections.
In capture mode, incompatible forced color remains rejected. No secrets in example
arguments, diagnostics or new output.

`--skip-git-repo-check` appears explicitly in user defaults: never add it automatically
because a project lacks Git. For restricted write scopes requiring this behavior
to preserve metadata and prevent discovery, the product requires it and rejects an
incompatible configuration with a documented diagnostic (no silent addition). This
flag does not prohibit Git. `workflow.git` is a conversation work convention, false
by default. When false, explicitly prohibit Git in delegated task instructions.
ChatGPT may inspect authorized repositories read-only in either mode, subject
to stricter session and project restrictions. True permits Git only within scope
and with necessary human approvals; never automatically triggers commit, push,
branch change or publishing and does not relax reservations, restricted scopes or
worker safety. Resource identity checks needed for safety are distinct and must not
be removed. This convention is not an OS barrier. ChatGPT instructions and delegation
prompts reflect effective policy without mutation; stricter session authorization
prevails. Product development remains subject to its strict temporary protection.

The common command builder lists product-managed arguments, visible in JSONC example
comments for each: name, reason, injection conditions and nonremovable nature when
required (e.g. structured capture and verified resumption). Necessary technical
options do not become free settings; no undocumented injection. Freeze effective
options, extra_args and work policy for batch and quota retry; reject incompatible
drift without writing or loss of evidence. Preserve capture, session identity,
functional result and cancellation protections. Disabling capture prohibits quota
recovery and batch success validation due to lack of evidence. Internal coordination
parameters do not become arbitrarily configurable. Never read or change real
configuration in tests.

Remove branches solely intended for former configuration and kit internal formats;
reject incompatible states without rewriting, importing, deleting or relaxing safety
barriers. Do not remove coordination protections, genuinely necessary bootstrap
interfaces or still-supported native Codex formats. No historical orchestration
wrapper or subcommand alias. Human setup/reminder commands and launch/maintenance
necessary for the systemd service are distinct functions, not compatibility adapters.
For legacy file state, no automatic data migration or artificial compatibility.
SQLite startup follows core-control-plane.md. Old uncertain state must
continue blocking affected resources. Nonconfigurable limits remain documented in
technical contracts.

Specifications describe the current product, without reference to a development cycle
or its lots. The docs/ directory describes exclusively what the user can configure,
execute, diagnose or decide; implementation details remain in specs/. SCRATCHPAD.md
is a temporary channel for actionable observations for the user, not a development
journal; create it only when needed and do not remove the mechanism. Version changes
and migration procedure are separate from lasting contracts.

## Orchestration interface and current formats

The read-only `monitor` command displays service snapshots in an interactive
terminal without altering coordination. See
[task monitor](runtime-monitor.md). The offline banner resolves the selected
engine locally and uses its catalog capability when present. Its separate
manual status request may fail when the service is offline.

Remove the seven public scripts `run-codex.sh`, `batch.sh`, `task-manager.sh`,
`manual-task.sh`, `notify-task-done.sh`, `cancel-quota-wait.sh` and `models.sh` from
bundle, package and instructions. Existing public subcommands `run`, `batch`, `tasks`,
`manual`, `notify`, `cancel-quota-wait` and `models` remain functional. Private workers
may retain internal entry points when needed for lifecycle or process identity.
Genuinely necessary bootstrap scripts are not compatibility wrappers and are not
removed on that basis alone. For run, only explicit `--task TEXT` or `--task-file FILE`
sources are accepted; remove redundant positional file form. CLI, help messages,
notifications and examples use the same installed executable with absolute path and
properly escaped arguments. No agent instruction may depend on a removed file.

## JSON/JSONC format identification and versioning

Every JSON/JSONC document whose contract Few chat to agent defines (configuration
file, manifest, state, registry, cache, receipt, evidence, persisted marker,
functional result declaration and versioned structured reports) carries at its root
mandatory `type` of form `few-chat2agent.<stable-name>` and strict integer
`version` for its contract. Configuration, batch manifest, batch status and
functional result use version 2. The recovery projection uses version 1.
SQL schema versions are independent. Choose distinct stable names for other genuinely
different schemas; do not multiply types for internal objects without independent
contracts. Preserve business fields and unaffected outputs. Types are neither application
versions nor instance identifiers; no dynamic registry or additional dependency.
Validate exact type and strict version (booleans forbidden) before use, including
nested contract objects (e.g. snapshotted manifest). Historical version 1 without a
type or with wrong type is incompatible even if the number matches. No migration,
import, alias or legacy reader. Native provider formats, npm/uv metadata and external
streams remain unchanged. Remove obsolete application schema readers, including
unversioned quota cache. Reject incompatible states without assuming quiescence.
An obsolete informational cache is ignored as evidence without implicit upgrade;
unknown coordination or protection state blocks affected admissions (or more broadly
if its scope is unknown). Never delete or overwrite a safety state to bypass this
refusal. Preserve current state evidence and initial capabilities, including JSON
capture, session control, batch recovery, quotas, signals and locks. Abandoning
compatibility authorizes neither installed instance mutation nor actual migration or
resetting its state.


## Publication boundary

Version bumping, commits, tags and pushes are responsibilities of the external
maintainer workflow (few-updater), not Few chat to agent. The repository's
GitHub Actions workflow runs only on tag pushes and maintains a GitHub Release
draft. Retain the existing serialized per-tag draft creation, full paginated
lookup and unchanged existing releases, explicit write permission only for
the draft job, generated notes and manual publication; never automatically
publish or mutate tags. No installation, build, unit tests, lint, Bash
syntax checks or release verification in GitHub Actions. Development checks
remain local/on request in the isolated project workflow. No real release
or Git operations during development.

## Command help

Public help keeps the usage syntax, a concise English description and short
action-oriented explanations beside public commands, arguments and options.
Use the native argparse layout where applicable and consistent aligned rows
for manually rendered help. Root help groups entries in order under User
commands, Orchestrator commands and Internal commands. The user section contains
setup, start, stop, serve, monitor, cancel-quota-wait, uninstall and the help/version options; the
orchestrator section contains run, batch, tasks and manual; the internal section
contains notify, agent, banner, requirements, models and bridge. These headings express
intended usage, not access restrictions. State default actions where relevant. Help must
not execute the command, change its accepted arguments or expose private
implementation flags.
