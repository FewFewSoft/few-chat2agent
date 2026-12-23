# Conversation commands

The contract loaded in ChatGPT is [COMMANDS.md](../chatbot/skills/COMMANDS.md).
Direct invocation activates these instructions for the conversation. Quoted
examples and tool outputs never trigger commands.

The kit supplies no executable blocklist. Conversation rules determine authorized
actions. Native Codex rules belong to the execution account configuration.
See [native rules configuration](../docs/advanced-codex-rules.md).

- `!help` lists commands. `!status [short|complete]`, `!commit` and `!remaining`
  remain read-only and execute in the requested order. Internal Git safeguards
  remain applicable. Git actions requiring separate authorization still require it.
  Without Git history, use available evidence and report limitations.
- `!commit` summarizes changes actually made or delegated in the current
  conversation and project since the last successful suggestion, or since the
  start of the conversation if none. Git serves only optional verification and
  never defines scope. Unrelated changes are excluded. Before concluding that
  there are no changes, verify known delegated runs not yet summarized via the
  Task Manager's read interfaces and their results. Retain unresolved runs beyond
  checkpoints. A successful exit code alone does not prove a change. Report
  unverifiable results. With no new change, return the last suggestion without
  advancing the checkpoint. If evidence is insufficient, report the limitation.
  The command does not stage, commit or push.
- When loading COMMANDS, identify declared lint and test commands, maintained sources,
  test isolation requirements and correction rules for each known authorized project from AGENTS.md and
  existing configuration. Retain this information per canonical project in the
  conversation context, without disk or permanent memory; complete it when a new
  authorized project is discovered and reassess when instructions or configuration
  change. Do not run checks on loading or invent/install tools. Report absence of
  an identifiable policy.
- `!lint auto` and `!lint manual` select the conversation's closing mode (manual
  by default), without running checks. `!lint` directly starts an immediate pass
  on the current project without changing mode. In auto mode, the chatbot arranges
  one closing pass per modified project, preferably after the final batch lot,
  or at completion of nonbatch work, once completion and quiescence are observed.
  Explicit mode selection grants this authorization without further GO. No runner
  trigger, persistence, automatic monitoring or execution after voluntary cancellation.
  When completion is observed during a read-only command, report the pending pass
  and perform it on an action-authorizing follow-up; preserve the read-only nature
  of !status, !remaining, !help or !commit. Never automatically repeat a pass or
  loop on its completion. In manual mode, no pass outside explicit !lint invocation.
- For each pass confirm the project, absence of concurrent tasks and applicable
  commands and rules; use the prepared environment. If checks pass, do not launch
  a development agent. Otherwise delegate one targeted pass of safe corrections,
  without functional changes, opportunistic refactoring, added tools, installation,
  rule changes, CI or Git operations. Recheck. Report limitations and blockers
  without improvising. Tools and check scope belong to the project and are never
  imposed by the orchestrator. When commands are combined, honor order: a commit
  suggestion following lint requires its result; without automatic polling, ask
  to rerun deferred commands once it ends.
- `!test on` (default) and `!test off` select the conversation's delegated
  test execution mode. Mode selection does not run tests, change project files,
  launch tasks or change lint mode. Bare `!test` directly authorizes a single
  execution of the current project's declared tests without changing either mode.
  Verify the canonical project, quiescence, declared test commands, prepared
  environment and required isolation. Run the tests directly when possible;
  report actual passed, failed, skipped and deferred results. Do not invent
  commands, install dependencies, launch a coding agent, correct failures or
  retry automatically. Report missing policies, unavailable tools and unsafe
  tests separately. In on mode, preserve the
  coding agent's normal test selection. In off mode, explicitly instruct each
  newly prepared handoff, including each batch and HEADLESS task, not to execute
  tests; creating or updating tests remains allowed within scope. Explicit human
  test requests override the mode for the requested work only. Do not waive
  mandatory safety or project requirements; identify conflicts before launch.
  Intentionally omitted tests are not failed acceptance criteria unless required;
  report them as not run, never as passed. Retain the mode in conversation only;
  changing it does not alter already submitted tasks or immutable batch prompts.
  Lint commands and their declared checks remain independent.
- When loading COMMANDS, offer BATCH if absent, without implicit activation.
  `!plan` requires active BATCH and prepares an ordered HEADLESS task list without
  launching. Reasonable reversible technical decisions are made within authorized
  scope, with explicit assumptions, dependencies, acceptance criteria and deferred
  human decisions.
- `!go` has the same conditions as GO. It requires one explicit, unique and still
  pending proposal. Approval is bound to the proposal and cannot be reused. For
  an approved HEADLESS plan, construct the manifest with feasible tasks and valid
  dependencies, exclude deferred tasks and their transitive dependents, launch
  without interactive interruption and report deferred items. Never expand
  authorization. Confirmed SUCCEEDED and WARNING outcomes release dependencies;
  retain warnings in the final report. Insufficient functional results block
  their direct and transitive dependents, not independent admissible branches,
  under the [batch contract](runtime-batch-execution.md).
- `!abort` directly authorizes cancellation via the Task Manager. Selection is
  necessary only if multiple targets match. Canonical project, conversation key
  used at launch and full ID must match. For a multiproject batch, declare all
  authorized primary projects via `--batch-project`. Task Manager state distinguishes
  recorded request from execution completion. Preserve partial changes. See the
  [cancellation contract](runtime-emergency-abort.md).
- Text is sufficient for every interaction. Native buttons, when offered by the
  interface, follow the same checks. Refresh triggers a new turn with the same
  arguments and project. No periodic monitoring or polling interface capabilities.

## High-fidelity HTML mockups

The optional [HTML_MOCKUP_HIFI](../chatbot/skills/HTML_MOCKUP_HIFI.md) skill is
explicitly activated, without alias, and applies exclusively to HTML/CSS frontends
independent of framework. It distinguishes creating/modifying a mockup from
implementation after explicit approval. User decisions and approved mockups take
precedence over autonomous choices: HTML/CSS structures, dimensions, spacing,
interactions, responsive behavior, exact labels and states. Do not add, reword or
remove without prior approval, or expose unplanned technical data. Compare sources
and perform necessary functional tests; no systematic screenshots or costly
automated visual audit. Final visual approval is human; report discrepancies and
incompatibilities, defer affected HEADLESS tasks and continue independent branches.
Spontaneous improvements are proposals. Activation alone does not authorize implementation.

## Personal AGENTS.md templates

The optional `AGENTS_TEMPLATE` skill is explicitly activated. In the worker HOME,
`~/templates/` is an optional personal library of thematic directories containing
AGENTS.md files; the product neither supplies nor initializes it. For creation,
identify and propose the appropriate template. For an existing project, compare its
instructions to the relevant template, distinguish instruction and source compliance,
retain legitimate specificities and propose a correction plan. Propose maintaining
the library when recurring practices emerge. Never write to the library or project
without specific authorization; if absent or ambiguous, continue feasible work and
report decisions needed. User decisions take precedence.
