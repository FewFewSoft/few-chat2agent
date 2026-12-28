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
The public CLI calls packaged application services. Human bootstrap commands
prepare the bridge and SSH reminder without automatic Python dependency syncing.

![Architecture](../architecture.svg)

See [Handoff security](runtime-handoff.md#remote-boundaries-and-security), [Bootstrap](setup-bootstrap.md), and
[Notifications](runtime-notifications.md) for operational contracts. The
[BATCH contract](runtime-batch-execution.md) covers DAG scheduling and shared resource
coordination with the direct runner.

The persistent bridge is directly supervised by systemd and updates one local npm installation before startup. Both maintenance and launch select NVM’s default Node.js version. The scoped [Task Manager](runtime-emergency-abort.md) coordinates cancellation with task admission and recovery.

## Product identity

- Name: Few chat to agent.
- Repository and Python distribution: `few-chat2agent`.
- Python module: `few_chat2agent`.
- Sole public CLI: `few-chat2agent` (no alias or compatibility layer).
- Application-specific technical prefix: `FEW_CHAT2AGENT_`.
- Initial version: `1.0.0`; every product-specific JSON/JSONC format starts at
  version 1, evolves independently and carries a type identifier.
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
    cli/
    config/
    orchestration/
        tasks/
        batch/
        recovery/
    coordination/
    persistence/
    integrations/
        codex/
            env.sh
        desktop_commander/
            env.sh
    system/
    notifications/
convention/
    FOUNDATION.md
    opt-ins/
conf/
conf.samples/
tests/
    unit/
    integration/
```

- CLI: parse and validate public arguments and call application services; no
  business rules or direct state access. Retain subcommands run, batch, tasks,
  manual, notify, cancel-quota-wait and models status|refresh.
- Configuration: typed model structured by sections, application defaults,
  loading and strict validation; no access to services or CLI.
- Orchestration: task lifecycle, DAG, execution/resumption and cancellation,
  decisions and functional results; subdomains cooperate via explicit contracts.
  Batch and direct runners share the same task service. Business logic does not
  depend on native Codex JSON formats.
- Coordination: admission, resource identities, reservations, slots, durable
  protections and quiescence policy. Persistence: safe reading, validation and
  writing of state, registries, manifests and receipts; separate policy and storage
  without dismantling atomic invariants.
- Integrations: native Codex commands and events, sessions, evidence, quotas,
  model catalog and Desktop Commander bridge. The core does not know native
  protocol details; one Codex implementation, no speculative extension architecture
  or future agent.
- System: OS access, processes, signals, Linux isolation, environment, ancestry
  identity and installation/reminder support.
- Notifications: construct and emit messages; separate presentation, evidence
  collection and business state.

Unidirectional dependencies: CLI to orchestration/integrations; orchestration to
coordination, persistence, integration, notification and system contracts; low-level
details do not call back into high-level services. Construct dependencies at the
CLI or private worker boundary, injecting paths, clocks, executors and notifications.
No implicit mutable singleton switching profiles mid-process, coordination side
effect on import, circular dependency or generic catch-all package. Prefer simple
contracts over injection frameworks and abstractions without actual use. Retain
private process boundaries required for identity, supervision, isolation, tmux or
cancellation; they may be invoked by qualified internal modules, never as an
alternative public CLI. Process identities must be adapted to the new layout and
validated without weakening protections or depending on an old file suffix.
File size alone is insufficient reason for artificial fragmentation.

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

Desktop Commander prepares its own PATH: its integration determines the uv tool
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
bridge and maintenance functions are subcommands of the same CLI: setup, uninstall,
requirements, banner and bridge; maintain their behavior without Shell
dispatch wrappers. Small Shell fragments genuinely necessary for NVM/Bun preparation
and Bash integration may remain with justification. Each integration owns its fragment:
`src/few_chat2agent/integrations/codex/env.sh` (optional NVM and Bun) and
`src/few_chat2agent/integrations/desktop_commander/env.sh` (mandatory NVM default
and Bun). Their behaviors remain distinct. These files are resources of their Python
packages, included in the package and resolved from installed modules independently
of cwd and source root. No former bootstrap directory or aliases. The CLI delegates
preparation to the relevant integration without knowing its resource paths. Release
maintenance is external to the distributed product; no release subcommand,
compatibility alias or bundled version-bump/publish implementation. The service
uses the preinstalled environment without implicit Python synchronization.

Third-party dependencies are permitted if they genuinely simplify code, strengthen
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

All application-owned runtime data belongs under the canonical checkout's
private `data/` directory, excluded from version control and synchronization.
Use `data/batches/` for persistent batch snapshots and receipts,
`data/manifests/` for generated manifests and prompt files,
`data/tasks/` for the registry, `data/locks/` for resource reservations,
slots and durable protections, `data/tmp/` for internal temporary captures,
`data/desktop-commander/` for application-owned bridge diagnostics, and
`data/model-catalog.json` for the model catalog. Keep native Codex state and
the existing Desktop Commander npm installation and credentials unchanged.
Create private paths only on authorized mutations; read-only status must
not create or repair storage. Preserve owner, mode, symlink, identity, atomic
publication, and isolated-test checks. Refuse unsafe paths.

One stable, private per-UID ownership binding outside the checkout is the sole
global coordination exception. It binds one canonical checkout and its data
identity to all operational launchers, registry users, batch and direct
supervisors; any conflicting or uncertain binding refuses mutation/admission.
The binding remains durable across reboot and cannot be changed from within
a running mission or silently recreated to evade prior protections. Protect
initialization against concurrent claims. Read-only inspection does not create
the binding; on an uninitialized checkout report uninitialized/empty only
when that is provable, otherwise refuse. No environment override or fallback
to another root. Isolated fixture runtimes must never touch the real binding.
The binding itself contains only coordination identity, not task or batch data.
Do not add legacy-format readers or migration logic. The human commissions
the layout through an explicit successful setup invocation, before hook or
service mutation. If the binding is absent, setup requires one interactive
confirmation that no other installation is using the worker and that prior
coordination state has been resolved. Refuse noninteractive initial
commissioning, existing execution evidence without a valid binding,
conflicting or malformed bindings, and cancelled confirmation. Serialize
creation and claiming, preserving strict UID, canonical root and data
identity checks; never overwrite or automatically reset an existing binding.
Repeat setup for the same valid binding without prompting again. Requirements
and setup preview remain read-only. Commissioning a replacement requires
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
  "orchestration": {
    "host_max_parallel": 8,
    "probe_timeout_seconds": 3,
    "live_inspect": true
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

The agents node is not a multi-agent promise; only Codex is supported. No agent
selector, plugin or fictitious configuration. Model and effort may be null as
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
No automatic data migration or artificial compatibility. Old uncertain state must
continue blocking affected resources. Nonconfigurable limits remain documented in
technical contracts.

Specifications describe the current product, without reference to a development cycle
or its lots. The docs/ directory describes exclusively what the user can configure,
execute, diagnose or decide; implementation details remain in specs/. SCRATCHPAD.md
is a temporary channel for actionable observations for the user, not a development
journal; create it only when needed and do not remove the mechanism. Version changes
and migration procedure are separate from lasting contracts.

## Orchestration interface and current formats

The read-only `monitor` command projects existing registry and batch
evidence in an interactive terminal without altering coordination. See
[task monitor](runtime-monitor.md).

Remove the seven public scripts `run-codex.sh`, `batch.sh`, `task-manager.sh`,
`manual-task.sh`, `notify-task-done.sh`, `cancel-quota-wait.sh` and `models.sh` from
bundle, package and instructions. Existing public subcommands `run`, `batch`, `tasks`,
`manual`, `notify`, `cancel-quota-wait` and `models` remain functional. Private workers
may retain internal entry points when needed for lifecycle or process identity.
Genuinely necessary bootstrap scripts are not compatibility wrappers and are not
removed on that basis alone. For run, only explicit `--task TEXT` or `--task-file FILE`
sources are accepted; remove redundant positional file form. CLI, help messages,
notifications and examples use the same installed executable with absolute path and
properly escaped arguments. Align FOUNDATION, all opt-ins and internal consumers;
no agent instruction may depend on a removed file.

## JSON/JSONC format identification and versioning

Every JSON/JSONC document whose contract Few chat to agent defines (configuration
file, manifest, state, registry, cache, receipt, evidence, persisted marker,
functional result declaration and versioned structured reports) carries at its root
mandatory `type` of form `few-chat2agent.<stable-name>` and strict integer `version: 1`
for the initial 1.0.0 release. Inventory all producers and consumers including internal
files with compound extensions. Normative type examples: `few-chat2agent.config`,
`few-chat2agent.batch-manifest`, `few-chat2agent.batch-state`, `few-chat2agent.task-receipt`,
`few-chat2agent.model-cache`, `few-chat2agent.quota-cache`, `few-chat2agent.batch-status`,
`few-chat2agent.functional-result`. Choose distinct stable names for other genuinely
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
setup, monitor, cancel-quota-wait, uninstall and the help/version options; the
orchestrator section contains run, batch, tasks and manual; the internal section
contains notify, banner, requirements, models and bridge. These headings express
intended usage, not access restrictions. State default actions where relevant. Help must
not execute the command, change its accepted arguments or expose private
implementation flags.
