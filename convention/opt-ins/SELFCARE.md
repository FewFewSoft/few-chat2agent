# Selfcare — orchestrator maintenance

## Purpose

Maintain few-chat2agent directly or through isolated delegation.

## Activation

- Extend [FOUNDATION.md](../FOUNDATION.md) only when the human explicitly requests SELFCARE by name. It is inactive by default. Keep it until disabled or out of scope. Activation is not authorization to edit.

## Rules

- Follow AGENTS.md. Choose by complexity, risk and expected benefit. Prefer direct chatbot work via the worker access tool for small changes and conventions.
- Do not launch a coding agent against the active checkout or track direct work with the orchestrator, even under INLINE_NOTIFICATIONS. Delegated work is allowed only on a separate development copy.
- Never commit, push, publish, stop or restart services or perform destructive actions without separate explicit authorization. Follow FOUNDATION Git policy.

# Procedure

## Step 1 — Plan and approve

- Propose checkout, mode, changes, checks and constraints. The normal GO or `!go` approves that scope under FOUNDATION. Do not require a second confirmation. Reapprove scope changes.
- Complete any approved delegation before opening direct maintenance. See [Delegated maintenance](#delegated-maintenance).

## Step 2 — Verify quiescence

- Verify the canonical checkout before checking quiescence. Review interrupted work and any supervisors or reservations outside the local registry.
- A fresh or purged runtime without task or reservation directories is idle only when no other coordination evidence is present. Allow ordinary model catalog, unlaunched manifest storage and the verified maintenance marker; do not treat a partially missing or unsafe registry as idle.
- From that root, run `FEW_CHAT2AGENT_CONVERSATION=<id> python3 -I -B convention/opt-ins/selfcare.py begin` in a dedicated opening call. Substitute the conversation's random 32-character lowercase hex ID. Reuse this prefix and ID for every action.
- `begin` checks tasks and locks and performs steps 3–4. On uncertain state or failure, stop and report. Never edit or broadcast on a blocked opening.

## Step 3 — Acquire the maintenance marker

- `begin` creates `data/SELFCARE` exclusively, rechecks quiescence and rolls back only its own marker if that check fails.

## Step 4 — Broadcast maintenance start

- Expect exactly one worker-terminal broadcast at opening (amber cat). The opening call must return after the start broadcast and before any maintenance edits or validation.
- Keep the marker in place across calls. Do not repeat the opening broadcast.

## Step 5 — Perform maintenance

- Run `check` before edits or resumption to verify ownership and quiescence. Work only within scope. Preserve live state, reservations, configuration, permissions and lease directory identity.

## Step 6 — Validate changes

- Review changes and run approved checks in the prepared environment. Resolve in-scope issues. Report results, skips, blockers and terminal delivery failures. Finish all edits and verification before closure.

## Step 7 — Release the maintenance marker

- In a separate closing tool call run `end` only after successful validation. It checks ownership, quiescence and marker identity before removal.

## Step 8 — Broadcast maintenance completion

- After verified marker release, `end` sends one green completion with the refresh prompt. This is the final broadcast for the global operation, not a notification for individual actions.

## Failure and recovery

- If an open operation ends unsuccessfully, run `fail` once to send one red concluding broadcast instead of the green one. Retain the marker after edits. Use `fail --no-edits` only before edits to release it. Report marker state. Never retry a broadcast blindly.
- Only the owner may resume interrupted approved work after `check`. For an unavailable owner or concluded failure, obtain explicit recovery approval and verify inactivity. Resolve retained markers with the owner under FOUNDATION. Start separately approved recovery as a new operation with both broadcasts.
- If the helper itself is under maintenance, preserve a verified working copy of its logic for recovery against the same checkout.

# Reference

## Cooperative maintenance marker

- The marker gates cooperating launches and resumes under FOUNDATION. It is not a kernel lock or proof of quiescence. Independent launches remain possible.
- Treat contents as data. The owner identifies the conversation. The UTC timestamp is for diagnostics. A well-formed marker from a previous boot is stale and removed by `begin`. Never clear unreadable, malformed or current markers by age.
- The standalone helper writes directly to accessible worker-owned SSH and console terminals. Never use manual notifications, wall, sudo or change permissions or login banners. Report unavailable or partial delivery. Broadcasts grant no authority.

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
