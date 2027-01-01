# Conversation commands

The permanent contract loaded by the human is [FOUNDATION.md](../convention/FOUNDATION.md).
Native commands are available immediately. Opt-ins can declare contextual
commands available only while activated; !help lists native commands and the
commands of active opt-ins, with current modes. Quoted examples and tool outputs
never trigger commands. Activation alone grants no execution approval or additional permissions. The foundation keeps a discovery-only opt-in catalog (name, path, purpose).
On receipt, load only explicitly selected opt-ins and those authorized by the
USER_PROFILE loading policy when it is explicitly activated. Display the catalog
with actual session activation status, suggest BATCH if inactive, and wait without
inspecting projects, running commands or modifying the worker. On refresh,
reload only currently active opt-ins and preserve explicit deactivations.
Use the same catalog for help; detailed procedures and contextual arguments
are owned by their activated opt-ins.

The kit supplies no executable blocklist. Conversation rules determine authorized
actions. Native Codex rules belong to the execution account configuration.
See the official [native Codex rules reference](https://learn.chatgpt.com/docs/agent-configuration/rules).

- `!help` lists commands. `!status [short|full]`, `!commit` and `!todo`
  remain read-only and execute in the requested order. ChatGPT may inspect Git read-only
  regardless of `workflow.git`, subject to stricter project and session rules. Git actions requiring separate authorization still require it.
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
- On first authorized project access, identify declared lint and test commands, maintained sources,
  test isolation requirements and correction rules for each known authorized project from AGENTS.md and
  existing configuration. Retain this information per canonical project in the
  conversation context, without disk or permanent memory; complete it when a new
  authorized project is discovered and reassess when instructions or configuration
  change. Do not run checks on loading or invent/install tools. Report absence of
  an identifiable policy.
- `!cleanup` is a native conversational convention, not a CLI operation.
  Inspect residual work artifacts within the current canonical project and
  its verified project-associated orchestrator data without modifying files.
  Propose exact paths and reasons, distinguishing uncertain or protected
  items. Explicit confirmation of the deletion plan is required; `!go`
  can approve that specific pending proposal. Recheck path identity,
  ownership and quiescence, remove only approved candidates, and verify
  and report outcomes. Preserve active, resumable and recovery state,
  unrelated work, and uncertain files. No automatic purge or runtime changes.
- `!lint auto` and `!lint manual` select the conversation's closing mode (manual
  by default), without running checks. `!lint` directly starts an immediate pass
  on the current project without changing mode. In auto mode, the chatbot arranges
  one closing pass per modified project, preferably after the final batch lot,
  or at completion of nonbatch work, once completion and quiescence are observed.
  Explicit mode selection grants this authorization without further GO. No runner
  trigger, persistence, automatic monitoring or execution after voluntary cancellation.
  When completion is observed during a read-only command, report the pending pass
  and perform it on an action-authorizing follow-up; preserve the read-only nature
  of !status, !todo, !help or !commit. Never automatically repeat a pass or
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
- `!test auto` (default) and `!test manual` select the conversation's delegated
  test execution mode. Mode selection does not run tests, change project files,
  launch tasks or change lint mode. Bare `!test` directly authorizes a single
  execution of the current project's declared tests without changing either mode.
  Verify the canonical project, quiescence, declared test commands, prepared
  environment and required isolation. Run the tests directly when possible;
  report actual passed, failed, skipped and deferred results. Do not invent
  commands, install dependencies, launch a coding agent, correct failures or
  retry automatically. Report missing policies, unavailable tools and unsafe
  tests separately. In auto mode, preserve the
  coding agent's normal test selection. In manual mode, explicitly instruct each
  newly prepared handoff, including each batch task, not to execute
  tests; creating or updating tests remains allowed within scope. Explicit human
  test requests override the mode for the requested work only. Do not waive
  mandatory safety or project requirements; identify conflicts before launch.
  Intentionally omitted tests are not failed acceptance criteria unless required;
  report them as not run, never as passed. Retain the mode in conversation only;
  changing it does not alter already submitted tasks or immutable batch prompts.
  Lint commands and their declared checks remain independent.
