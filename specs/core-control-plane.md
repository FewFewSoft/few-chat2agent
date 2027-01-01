# Local control plane

## Scope

Replace distributed coordination with a local authoritative service, not an
HTTP facade over competing state owners. Build on the engine-neutral experiment.
Preserve existing functional and safety guarantees. Implement the supported
upgrade path in setup and qualify it on isolated installations. Do not deploy
or mutate the operational checkout. Existing data must never be destroyed.
Record unsupported legacy states and require an explicit recovery decision.

## Service and persistence

The sole executable exposes `few-chat2agent serve`, foreground, single service
per user/runtime namespace, supervised externally. Use FastAPI and Uvicorn on a
private Unix socket only, no TCP. Verify ownership, permissions and safe stale
socket handling; never unlink a live or unverified socket. No implicit startup.
Explicit service setup installs a Type=notify user unit with process-only
termination. Notify readiness after the listener and dispatcher are running.
For uninstall and the read-only SELFCARE quiescence probe, hold an exclusive
execution directory lock against shared admission and dispatch locks. Verify active backend identity via socket peer
credentials and manager MainPID. Require a live service snapshot free of
unfinished work, unresolved protection and live supervisors. For an offline
backend, verify under the namespace lock using only immutable read-only
inspection of a verified current database without sidecars. Refuse uncertain
state. Never initialize, migrate or repair during inspection. The internal `manual
quiescence` command reports idle only after this verification of the commissioned
instance. The checkout-wide SELFCARE marker is cooperative, not a scheduler
lock; preserve it during startup and serialize its transitions separately.
Marker status remains independent of application or service availability.
Use SQLite with the service as sole writer, explicit versioned SQL schema, foreign
keys, short transactions, WAL where suitable and bounded contention handling.
Queryable fields are explicit relational columns; other payloads are opaque TEXT.
Never parse documents in SQL, including JSON functions, generated extraction or
expression indexes. Python owns serialization and validation. Alembic manages
schema revisions using explicit SQL, with SQLAlchemy limited to migrations.
No ORM, Redis, Celery, protobuf, gRPC or additional orchestration framework.
Keep large native logs in files with references. Reject unsupported schema
versions without destructive recreation. Use uv and lock dependencies.

### Startup schema lifecycle

The database remains data/control.sqlite3 of the selected commissioned runtime.
Package the Alembic migration environment and revision scripts with the source.
Application persistence continues to use sqlite3. The first supported
schema is a single initial Alembic revision owning the complete application DDL,
including durable local worker ownership and boot interruption evidence.
Generate revision identifiers using Alembic's default identifier generator
and use the default revision/slug filename convention. Do not assign sequential
application versions as Alembic revision IDs. The initial revision has no
predecessor. Initialize a pristine database through the baseline revision.
Pre-release experimental databases are not supported; reject all nonempty
unversioned databases and unknown revisions intact. No automatic reset,
legacy stamp, downgrade or destructive conversion.

Alembic revision state is authoritative. Fresh creation leaves
PRAGMA user_version at zero; it is not a second migration registry. Require
the exact Alembic version table and one recognized revision row once present.
Offline quiescence requires the current revision. Use one external
BEGIN IMMEDIATE transaction for inspection, backup, Alembic upgrade and
final validation. Keep foreign keys enabled. Any future rebuild must preserve
dependent records and pass foreign-key checks.

Use a migration-specific SQLAlchemy engine with SQLite legacy transaction control
handled explicitly: disable pysqlite implicit transaction management on connect,
emit BEGIN (or BEGIN IMMEDIATE where the write reservation is needed) on begin,
enable transactional DDL and batch alteration support. Verify rollback of DDL,
data and Alembic revision state across the whole upgrade chain; do not rely on
transactional_ddl alone. Handle foreign keys deliberately during table rebuilds
and verify them before commit. No ORM model or SQL document parsing.

