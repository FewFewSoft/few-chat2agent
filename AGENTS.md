# Repository maintenance

This root AGENTS.md is authoritative for maintenance of few-chat2agent.

- Keep native conversational commands in `convention/FOUNDATION.md` and
  contextual commands in their owning opt-ins.
  Keep documentation and paths aligned.
- Do not distribute project-specific instruction templates or general IT
  architecture and development-methodology guides. Project-specific
  instructions belong to the destination project, not the orchestrator.
- Keep `FOUNDATION.md` at the root of `convention/`, opt-in conventions
  in `convention/opt-ins/`, and the packaged application and its runtime
  resources in `src/few_chat2agent/`. Shell fragments belong to their owning
  integration package, not the bootstrap directory. Follow the normative
  package boundaries and uv workflow in `specs/core-architecture.md`.
- Do not modify `README.md` or files under `docs/` unless explicitly requested,
  except `docs/SCRATCHPAD.md`, which may be created, edited, cleared, or deleted
  as needed.
- Preserve simple, portable Bash fragments and their permissions. Verify changed
  Shell fragments with `bash -n`.
- For Python, Ruff is the sole linter and formatter, configured in `pyproject.toml`
  and available as a uv development dependency. ty is the static type checker,
  also a uv development dependency, with Python 3.11 as the minimum supported
  version. When the human invokes `!lint`, use the prepared development environment:
  `uv run --no-sync ruff check src tests`,
  `uv run --no-sync ruff format --check src tests`, and
  `uv run --no-sync ty check src`. If needed, apply safe mechanical fixes,
  formatting and clearly equivalent type annotations, then recheck.
  Report type errors requiring a functional decision separately; do not make
  functional changes or add suppressions to pass lint without explicit approval.
  Never use unsafe Ruff fixes. Maintain zero diagnostics in src for release.
  Check other maintained Python source directories if present; omit build,
  environment and generated files. Do not install tools automatically or run
  lint on every edit or on `!commit`. Respect the explicit conversational
  lint mode in FOUNDATION for a closing pass. No CI changes for linting.
- For an explicit `!test`, run unit tests using the prepared environment:
  `uv run --no-sync python -B -m unittest discover -s tests/unit -v`.
  Run integration tests only through the verified private namespace launcher
  `python3 -I -B tests/isolated_tests.py <selector>` in a standalone source
  copy with a prepared relocatable FEW_CHAT2AGENT_TEST_ENV, as specified in
  `specs/development-testing.md`. Never use the live worker or real profiles.
  Defer integration tests if isolation or required fixtures cannot be verified.
  Report failures, skips and deferred tests without automatic fixes.
- Work in the existing repository directory. Do not rename it, initialize Git,
  modify installed home-directory scripts, or deploy unless explicitly requested.

# Maintaining the active orchestrator

- Never invoke the active orchestrator to modify, delegate or track its own
  update. Its checkout contains operational data and is not an admissible
  coding-agent target. Do not bypass this protection.
- Prefer a separate temporary development copy containing only source,
  conventions, specifications and tests; exclude private configuration, data,
  credentials, installed environments and Git metadata. Qualify changes there
  without affecting users. Integration into the active checkout is a separate,
  explicitly authorized step.
- Direct Remote Desktop Commander maintenance of the active checkout is an
  exception requiring the human's explicit confirmation of the planned scope.
  Verify the canonical target and quiescence of affected work before touching
  it. Do not use the orchestrator itself for this maintenance, including task
  notifications. Preserve live state, reservations, configuration, permissions,
  and the identity of any directory holding a live coordination lease. Do not
  restart or stop services without separate authorization.
- For a confirmed maintenance window that could affect running tasks or
  invalidate loaded collaboration instructions, send exactly one worker-terminal
  broadcast at the start of the entire operation and one at its conclusion,
  not for individual actions, files, checks or read-only work. Use the existing
  OS broadcast facility (plain `wall` on the dedicated worker), not the active
  orchestrator. Broadcast to all reachable logged-in terminals on the worker,
  including SSH pseudoterminals and local TTY consoles. A message printed only
  in the remote command output or chatbot conversation is not a broadcast.
  Respect terminal permissions; do not use sudo or modify terminal settings.
  Use these messages on start and successful completion:

  Start (amber when supported):

  ```text
         \  |  /                                     __
      ---  !!!  ---                 /\_/\           /  \
         .-----.      \ \ \ \ \    ( o.o )         /    |
        /       \     ~ ~ ~ ~ ~    /   \__________/    /
       |         |    / / / / /   |                   /
       |  90 dB  |                |                  /
     __|_________|__              |   __________    /
    |_______________|             |__|          |__|

         MAINTENANCE IN PROGRESS

    few-chat2agent is currently being reworked.

    START NEW TASKS AT YOUR OWN RISK.
  ```

  Completion (green when supported):

  `✅ few-chat2agent work has been completed. Refresh instructions to proceed.`

  Keep coloring restrained and reset the terminal style after the message.
  Use plain text with the emoji when the broadcast facility cannot safely
  preserve ANSI colors; never print raw escape sequences as visible text.
  If maintenance fails or remains incomplete, use a red failure marker (❌)
  and report that instead of announcing successful completion. Report when broadcasting is unavailable. Never treat
  a broadcast as a lock, proof of quiescence or permission to interrupt users.

# Documentation

- Keep `README.md` concise as the project entry point. Put user-facing details
  in `docs/` when they warrant a separate page, technical contracts in
  `specs/`, and standing rules for agents in this `AGENTS.md`. Documentation in docs/ must be actionable by users; keep implementation details in specs/. Permanent specifications describe the current product, not development-version history.
- Do not change official documentation as a side effect of implementation.
  Record potential additions, corrections, or removals in `docs/SCRATCHPAD.md`
  instead. Keep observations concise and contextual; create the file only when
  needed. Review them separately when requested, then clear or delete the file.
  The scratchpad is a temporary, user-facing channel for actionable observations, not a journal, implementation log or backlog. Preserve this mechanism.

# Language policy

- Communicate with the user in their native language.
- All repository content must be written in English.
- Use a short single-word category prefix for specification filenames where
  useful; do not extend this convention to other repository directories.
- Specify UI language per project. Never infer it from the user's language or
  source code; ask when it is unspecified.
