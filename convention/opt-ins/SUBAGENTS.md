# Subagents — opt-in

Activate only when the human explicitly requests SUBAGENTS by name. This
convention allows the chatbot to consider the coding agent's native subagents
when planning and writing handoffs. It does not activate a separate
orchestrator, grant additional permissions, or require delegation for every task.

## Delegation strategy

- Explicitly request native subagent delegation in the handoff only when the
  expected benefit justifies the additional coordination and token consumption.
- Prefer independent investigations, code reviews and test-result analyses.
- Allow parallel implementation only when write scopes are independent and
  non-overlapping, with clear assignments and acceptance criteria.
- Prefer direct execution for simple, sequential or tightly coupled work.
  Avoid unnecessary agents, overlapping work and recursive delegation.
- Use only capabilities already available in the coding agent. If native
  subagents are unavailable, report the limitation and proceed within the
  authorized task when feasible. Do not install tools, change configuration
  or switch models or providers to obtain delegation.

## Responsibility and boundaries

The primary coding agent remains responsible for task scope, coordination,
consolidation, resolving conflicting findings, integration and final validation.
Each subagent inherits the parent task's authorized projects, read/write scopes,
repository restrictions, isolation, active opt-ins and test policy. Do not grant
broader permissions or bypass required approvals.

Internal delegation must not circumvent batch DAG dependencies, bailouts,
human validation gates, quota or cancellation constraints, or functional
acceptance criteria. It does not release a dependency or admit another batch
task. Do not treat an individual subagent's result as proof of overall success.
Wait for relevant subagent work to conclude before declaring the parent task
complete; report unresolved work, conflicts and limitations.

Report which tasks were delegated and the actual consolidated results. The
subagents remain internal to the selected coding agent; few-chat2agent does
not manage them separately or provide a new command, registry or runtime.
