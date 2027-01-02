# Selfcare — orchestrator maintenance

## Purpose

Maintain few-chat2agent directly or through isolated delegation.

## Activation

- Extend [FOUNDATION.md](../FOUNDATION.md) only when the human explicitly requests SELFCARE by name. It is inactive by default. Keep it until disabled or out of scope. Activation is not authorization to edit.

## Rules

- Follow AGENTS.md. Choose by complexity, risk and expected benefit. Prefer direct chatbot work via the worker access tool for small changes and conventions.
- Do not launch a coding agent against the active checkout or track direct work with the orchestrator, even under INLINE_NOTIFICATIONS. Delegated work is allowed only on a separate development copy.
- Never commit, push, publish, stop or restart services or perform destructive actions without separate explicit authorization. Follow FOUNDATION Git policy.

## Maintenance modes

- Inline maintenance isolates operations through quiescence of the active checkout.
- Repository copy maintenance isolates operations through a separate development copy.
- Integration into the active checkout requires separate approval and Inline maintenance.

## Inline exception — convention-only maintenance

- Explicitly approved direct chatbot edits limited to Markdown files under
  convention/ may proceed without global quiescence, a SELFCARE marker or
  maintenance broadcasts. This exception excludes executable scripts,
  runtime code, configuration and operational data.
- Preserve unrelated edits, verify instructions and references, and respect
  frozen prompts of existing missions. Refresh affected conversation guidance
  before applying changed rules. Normal scope and Git authorization rules apply.

## Isolated testing

- In either mode, explicitly authorized tests satisfying
  [development-testing.md](../../specs/development-testing.md) may run without
  global quiescence, a maintenance marker or broadcasts, including while
  unrelated missions are active. This exception applies to testing only,
  not runtime edits or integration.
- Verify source and environment are free of conflicting edits and cannot affect
  operational data, native agent profiles, credentials, services or coordination
  state. Use the declared unit test command and required standalone private
  namespace launcher for integration tests. Defer tests whose isolation cannot
  be verified. Preserve normal test authorization and reporting rules.

# Procedure

## Inline maintenance

Apply this procedure outside the convention-only and isolated testing exceptions.

### Step 1 — Plan and approve