Before changing an existing database, retain a verified SQLite backup including
committed WAL content under the owned private data/backups directory. Preserve
the existing namespace lock, startup reconciliation order and fail-closed
identity checks. On failure roll back and refuse service startup; never restore
over a live database or silently discard data. Fresh or already-current state
does not need a backup. Complete validation before reconciliation, purge or socket
publication. Setup coordinates supported application upgrades, including a safe
quiescence check, preview of planned migration actions, and explicit human
confirmation of a necessary service restart except for the verified
null-only authorization in setup-bootstrap.md. It must not interrupt active or
unresolved work or start a competing migration. Unsupported historical file
state must be preserved and reported for an explicit migration decision.

### Setup inspection

Setup uses the same exact schema classifier as startup. Offline inspection
holds the namespace lock and uses immutable read-only SQLite with no
sidecars or socket evidence. For setup only, a verified supported predecessor
may be checked for durable quiescence before migration. This exception never
applies to uninstall or SELFCARE. Reject missing databases with execution
evidence. Revalidate under the namespace lock after shutdown and release
that lock for authoritative backend startup. Hold the execution gate across
the transition when an execution directory already exists.

For active instances use the peer-verified quiescence endpoint with a setup
query. Report the verified revision and a startup fingerprint of the packaged
application sources alongside the idle snapshot. A compatible older endpoint
returning only the original quiescence document requires a conditional
upgrade plan. Explain that exact schema identification awaits offline
verification. Require consent before stopping it and refuse activation on
any unsupported or busy offline state. Never inspect a live database directly.
A missing or invalid response, mismatched process, competing namespace or
unverified state blocks interruption. A failed migration leaves the backend
unready and preserves the original state and any backup. Setup reports the
failure and requires inspection before retry. Database initialization
failure exits with status 78. The managed backend v2 unit excludes this
status from automatic restart. Preserve restart on other failures.
Normal retention remains
authoritative after successful startup.

## Execution

Persist accepted submissions before responding. Durable pending tasks form the
scheduler queue; preserve DAG ordering, resource scopes, capacity, frozen engine
settings, cancellation, quota policy and evidence requirements. Never hold a
transaction across execution or wait. Keep blocking database operations outside
the async event loop. Execution processes must not depend on API request lifetime.
Reconcile process identity, attempts and uncertain outcomes after restart.
Distinguish a service restart within the same Linux boot from a confirmed new
boot of the same commissioned local worker. Persist the verified local worker
identity and boot association with durable execution/notice state. Before
publishing readiness, dispatch or retention, atomically reconcile a confirmed
boot change: close unfinished prior-boot batches and notices as interrupted
(ABORTED), preserve confirmed terminal results and available declarations,
evidence and logs, cancel their remaining pending work without relaunch, and
release only their verified obsolete claims, barriers and session leases.
Record the reason and completion time, never fabricate a process exit, native
receipt, confirmed session or successful functional declaration. Remove them
from active counts and views; keep terminal history under normal retention.
An already recorded transition is idempotent. Do not send stale completion
bells or signals. Same-boot uncertainty, missing/malformed identity, copied or
inconsistent runtime state and ambiguous protections remain fail-closed;
never treat a boot ID difference alone as proof of same-worker identity. Legacy
unassociated state remains intact unless prior-boot ownership can be established.
The initial revision includes the persistent local worker/boot association;
preserve migration and backup invariants for future revisions.
Never blindly relaunch, release fences or infer success. Preserve separate
functional declarations and technical evidence. Only confirmed accepted outcomes
release dependencies. No automatic retry beyond existing approved policy.

## Interfaces

