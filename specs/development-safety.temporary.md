# Temporary protection of the operational worker

This specification is mandatory for all Few chat to agent development work. It may be removed only after explicit user approval.

## Scope

- The only writable workspace is /home/codex/few-chat2agent.
- Verify the canonical target path and absence of concurrent tasks before any intervention; no access to Git metadata.
- All other projects, the operational instance and installed services are out of scope. The external operational orchestrator may only be used to delegate and follow tasks through its authorized interfaces.
- Do not disrupt other worker sessions or tasks.

## Prohibitions

- Do not deploy, install globally, or modify installed scripts, services, networking, permissions, user configurations or authentication.
- Do not modify operational state, sessions, locks, receipts, notifications or coordination directories, or the real local configuration.
- Do not stop, restart or signal processes outside explicitly isolated tests.
- Do not use sudo, bypass protections, globally clean temporary files or modify other projects.
- No Git access, including metadata, commits, pushes or branch changes.

## Tests and execution

- Isolate test state, locks, temporary paths and configuration; use fake processes and simulated notifications.
- Never test cancellation or recovery on a real worker session.
- Never start the new orchestrator in an operational context until its effective isolation has been demonstrated and commissioning explicitly authorized.
- Never allow two generations of supervisors to manage shared resources simultaneously. Before any future switch, verify quiescence and preserve protections, locks and unresolved states; a new namespace must never silently bypass existing protections. The actual switch is out of scope.
- Verify isolation preconditions before each test that could have external effects.

## Blockers and reporting

Worker protection takes precedence over task completion. If an operation cannot be isolated with certainty, do not execute it; report the blocker and continue only independent authorized work.
Every handoff must reference this specification and convey its constraints to any delegates. Report deferred tests, assumptions and any incidents observed.
