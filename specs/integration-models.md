# Codex model catalog

The kit's explicit defaults are `gpt-6.2-sol` and `medium` effort.
Configuration and null combinations follow the [configuration contract](core-architecture.md#application-configuration).
Display effective values at initialization and in the banner, with provenance
(application default, explicit file, unknown native choice).
An explicitly null field delegates to the native client and produces a warning
about possible changes to OpenAI defaults and their impact on quotas.
Honor every explicit choice without substitution. Batches freeze settings and
receipts distinguish configured from observed choices with provenance. An
observation of the first turn is no evidence of effective settings for an
unobserved resumed turn.

`few-chat2agent models status` reads local state without modification.
`few-chat2agent models refresh` imports the local native cache
`$CODEX_HOME/models_cache.json` (default `~/.codex/models_cache.json`).
The banner attempts this import if the snapshot is missing or stale, without
blocking connection on failure. Refresh does not contact OpenAI, launch inference
or modify the native cache. Neither completeness of the native cache nor the
possibility of a safe upstream refresh has been demonstrated; do not present
the local catalog as exhaustive upstream.

Retain only `visibility == "list"`. Ignore `hide` and `api_only`; reject absent
or unknown visibility. Normalize by stable identifier (slug) and compare
additions, removals (including models that became hidden) and relevant typed
capabilities, including efforts and their default per model. The first
observation has no diff. Warn if a configured model is absent from the last
visible catalog. Do not infer the upstream default from a priority or a per-model
reasoning default.

Local storage `data/model-catalog.json` V1 atomically retains the last two valid
snapshots and at most 30 dated history entries. Bound reads/writes to 4 MiB;
private directory, nonblocking lock. Freshness is configurable through
`agents.codex.model_catalog.cache_hours` (24 hours by default).
Reject incomplete, contradictory, stale or future files during import;
a failure never replaces the last valid snapshot. Display provenance, client
version and freshness, Unknown or Unavailable as needed. The upstream default
model remains Unknown until reliable native evidence is available. Synthetic
tests cover transitions, schemas, errors, explicit and implicit configurations,
without real authenticated access.
