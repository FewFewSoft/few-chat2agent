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

- The active orchestrator checkout contains operational data and is not an
  admissible coding-agent target. Never delegate writes to it or bypass this
  protection.
- Delegated maintenance may operate only on a separate development copy
  containing source, public project documentation, specifications and tests;
  exclude private configuration, data, credentials, installed environments
  and Git metadata. In a delegated maintenance task, `convention/`,
  `AGENTS.md` and `README.md` are read-only, including through nested handoffs.
  Report required changes to these paths rather than performing them.
  Integration into the active checkout is a separate, explicitly authorized
  step; never deploy or integrate changes from a delegated task.
- Direct and delegated chatbot maintenance are governed by
  `convention/opt-ins/SELFCARE.md`. Do not stop or restart services without
  separate authorization.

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

# Experimental control plane

- Use FastAPI, Pydantic, Uvicorn and uv. Retain the existing packaged src layout,
  argparse CLI, uv_build, unittest suite, Ruff and ty. Use English CLI output.
- The explicit project exception to generic backend and CLI templates is plain
  sqlite3 for application persistence. Use Alembic for SQL schema revisions;
  SQLAlchemy is limited to the migration environment. No ORM, SQL document
  parsing or implicit destructive migration.
- Keep persistent data in data/, private configuration in conf/, and sanitized
  samples in conf.samples/. Keep API, application rules, persistence and engine
  integrations separate where useful; avoid empty layers and generic frameworks.
- Follow specs/core-control-plane.md for the experimental target architecture.
  Preserve existing safety invariants and identify conflicting legacy specs.
- Test only with private temporary databases, sockets and fake engines. Never
  start or modify operational services, profiles, credentials or runtime data.
- Record decisions, blockers, evidence and remaining work in control-plane-report.md.

- Use tests/runs/<run-id>/ for isolated test artifacts as specified in
  specs/development-testing.md. Process-spawning control-plane tests require
  the private namespace launcher. Never delete artifacts before verified
  descendant termination; preserve failed or uncertain runs.
