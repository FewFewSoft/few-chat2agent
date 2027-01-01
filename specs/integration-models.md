# Codex model catalog

The Codex settings module owns native defaults, argument restrictions and
model provenance. The selected engine validates model evidence when writing
and reading receipts. Recovery also compares it with frozen settings.

The kit's explicit defaults are `gpt-6.2-sol` and `medium` effort.
Configuration and null combinations follow the [configuration contract](core-architecture.md#application-configuration).
Display configured values at initialization and in the banner. Detailed
status and refresh reports retain provenance (application default, explicit
file, unknown native choice). The terminal banner highlights configured model
and effort with a cyan background, upstream per-model default effort in bold,
and additions/removals with green + / red - prefixes. The plain fallback
uses explicit configured values and per-model default labels. Unknown choices
are not inferred.
An explicitly null field delegates to the native client and produces a warning
about possible changes to OpenAI defaults and their impact on quotas.
Honor every explicit choice without substitution. Batches freeze settings and
receipts distinguish configured from observed choices with provenance. An
observation of the first turn is no evidence of effective settings for an
unobserved resumed turn.

The supervisor supplies the launch time in memory. For a confirmed fresh
session, narrow the informational first-turn metadata
lookup to the native dated session directories around the actual launch time
(including adjacent dates to cover clock/time-zone boundaries). Match the full
session UUID in the filename and session_meta, and verify the first turn_context
before accepting model or effort. Bound directory enumeration and bytes within
the relevant date window; unrelated historical sessions must not exhaust the
search budget. Missing, ambiguous, malformed or incomplete evidence remains
unknown. Do not infer the effective model from configured values. Preserve
existing stricter evidence requirements for quota recovery, session resumption,
functional admission and cancellation; this change concerns informational model
metadata only. Retain the detailed record and provenance in execution evidence.

`few-chat2agent models status` requests a service snapshot without modification.
`few-chat2agent models refresh` imports the local native cache
`$CODEX_HOME/models_cache.json` (default `~/.codex/models_cache.json`).
The banner uses the configured engine's catalog capability. When the local
service is available, obtain its normalized compact catalog view over the
verified private API, using the service-owned SQLite cache. A banner request
may refresh a missing or stale observation from the native local cache, with
bounded latency, preserving last valid data on failure. Do not have the
banner acquire the lifetime service namespace lock or write an independent
cache while the service is running. Existing models status/refresh public
behavior and formatted output remain compatible. Use a minimal versioned
normalized banner response and explicit service-side refresh semantics; do not
expose native provider JSON or add a new public CLI command.
When the service is unavailable, retain a bounded offline view from the last
valid local snapshot or read-only native cache, without writing or creating
storage, commissioning, or starting the service. Missing/stale local data and
real failures are reported honestly; display configured model and effort
regardless. No capability means Not implemented, not an error. Service
availability and catalog availability are independent; do not mask real
identity/ownership errors or fall back to another provider. Refresh does not
contact OpenAI, launch inference or modify the native cache. Neither completeness of the native cache nor the
possibility of a safe upstream refresh has been demonstrated; do not present
the local catalog as exhaustive upstream.

Retain only `visibility == "list"`. Ignore `hide` and `api_only`; reject absent
or unknown visibility. Normalize by stable identifier (slug) and compare
additions, removals (including models that became hidden) and relevant typed
capabilities, including efforts and their default per model. The first
observation has no diff. Warn if a configured model is absent from the last
visible catalog. Do not infer the upstream default from a priority or a per-model
reasoning default.

The service stores the version 1 catalog in SQLite. Atomically retain the last two
valid snapshots and at most 30 dated history entries. Bound reads and writes to
4 MiB. Freshness is configurable through
`agents.codex.model_catalog.cache_hours` (24 hours by default).
Reject incomplete, contradictory, stale or future files during import;
a failure never replaces the last valid snapshot. Display client version and freshness, Unknown or Unavailable as needed.
Detailed reports retain provenance and the unknown upstream default model
until reliable native evidence is available; the compact banner omits that
unknown upstream field. Synthetic
tests cover transitions, schemas, errors, explicit and implicit configurations,
without real authenticated access.
