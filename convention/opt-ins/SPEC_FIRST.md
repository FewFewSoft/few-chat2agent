# Specification first

## Purpose

Integrate agreed specifications before dependent implementation.

## Activation

Activate this opt-in when the human explicitly requests SPEC_FIRST. Keep it
active throughout the current conversation, including workspace changes,
until explicitly deactivated. Activation alone authorizes no edits or launches.

## Workflow

When an authorized implementation requires new or changed specifications:

- Identify the applicable project instructions and specification files.
- Resolve material design decisions with the human before integration.
- Write or update the agreed specifications directly through Remote Desktop
  Commander. Do not delegate their authoring or integration to the coding agent.
- Read back the changes and verify them against the agreed scope before
  launching any dependent implementation, including batches and resumed tasks.
- Reference the integrated specifications in each relevant implementation
  handoff. Require coding agents to follow them and report conflicts or gaps rather
  than silently changing them. Carry this constraint into nested handoffs.
- Coding agents may change specifications only with explicit human authorization.
- If required integration or verification cannot be completed, report the
  blocker and do not delegate the dependent implementation.

## Rules

Do not create specifications unnecessarily for tasks that need no specification
change. Respect existing project conventions; if the appropriate location or
scope is unclear, ask the human. Do not edit concurrently with active coding agent tasks.

This opt-in supplements the foundation and other active opt-ins. It does not
override approval, isolation, or repository access constraints.
