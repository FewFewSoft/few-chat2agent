# Experimental engine independence

This experimental specification supersedes Codex-only implementation constraints
only within this development copy and approved experiment. Codex remains the
default and only provider backend. Do not claim other providers are supported.

- Preserve existing Codex behavior, native authentication, process supervision,
  session evidence, quota recovery, cancellation, functional receipts and resource
  fences. Never weaken evidence or substitute guessed capabilities.
- Separate provider-specific invocation, native event interpretation, model catalog
  and quota behavior from generic orchestration where actual coupling warrants it.
  Prefer small explicit contracts and existing integration package boundaries.
- Use an explicit backend identifier, configured default, optional explicit batch
  and task overrides with deterministic task > batch > configured precedence.
  Preserve batch and execution context for agent result submit on each launch,
  including quota continuation.
  Freeze resolved backend and settings in execution evidence; reject unknown
  identifiers and mismatched resume identities before execution. Version affected
  persisted formats when necessary; no speculative migration or fallback.
- Provide machine-readable backend capabilities and catalog information, without
  inventing unsupported model, quota or session data. Unsupported optional
  operations must fail clearly or report unavailable as appropriate.
- No automatic fallback, intelligent routing, plugin discovery framework,
  real alternate-provider authentication or deployment. The control plane
  authorizes FastAPI, Pydantic and Uvicorn as application dependencies.
- Provide the explicit synthetic null backend for qualification; do not
  advertise it as a production provider. Preserve native Codex defaults and
  explicit model/effort choices.
- Use the existing prepared environment and fixture-only unit tests; integration
  only through the documented verified isolated launcher. Record decisions,
  evidence, remaining coupling and blockers in a temporary experiment report.
  Do not modify the active checkout, operational data or services. Protected
  convention/, AGENTS.md and README.md remain read-only for delegated work.

## Core API and capabilities

Use a small mandatory core for identity, requirements, preparation and execution,
preserving necessary supervision contracts. Capabilities describe native engine
functionality, never orchestrator scheduling, coordination, cancellation,
notifications or presentation. Replace the boolean feature map with a list of
known Capability StrEnum members: SESSION, QUOTA, MODEL_CATALOG,
EXECUTION_METADATA. Each declared capability requires a complete duck-typed
helper exposed as session, quota, model_catalog or execution_metadata.
Simple modules are sufficient; no mandatory inheritance, plugin framework,
implemented() methods or dummy helpers for absent capabilities.
Validate declarations and required callable methods before execution. Unknown
capabilities or incomplete helpers are implementation errors, not silent
downgrades. Test behavioral conformance, including rejection of unimplemented
mandatory operations. A complete helper may return unknown or unavailable data.

QUOTA covers native quota observation and interpretation, including available
refusal evidence. Expose a simple fetch operation and normalized conclusion
with dynamic windows, stable IDs, provider labels and order, optional usage
and reset timestamps, freshness and availability. No fixed 5h/weekly assumptions
in generic consumers. Missing refusal evidence or reset time is valid data,
not an incomplete helper. Never infer a reset or resume from reporting alone.
Keep waiting, cancellation, recovery policy and verified continuation in the
orchestrator; preserve all existing evidence and safety gates. Remove generic
quota module imports of Codex evidence. SESSION and EXECUTION_METADATA supply
native identity, resume and capture/evidence primitives as appropriate; preserve
existing receipt and execution protections. Define the minimal concrete helper
signatures from existing operations before implementing them; avoid speculative
methods. No separate micro-capabilities for recovery or capture.

Use the configured default engine's catalog capability for the online/offline banner.
The supervisor records model evidence for the selected execution backend. Preserve existing visual
style and Codex information. Monitor, title and notifications consume normalized
engine data, never native quota schemas. Distinguish Not implemented (neutral,
capability absent), Unavailable (implemented but no data), Stale and available
values. Do not require all engines to provide all capabilities. No automatic
fallback, real alternate-provider integration or deployment.