- Propose checkout, mode, changes, checks and constraints. The normal GO or `!go` approves that scope under FOUNDATION. Do not require a second confirmation. Reapprove scope changes.
- Complete any approved delegation before opening direct maintenance. See [Delegated maintenance](#delegated-maintenance).

### Step 2 — Verify quiescence

- Verify the canonical checkout before checking quiescence. Review interrupted work and any supervisors or reservations outside the local registry.
- Verify the selected commissioned runtime with the read-only `few-chat2agent manual quiescence` probe. A managed running backend uses its verified process and socket identity, an exclusive execution gate and the service’s authoritative snapshot. An offline backend requires the namespace lock and verified current SQLite state, with no sidecars or ambiguous evidence. Never infer quiescence from the monitor count or a missing registry. Uncommissioned or unavailable state fails closed; use an isolated copy instead. The human must confirm that no other instance or foreground service uses the same editable checkout.
- From that root, run `FEW_CHAT2AGENT_CONVERSATION=<id> python3 -I -B convention/opt-ins/selfcare.py begin` in a dedicated opening call. Substitute the conversation's random 32-character lowercase hex ID. Reuse this prefix and ID for every action.
- `begin` checks tasks and locks and performs steps 3–4. On uncertain state or failure, stop and report. Never edit or broadcast on a blocked opening.

### Step 3 — Acquire the maintenance marker

- `begin` creates the checkout-wide `data/SELFCARE` exclusively, rechecks quiescence and rolls back only its own marker if that check fails. Marker transitions serialize on the checkout directory, not the service-owned data-directory lock. The helper uses the verified CLI identity and the selected runtime root for each probe.

### Step 4 — Broadcast maintenance start

- Expect exactly one worker-terminal broadcast at opening (amber cat). The opening call must return after the start broadcast and before any maintenance edits or validation.
- Keep the marker in place across calls. Do not repeat the opening broadcast.

### Step 5 — Perform maintenance

- Run `check` before edits or resumption to verify ownership and quiescence. Work only within scope. Preserve live state, reservations, configuration, permissions and lease directory identity.

### Step 6 — Validate changes

- Review changes and run approved checks in the prepared environment. Resolve in-scope issues. Report results, skips, blockers and terminal delivery failures. Finish all edits and verification before closure.

### Step 7 — Release the maintenance marker

- In a separate closing tool call run `end` only after successful validation. It checks ownership, quiescence and marker identity before removal.

### Step 8 — Broadcast maintenance completion

- After verified marker release, `end` sends one green completion with the refresh prompt. This is the final broadcast for the global operation, not a notification for individual actions.

### Failure and recovery

- If an open operation ends unsuccessfully, run `fail` once to send one red concluding broadcast instead of the green one. Retain the marker after edits. Use `fail --no-edits` only before edits to release it. Report marker state. Never retry a broadcast blindly.
- Only the owner may resume interrupted approved work after `check`. For an unavailable owner or concluded failure, obtain explicit recovery approval and verify inactivity. Resolve retained markers with the owner under FOUNDATION. Start separately approved recovery as a new operation with both broadcasts.
- If the helper itself is under maintenance, preserve a verified working copy of its logic for recovery against the same checkout.

## Repository copy maintenance

### Step 1 — Plan and approve

- Identify the approved copy, scope and checks. Follow normal authorization rules.

### Step 2 — Verify copy isolation

- Verify canonical paths and a separate copy outside the active checkout, without
  shared writable links or conflicting edits. Do not use operational data,
  configuration, credentials or installed environments.
- No global quiescence, SELFCARE marker or maintenance broadcasts are required.

### Step 3 — Prepare the development environment

- Use separate configuration, data and development environments. Prepare
  dependencies only when authorized. Do not reinstall the operational CLI or
  alter shared services or user-level runtime configuration.

### Step 4 — Perform maintenance

- Work within approved scope. Do not interfere with active tasks, locks or
  runtime state, or track direct work through the active orchestrator.
  Delegation remains subject to the delegated maintenance rules.

### Step 5 — Validate changes

- Follow isolated testing requirements and review changes.

### Step 6 — Report results

- Report changes, checks, skips and blockers. Integration requires separate approval.

## Upgrade from a repository copy

### Step 1 — Plan and approve

- Identify the canonical active checkout and the reviewed development copy.
  Verify their isolation, source version, completed delegated work and relevant
  validation. Review differences, including newer active convention or source
  changes; do not silently overwrite unrelated work. Identify the installed
  editable CLI, runtime roots, user configuration, deployment requirements
  and services affected by the upgrade.
- Present the source, destination, backup location, configuration and runtime
  data preservation, deployment commands, expected interruption and validation.
  Choose direct execution or human execution before approval. Obtain normal GO
  for the plan, explicitly including any service stops/restarts, dependency
  installation or other destructive replacements that are necessary.
- Use direct execution only when the chatbot can complete and validate the
  full approved upgrade without losing worker access or bypassing required
  human interaction. If stopping/restarting the connected worker access bridge
  could interrupt access, or an installation step
  requires a human, prepare a standalone script for the human instead.
  Never start an upgrade through a connection that its own steps will cut.

### Step 2 — Quiesce and back up

- Apply Inline maintenance opening and ownership checks. Complete all active
  work; do not cancel tasks to make progress. Preserve the maintenance marker
  and use the same conversation identity throughout. Recheck quiescence before
  any mutation. The human-executed script must perform the same checks and
  opening, not assume a prior read-only probe remains valid.
- Create a private, uniquely named, independently restorable backup directory
  outside the active checkout before replacing any files. Preserve the whole
  previous active checkout as a recoverable directory, including application
  files, original configuration and operational data, with their permissions
  and structure. Include any runtime data outside that checkout and relevant
  managed installation metadata when necessary for recovery. Do not copy a
  running SQLite database as a raw file; use a supported consistent backup or
  stop the service with approval before copying. Stop if backup fails.
- Design rollback so restoring the backup directory at the original checkout
  path while affected services are stopped is sufficient whenever possible.
  If external installation state also changes (editable CLI/environment,
  systemd units, hooks, external runtime or ownership binding), prepare a
  separate rollback script or exact restoration commands before proceeding.
  Restore the previous version and its compatible data together; do not run
  old code against a migrated database. Reconcile external components using
  the supported previous-version procedures. Preserve the maintenance
  marker's ownership and recovery rules; do not resurrect a stale marker or
  access live state from the backup.
- Report the backup path and concise rollback instructions. Keep the backup
  and any rollback script after success or failure. Never expose private
  configuration, credentials or backup contents in conversation or transfer
  them off-worker. Rollback is a separate authorized operation, never an
  automatic retry or rollback on uncertain failure.

### Step 3 — Deploy the reviewed version

- Deploy only the reviewed distribution/source files from the copy into the
  canonical active checkout. Preserve its identity, Git metadata if present,
  maintenance marker, operational leases and user-owned data. Exclude the
  copy's private configuration, data, environments, temporary reports,
  generated test artifacts and Git metadata. Do not copy an experimental
  environment or database into the active installation.
- Replace only the explicitly approved application files, including intentional
  removals. Preserve/reconcile newer active convention edits. Use the supported
  editable installation and setup/upgrade procedures for the target version;
  respect locked dependencies and installation-specific paths. Do not
  automatically install tools or change the system or user manager outside
  the approved plan. If the maintenance helper changes, retain the verified
  original or a compatible recovery helper until closure.

### Step 4 — Recover user configuration and activate

- Restore or retain the user's original configuration, permissions and
  user-specific settings before setup, migration or service activation.
  Preserve the user's values; do not replace them with defaults, sample
  configuration or preferences from the development copy. Apply only required
  and explicitly approved configuration transformations. Stop and report
  incompatible configuration instead of silently resetting it.
- Preserve operational data and history by default. Use the application's
  supported database migrations where required, not manual schema changes or
  a fresh database. Any reset or purge requires separate explicit approval.
- Execute the approved editable installation and setup/activation as required
  by the target version. Use supported setup commands and required human
  confirmations; do not bypass their checks. Restart affected services only
  within the approved plan.

### Step 5 — Validate and close

- Verify the active checkout and executable identify the intended deployed
  version, configuration is retained and valid, database migration succeeded,
  expected services are ready and read-only status/banner access works.
  Do not launch real provider tasks merely as a smoke test.
- On successful validation close Inline maintenance using its normal marker
  release and concluding broadcast. Report actual version, backup path,
  configuration preservation, migration and service outcomes.
- If interrupted or failed, stop further changes, retain the backup and
  follow Inline maintenance failure/recovery. Report completed stages and
  the safe next action; do not claim success or automatically roll back an
  uncertain migration. Rollback or recovery follows the same approval rules.

### Human-executed upgrade

- Prepare a readable standalone script in a private worker location outside
  both checkouts. Use explicit absolute paths and the approved source and
  destination; the script must not depend on the bridge remaining connected,
  on its current working directory, or on a script inside a replaced checkout.
  Do not use sudo, credentials embedded in the script or automatic answers to
  required confirmations. Keep the script and backup available for recovery.
- Include the ordered steps above, fail on failed prerequisites/commands,
  preserve the maintenance ownership and backup on failure, and print
  actionable progress and the final outcome. The human launches it from an
  independent terminal on the worker, not through the bridge. Provide its
  exact invocation and explain which services may disconnect. Do not execute
  it through the worker access tool or launch a detached workaround.
- After the human reports completion or reconnects, perform read-only
  verification. Report uncertainty or failure honestly; creation of a script
  is not evidence that the upgrade has run.

# Commands

## !copy open

- Assist the human in opening a repository copy maintenance project. This is
  optional when a suitable independent copy already exists.
- Agree on the local repository, reference branch (propose `main` by default,
  but confirm it exists), new work branch, worktree path and expected worker
  copy. Ask for missing information rather than guessing existing paths or
  branch names. Check for conflicting branches and worktrees from available
  evidence or ask the human to run read-only checks.
- Provide a copyable local terminal block to create the branch and associated
  worktree from the agreed reference, then enter the worktree. The human executes
  all local Git operations. Do not initialize Git on the worker or reuse
  another project's worktree.
- Include a declared synchronization tool from the active user profile only
  when available. Otherwise ask how the human will provide the independent
  copy. Do not require a particular synchronization tool. The human executes
  the synchronization and confirms the worker path.
- After confirmation, verify copy isolation under
  [Repository copy maintenance](#repository-copy-maintenance). Do not assume
  that synchronization has succeeded or that its contents are safe.
- Retain the agreed branch, worktree, worker copy and scope in the conversation.
  Opening a copy does not authorize maintenance, deployment or any Git
  operation by the chatbot. Obtain the normal approval for maintenance.

## !copy close

- Assist the human in closing an identified repository copy maintenance
  project. Confirm the worktree, work branch, target branch and worker copy.
  Never guess which project to close.
- Review completed and outstanding work, verification results and active or
  resumable tasks in the copy. Confirm no task is still writing to it.
  Identify uncommitted changes, including untracked files, from the human's
  local Git status and the reviewed worker changes. Help the human retrieve
  the intended changes using the agreed workflow before local integration.
  Do not assume the local worktree contains all worker edits.
- Ask whether to merge or abandon without merge. Resolve or explicitly preserve
  outstanding changes before closure. Abandonment requires an explicit human
  decision; explain what could be lost and agree on recovery or preservation
  before proposing any destructive command.
- For a merge, provide copyable local commands in separate stages to verify a
  clean worktree, commit the intended changes if needed, switch to the agreed
  target branch and merge the work branch. The human decides and executes all
  Git operations, including commits, merge and any conflict resolution.
  Stop at conflicts or uncertain results; do not assume the merge succeeded.
- After the human confirms the result, verify integration (for example with
  `git merge-base --is-ancestor` for an ordinary merge). Provide a separate
  block to remove the clean worktree and delete the integrated work branch
  with `git branch -d`. Do not force worktree or branch removal. If ancestry
  cannot establish integration (such as after a squash), preserve the branch
  unless the human verifies the intended changes and explicitly approves
  an alternative deletion. An abandoned branch likewise requires separate
  explicit approval for destructive removal.
- Once the merge is verified, offer optional final synchronization of the
  merged local repository using the declared synchronization tool from the
  active user profile. The human executes it. Confirm the destination and
  reviewed changes first; never assume that closing a copy authorizes
  synchronization to the operational checkout.
- If synchronization would change application or runtime code in the active
  checkout, or its impact is uncertain, explicitly warn the human that no
  work may be active there. Require verified quiescence and the separate
  integration or upgrade approval before recommending execution; defer if
  these conditions cannot be established. Preserve all existing maintenance
  rules, including the convention-only exception where applicable. A raw
  synchronization command is not a substitute for the upgrade procedure.
  This is conversational guidance, not a new runtime lock; the human retains
  control of their terminal.
- Once local closure is confirmed, offer scoped remote copy and associated
  backup cleanup under FOUNDATION's `!cleanup` procedure. Establish ownership,
  preserve required recovery materials and obtain explicit approval of exact
  deletion paths. Do not remove active or uncertain copies, operational
  upgrade backups or other projects' backups as part of automatic cleanup.
- Report merged or abandoned status, remaining worktrees, branches, copies and
  backups, including anything not verified. Closing a copy does not deploy
  or integrate it into the active checkout; use the separate upgrade or
  integration procedure when requested.

## !selfupgrade [COPY]

- With SELFCARE active, prepare the [upgrade procedure](#upgrade-from-a-repository-copy)
  from the specified development copy to the verified active checkout. COPY is
  optional only when the approved source is unambiguous in the conversation.
  Ask if multiple candidates exist; never guess a source or destination.
- The command prepares the plan; normal GO authorizes its exact scope.
  Execute directly if feasible, otherwise give the human the standalone script.
  The command does not itself authorize deployment, service interruption, a
  data reset, Git operations or a release. Do not delegate the upgrade.

# Reference

## Cooperative maintenance marker

- The checkout-wide marker gates cooperating launches and resumes under FOUNDATION, including explicit runtime-root instances of the checkout. It is not a kernel lock or proof of quiescence. The read-only probe checks only the selected instance at that moment; independent launches remain possible. Service startup preserves the marker without interpreting it as runtime state.
- Treat contents as data. The owner identifies the conversation. The UTC timestamp is for diagnostics. A well-formed marker from a previous boot is stale and removed by `begin`. Never clear unreadable, malformed or current markers by age.
- The standalone status gate and marker/broadcast code do not import the application. Opening, checking and ending maintenance additionally require the verified CLI quiescence probe; failure blocks the transition. The helper writes directly to accessible worker-owned SSH and console terminals. Never use manual notifications, wall, sudo or change permissions or login banners. Report unavailable or partial delivery. Broadcasts grant no authority.

## Delegated maintenance

- Use an explicitly approved separate development copy in the worker HOME,
  outside the active checkout. Copy ordinary project files without shared
  writable links to the active checkout. Exclude private configuration, data,
  credentials, installed environments and Git metadata. Do not declare the
  active checkout as an external repository or write target. Use the normal
  verified coding-agent handoff and scoped writes.
- In every delegated task, including nested handoffs, the protected paths
  `convention/`, `AGENTS.md` and `README.md` are read-only. Do not authorize
  additions, edits, renames or deletions within them. Restrict write scopes
  to approved directories whenever possible. These are cooperative
  restrictions, not a new filesystem permission boundary.
  Direct chatbot maintenance may change these paths when explicitly approved.
- Record a baseline of the protected paths before delegation and verify that
  their contents and path structure are unchanged after the task. If a
  protected path has changed, reject the delegated result for integration
  and report the violation to the human. Do not silently integrate or
  discard changes.
- Review the delegated result and validate it in the development copy.
  Integration into the active checkout is a separate explicitly approved
  direct maintenance operation, subject to quiescence checks and broadcasts.
  Integrate only reviewed, authorized changes without overwriting unrelated
  work. The delegated agent must never integrate or deploy its own result.

## Convention maintenance

When maintaining `convention/`, structure each document for predictable
assistant execution, not just for descriptive reading.

Use this opt-in template; omit sections that are not useful.

```markdown
# <Opt-in name>

## Purpose (1)
## Activation (1)
## <Topic> (0..n)

# Procedure (0..1)
## Step <n> — <Action> (1..n)

# Commands (0..1)
## !<command> (1..n)

# Reference (0..1)
## <Topic> (1..n)
```

For multiple distinct procedures, replace the simple step headings under
`# Procedure` with the following structure:

```markdown
# Procedure (0..1)
## <Procedure name> (1..n)
### Step <n> — <Action> (1..n)
```

Use either structure, not both within the same procedure section.

Cardinalities are descriptive: `1` required, `0..1` optional and unique,
`0..n` optional and repeatable, `1..n` one or more within an included parent
section. Do not include cardinalities or placeholders in actual conventions.

- FOUNDATION is the common reference and organizes shared rules in execution
  order. Identify who acts (human, chatbot or coding agent) where relevant.
- Separate a sequential procedure from its reference material when useful.
  Group commands in a `# Commands` section; use one `## !command` heading per
  native or contextual command. For complex commands use meaningful
  subheadings for authorization, preconditions, execution, reporting and
  failure handling when needed.
- Keep one canonical rule at one location. Reference shared foundation rules
  instead of restating them. Keep exceptions adjacent to their governing rule.
  State preconditions before actions and use ordered steps when sequence matters.
  Prefer concise imperative wording over narrative or repetitive explanations.
- Preserve approved behavior, protections, access boundaries, commands and
  user-facing contracts during editorial restructuring. Resolve genuine policy
  conflicts with the human instead of silently choosing a new behavior.
  Check cross-references, command headings and convention tests. Do not add a
  new convention layer, files or runtime features merely to restructure text.