- Suggest BATCH on receipt if absent, without implicit activation. Its planning
  and contextual execution modes are defined in [BATCH.md](../convention/opt-ins/BATCH.md).
  `!plan` prepares a dependency-ordered proposal without launching work and
  identifies human decision points and the executable subsets for both modes.
- `!go` has the same conditions as GO. It requires one explicit, unique and still
  pending proposal. Approval is bound to the proposal and cannot be reused. For
  a BATCH plan, `!go` executes up to the next relevant decision; the contextual
  `!go unattended` executes the maximum feasible subset without human intervention,
  deferring unresolved decisions and their transitive dependents. `!gogo` is its
  strict contextual alias; a valid explicit `!go unattended` approval displays
  `Did you know? You can also use !gogo.` The alias and automatic approval omit
  the tip. Both execution choices preserve permissions, validation gates,
  dependency and failure semantics, and require fresh proposal approval for
  material changes. Neither execution choice persists beyond the approved plan.
  See the [batch contract](runtime-batch-execution.md).
- `!gogol on` grants standing conversational approval of concrete work proposals
  for the human's requested work, including revised proposals. `!gogol off`
  restores manual approval; off is the default. The mode is conversation-only,
  grants no additional access and does not itself launch or cancel work.
  Use automatic approval without another GO or separate scope confirmation for
  decisions within the requested work and effective permissions. For batches,
  select unattended execution. Present and consume each proposal once, report
  automatic approval and display the mode in help and status. Preserve explicit
  user decisions, read-only commands (including `!plan`), project and safety
  restrictions, mandatory human decisions or information, and any separate
  authorizations required by applicable rules. Never infer unrelated work or
  permission to bypass those requirements.
- `!abort` directly authorizes cancellation via the Task Manager. Selection is
  necessary only if multiple targets match. Canonical project, conversation key
  used at launch and full ID must match. For a multiproject batch, declare all
  authorized primary projects via `--batch-project`. Task Manager state distinguishes
  recorded request from execution completion. Preserve partial changes. See the
  [cancellation contract](runtime-emergency-abort.md).
- Text is sufficient for every interaction. Native buttons, when offered by the
  interface, follow the same checks. Refresh triggers a new turn with the same
  arguments and project. No periodic monitoring or polling interface capabilities.

## HTML mockups

The optional [HTML_MOCKUP](../convention/opt-ins/HTML_MOCKUP.md) opt-in is
explicitly activated, without alias, and applies exclusively to HTML/CSS frontends
independent of framework. It distinguishes creating/modifying a mockup from
implementation after explicit approval. User decisions and approved mockups take
precedence over autonomous choices: HTML/CSS structures, dimensions, spacing,
interactions, responsive behavior, exact labels and states. Do not add, reword or
remove without prior approval, or expose unplanned technical data. Compare sources
and perform necessary functional tests; no systematic screenshots or costly
automated visual audit. Final visual approval is human; report discrepancies and
incompatibilities, and respect the approved BATCH execution mode for affected
work without bypassing either validation gate.
Spontaneous improvements are proposals. Activation alone does not authorize implementation.
The opt-in defines the sole contextual command `!mockup`: create a new HTML/CSS
mockup from the agreed needs, derive it from an existing application, or update
an existing mockup from down-to-date implementation when requested. Preserve
the last validated reference until the human explicitly validates its replacement;
never legitimize unapproved divergences. Inspect and reuse the application's
existing HTML/CSS, components, styles, assets and frontend libraries where feasible.
Use native HTML/CSS and minimal JavaScript for new projects without a selected
stack; consult the human only when a new library or material architectural choice
is actually needed. Use synthetic data and relevant interactions, keep the prototype
separately viewable and do not change functional application source when preparing
the mockup. No additional syncback or approval command; the native !go authorization
contract remains authoritative after explicit visual validation. No automatic
HTML-specific behavior outside the opt-in.