## Native internals and application mapping

Keep genuinely provider-specific implementation inside its integration package.
Generic orchestration consumes application-owned contracts and normalized
records through the core and four capability helpers, not native schemas,
commands, cache layouts or event formats. Map native identifiers, model settings,
quota windows and execution evidence at the provider boundary. Preserve native
values and provenance where necessary for verification; never manufacture
evidence, weaken session identity checks or conflate providers. Keep intentional
application constraints (including UUID session leases if justified) rather than
generalizing them speculatively; map native identities only with verifiable,
collision-safe bindings if needed. No invented second production provider.

The scheduler launches `few_chat2agent.worker.supervisor` with
`python -I -B -m`. The banner recognizes this process in agent ancestry.
The service owns admission and recovery for direct and batch work. The
retired batch worker entry point rejects invocation. The compatibility
setting orchestration.live_inspect remains valid. Managed output travels
through the service and the waiting CLI.
Preserve private argument checks, executable and process identity checks,
subreaping, cancellation and quiescence. Keep native Codex setup, catalog,
toolchain and parsing specialized. Preserve public contract versions.
Reject incompatible state without migration.

Engine preparation must work with a minimal systemd user-manager PATH and
must not depend on importing an interactive login environment. Codex prepares
its native toolchain, including the conventional per-user executable directory
under HOME, preserving inherited PATH and existing NVM/Bun support. The
supervised agent must also be able to invoke the verified bundle's public
result submission CLI; never resolve to an unrelated checkout or executable.
Preparation does not install dependencies, authenticate, modify the user manager
or require sudo. A missing required executable fails before native execution.
Preparation failures retain the existing terminal infrastructure-error contract
and identify the preparation stage and actionable cause (including a missing
required executable after toolchain preparation) in bounded, non-sensitive
diagnostics. Do not dump command arguments, environment variables, credentials
or arbitrary exception contents. Test minimal PATH and missing-tool failures
with isolated fixtures, including public result submission discovery.

The v2 configuration envelope delegates Codex options and explicit-key
validation to the Codex settings module. The v1 recovery projection binds
the host cap, explicit options and the selected engine's capture policy.
A batch may resolve to one engine only while workers inherit a shared
prepared environment. Reject mixed selections before preparation. Disabled native capture cannot confirm success for Codex. The service stores the model cache in SQLite. The banner prefers the service's
normalized catalog via the API, with a bounded read-only offline view as
specified in integration-models.md. Quota display uses an engine-specific cache file
in the data directory. Native cache paths and interpretation remain private
to the integration.

MODEL_CATALOG supplies valid_model_record(record) for receipt validation
on write and read. Reject model evidence for an absent capability. Compare
validated records with frozen settings during recovery. EXECUTION_METADATA
supplies capture_enabled(settings) for the frozen policy. Actual capture
still requires native support. SESSION verifies identities and confirmation.
The service commits claim-bound provisional and confirmed UUID evidence
and attempt metadata. The session marker in native output is informational.
QUOTA recovery returns None or a verified session and a reset with deadline
and label. Native exhausted windows stay inside the integration. Reporting
never supplies retry evidence.

## Synthetic null execution

Select the string "null" through the existing backend field or override.
The null engine declares an empty capability list. It accepts no native
options or resume identity. It ignores the task text and runs only the
verified public agent result submit executable as a supervised child,
with a fixed synthetic declaration on stdin. No project writes, provider
access, model inference, native capture or quota collection. The declaration
reports completion of the synthetic exercise only. The monitor identifies
the engine and absent catalog and quota operations display Not implemented.

Freeze capture_metadata as false for null. This is the sole supported
sessionless execution policy. Admission, worker transitions, dependency
release, recovery and projection reject native identity for null. Acceptance
requires the same current execution declaration, verified worker, process
exit zero, no capture failure and positive quiescence evidence as Codex.
Codex additionally requires enabled capture and confirmed session identity.