Operational CLI commands use a shared local API client; no direct database
access or fallback to old coordination. Preserve useful public behavior and
machine-readable output; report intentional breaking changes. Administrative
offline commands may remain local where appropriate. Agent commands:
`few-chat2agent agent result schema`, `validate [FILE]`, `submit [FILE]`.
Accept stdin when FILE is omitted. Single Pydantic contract generates schema
and local validation; server revalidates. Errors are actionable and structured.
Bind submissions to the current execution by identity, not authentication.
Allocate a monotonically increasing integer execution_id unique within each
batch transactionally before every actual launch, including quota continuation.
Never reuse an allocated ID, including after interrupted launch or restart.
The CLI automatically supplies batch_id and execution_id from execution context.
Map these to the current task and attempt; reject obsolete executions even if
their attempt remains current. Identical replay for the current execution is
idempotent; conflicting replay is rejected. Bind technical evidence to the same
execution identity. Preserve attempt-level recovery and task-level latest result.
No extra UUID or credential is needed.
No application authentication or tokens: the private 0700 directory and 0600
Unix socket define the local trust boundary. Same-UID callers are trusted.
Reject stale attempts and conflicting replays; identical retries are idempotent.
Fail fast on transport failure; the agent explicitly retries the same request.
No automatic client retry. Keep only the latest accepted functional result per
task, with attempt identity; retain technical attempt evidence separately.
Submission replaces native final-message capture as functional authority.
Technical termination and identity evidence remain mandatory before acceptance.
Keep engine-specific native data behind existing integration contracts.

## History and retention

Persist diagnostic events per batch with relational identity, timestamp and
event kind, optional opaque TEXT. Current state is authoritative, not event
sourcing. Do not duplicate functional payloads in event history.
Expose explicit batch review acknowledgement via the CLI and API. GET and
monitor never acknowledge. First acknowledgement sets reviewed_at; repeat
acknowledgements do not extend retention. Reopening a batch resets completed_at
and reviewed_at. Only terminal batches without active protections or uncertain
execution are eligible. Unreviewed batches expire 30 days after completed_at;
reviewed batches expire 7 days after reviewed_at. Configure history fields
retention_unreviewed_days (30), retention_reviewed_days (7),
purge_interval_minutes (60) in few-chat2agent.jsonc, with positive integer
validation and defaults for missing fields. Backend purges after startup
reconciliation and periodically, in short transactions, cascading dependent
records. Never delete project files. Clean only verified owned runtime artifacts;
log purge counts and failures without stopping orchestration.

The schema stores events with the transition that produced them, including
admission, execution allocation, worker transitions, declarations, completion,
review and reopening. Event details use identifiers and state labels. The
service reads history policy at each purge and measures intervals with a
monotonic clock. It rechecks expiry, task and attempt states, evidence and
protections inside each batch deletion transaction. The cascade removes
history and execution records. A retired ID prevents reuse of an execution
identity after purge. Only the ID and any pending file cleanup records survive.
Cleanup follows commit and checks the private directory, expected filename,
owner, mode, link count, device and inode. Changed or unsafe files are retained
for inspection.

## Qualification

Use isolated temporary sockets, databases and fixture engines. Cover concurrent
admission, DAG, cancellation, duplicate submission, restart/reconciliation,
uncertain evidence, schema validation and client failure. Retain existing tests
where applicable; replace obsolete tests with equivalent invariant coverage.
Do not use live services or real provider profiles. Report all deferred checks.


## Runtime root and stabilization

Support FEW_CHAT2AGENT_RUNTIME_ROOT as an explicit instance-state root override.
When absent preserve normal installed resolution; when present resolve instance
configuration, data, socket, logs and coordination consistently from that root.
Reject invalid roots without fallback. Do not change executable or checkout
identity, authentication, business behavior or safety checks. Ensure service,
CLI and spawned workers agree on the root. Reuse existing path resolution
rather than duplicate it. Test isolated instances and invalid overrides.
Keep the banner engine-agnostic and its intentional offline operation.
Display each user unit's manager state independently of execution engine
capabilities, catalog availability and task summary access. Follow the
[SSH banner contract](setup-bootstrap.md#ssh-banner).
Separate common result structure from engine-specific validation; persistence
must not look up an execution backend. Validate native metadata at the
appropriate orchestration boundary before accepting it. Retain the dependency
cycle test. Remove obsolete file coordination only where proven unused;
preserve all live safety protections.