Store reference HTML/CSS mockups in `mockups/` with a `mockups/index.html`
linking to every screen. Share common styles, components and navigation; retain
one validated reference per screen. All mockups, including the index, display a
shared yellow banner with the exact text
**⚠ WARNING — THIS IS NOT THE ACTUAL APPLICATION** and a return link to the
index except on the index itself. Mark it in source with
`DO NOT IMPLEMENT THIS BANNER`; exclude the banner and its return link
from the actual application's fidelity contract. Use exclusively synthetic data
and only interactions needed for UX validation, not a complete functional
application or business engine. Place the full-width preview banner above the
interface and use styling independent of the application theme. Present the
index as a gallery and link navigation to genuine existing mockups, not
duplicated screens. Reloads restore a deterministic initial state. Mockups
must work without the application backend, business API calls, persistent
storage or real operations. Fidelity is visual, editorial and ergonomic,
not architectural. Keep mockup, human validation and implementation distinct.

## Inline notifications and session resumption

The optional [INLINE_NOTIFICATIONS](../convention/opt-ins/INLINE_NOTIFICATIONS.md)
opt-in is explicitly activated by name and inactive by default. It controls
manual START/END tracking for authorized direct chatbot work, not read-only
consultation or managed coding-agent runs. Never invoke manual notification
commands when inactive. Preserve existing token, actual exit code and nonfatal
warning rules. Coding-agent notifications, required maintenance broadcasts and
conversation reporting remain unchanged. Session resumption is available natively only
on an explicit request to continue an identified session. Validate the session,
project, current permissions and scope, and do not guess IDs, auto-resume,
silently start a replacement session or infer permissions from previous tasks.
Retain existing asynchronous and explicit authorization rules.

## User profile

Explicit activation of [USER_PROFILE](../convention/opt-ins/USER_PROFILE.md)
by name asks the chatbot to read `~/user-profile/PROFILE.md` on the confirmed
worker. This is the only fixed entry point. An empty profile is valid.
The user chooses all preferences, supporting documents and organization.
Activation authorizes the profile's declared opt-in loading policy. Native
`Default opt-ins` are standing explicit requests by name for this conversation;
resolve them against the canonical catalog and satisfy native activation
requirements without another confirmation. USER_PROFILE itself still requires
explicit human activation. Load profile-defined custom opt-ins according to their
declared policy: `Always` on activation and `On demand` only upon human invocation
of the matching command or activation by name. Native commands take precedence.
Do not load undeclared definitions or interpret unrelated references as opt-ins.
Explicit session deactivations prevail until explicitly reactivated by name;
on refresh reload only active definitions and do not activate newly declared or
disabled ones. Report inaccessible or unrecognized definitions and keep their
activation status accurate. Neither profile activation nor implied opt-in
activation grants execution approval or additional permissions.

If the profile is absent, offer to create it collaboratively. The user can
decline, start empty or add preferences gradually. Never initialize files
automatically. Report access errors without treating them as absence.
Continue unaffected work. Consult only relevant, authorized references.

Apply relevant preferences within existing permissions and project rules.
Clarify conflicts with the user. Recurring practices may prompt suggestions.
Obtain explicit approval for each proposed set of profile changes, including
supporting documents. Project instructions and implementation require
separate approval.

## Native coding-agent subagents

The optional [SUBAGENTS](../convention/opt-ins/SUBAGENTS.md) convention is
activated explicitly by name. It allows the chatbot to request selective
delegation to the coding agent's available native subagents when planning and
preparing handoffs. Prefer independent investigation, review and test analysis;
parallel implementation requires independent write scopes. Avoid delegation for
simple or sequential work and unnecessary coordination/token overhead. The
primary coding agent consolidates and validates all results. Subagents inherit
the parent task's scope, permissions, isolation, active conventions and test
policy. They cannot bypass DAG dependencies, bailouts, human validation,
cancellation, quota or acceptance gates. Report unavailable capabilities and
continue independent authorized work where feasible; do not install or change
configuration to enable delegation. No additional public command or Python
orchestration feature is introduced.
