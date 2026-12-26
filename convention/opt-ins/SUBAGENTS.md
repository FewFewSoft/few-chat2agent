# Subagents

## Purpose

Consider native coding-agent subagents for work that benefits from parallelism.

## Activation

- Activate only when the human explicitly requests SUBAGENTS by name.

## Rules

- Request delegation in the handoff only when benefits justify coordination and tokens. Prefer independent investigations, reviews and test analysis.
- Parallel edits require independent, non-overlapping scopes, clear assignments and acceptance criteria. Avoid recursive delegation and keep simple or tightly coupled work direct.
- Use available capabilities only. If unavailable, report and continue where feasible without installing tools, changing configuration or switching models or providers.
- Inherit the parent task's authorized projects, access, isolation, opt-ins and test policy. Subagents must not circumvent batch DAG dependencies, bailouts, human validation gates, quota, cancellation or acceptance criteria. Their results cannot admit tasks or release dependencies.
- The primary coding agent remains responsible for coordination, scope, conflict resolution, integration and final validation. Wait for relevant work and report delegated tasks, consolidated results, conflicts and limitations. No separate orchestrator tracking.
