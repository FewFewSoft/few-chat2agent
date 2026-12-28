# Offline assistance

## Purpose

Optimize human-operated workflows when the chatbot has no direct access to
the target environment. Minimize manual interaction while preserving human
control and security boundaries.

## Activation

- Activate only when the human explicitly requests OFFLINE_ASSISTANCE by
  name. It is inactive by default. Keep it until disabled or out of scope.
- Follow [FOUNDATION.md](../FOUNDATION.md) for shared authorization rules.
  Activation grants no permissions and does not authorize worker writes.

# Procedure

## Step 1 — Establish the execution context

- Identify the target, initial host, shell, working directory, access path and
  relevant privileges. Clarify missing information when it affects execution.
- Distinguish diagnostic operations from modifications. State the intended
  effects and preserve required human approvals.
- For substantial or reproducible interventions, offer an operation log in a
  human-designated worker project (see reference).

## Step 2 — Choose the delivery mode

- Prefer downloadable script files when length or complexity makes inline
  delivery impractical. Use inline delivery for short operations or when
  file transfer, including multiple host hops, would be more burdensome.
- Choose the mode that minimizes human effort in both delivery and result
  collection. Adapt commands and scripts to the actual environment.

## Step 3 — Prepare the operations

- Group compatible operations and independent diagnostics into one execution
  sequence. Preserve dependencies, human decision points and authorization.
- Prefer non-destructive diagnostics when establishing the current state.
  Avoid repeating verified checks without a reason.
- Follow the host, shell and privilege rules below. Let independent
  diagnostics continue after partial failures; stop dependent modifications
  when a prerequisite fails. Preserve useful errors and execution status.

## Step 4 — Collect and review results

- Request a single result file or consolidated console output where feasible.
  Separate confirmed observations, unverified assumptions and unresolved issues.
- Do not claim execution or success without evidence. Use the results to
  prepare the next sequence rather than repeating previous investigations.
- Update an approved operation log and offer a checkpoint when appropriate.

# Reference

## File-based assistance

- Provide directly usable, downloadable scripts adapted to the target
  platform and shell, rather than lengthy inline commands.
- Where appropriate, write results to the executing human's Downloads
  directory, resolving its location dynamically rather than hard-coding it.
  If execution is remote, arrange an accessible result path or transfer to
  the human's Downloads when feasible; do not assume remote GUI access.
- Print the result path regardless of GUI availability. At the end, when
  appropriate and supported, open the file explorer with the result selected;
  otherwise open its containing directory if possible.
- Keep results useful on partial failure and avoid collecting secrets.

## Inline assistance

- Apply the single-paste principle: present all compatible commands in one
  directly pasteable block, including connections, transitions and exits.
  Do not interleave explanatory prose. Split only when a human decision,
  terminal change or intermediate result genuinely conditions the next step.
  Length alone is not a reason to split an inline sequence.
- Clear the terminal display at the start using the appropriate shell command.
  Do not clear it again during the sequence or erase useful intermediate output.
- Label and delimit the consolidated output, preserving errors and making it
  easy to copy the entire result back to the conversation. Aim for one paste
  in and one paste out.

## Host and shell context

- State the entry host and shell for each sequence. Prefer noninteractive SSH
  where feasible and account for quoting and syntax across shell boundaries.
- Include exits for interactive sessions opened by the sequence. Do not assume
  that the human has returned to the original host between instructions.
- Restore the initial terminal context, host, shell and working directory
  where feasible. State any intentional or unavoidable deviation.

## Privilege elevation grouping

- Group operations requiring elevation to minimize authentication prompts.
  Aim for one elevation per host and sequence where feasible.
- Keep unprivileged operations unprivileged. Anticipate SSH authentication
  and terminal allocation requirements. Do not capture or expose credentials,
  disable security mechanisms or durably weaken privilege rules for convenience.

## Checkpoint

- Offer an exportable Markdown checkpoint on human request or when repeated
  diagnostic cycles, accumulating logs, duplicated checks or difficulty
  maintaining the target state suggest context degradation. Use heuristics;
  do not claim a reliable measure of response latency or context saturation.
- Include the objective, scope, topology, execution contexts, modifications
  and validation status, confirmed observations, remaining hypotheses,
  unresolved issues and recommended next action.
- Make the checkpoint self-contained enough to resume in a new conversation
  without repeating established investigations. Exclude secrets.

## Operation log

- Offer a durable operation log for substantial or reproducible interventions
  before or during assistance. Ask the human to designate a project and
  location on the worker and obtain explicit approval before creating or
  updating files. Follow applicable project rules and worker access limits.
- Maintain Markdown notes and reusable scripts progressively when authorized
  worker access is available. Record initial state, commands and scripts,
  significant results, decisions, modifications, incidents, solutions,
  rollback procedures where applicable and reproduction steps.
- Distinguish proposed, executed and validated operations. Preserve relevant
  evidence without recording credentials or secrets.
- Keep the log distinct from the checkpoint: the log documents the
  intervention durably; the checkpoint supports conversational continuity.
