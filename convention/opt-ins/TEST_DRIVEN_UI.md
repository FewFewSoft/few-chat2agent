# Test-driven UI

## Purpose

Protect UI decisions through test-first implementation.

## Activation

- Activate only when the human explicitly requests TEST_DRIVEN_UI by name.
  It is inactive by default. Follow [FOUNDATION.md](../FOUNDATION.md).
  Activation grants no permissions or implementation approval.
- Apply to approved UI changes. No other opt-in is required.

## Scope

- Protect explicitly agreed UI decisions: exact text when specified, component
  presence or absence, meaningful organization, navigation, interactions,
  responsive behavior and UI states, including significant details of a
  validated mockup.
- Test what has been decided, not how it has been implemented. Do not invent
  invariants from preferences, incidental mockup details or autonomous technical
  decisions. Follow preferences without making every preference a test.
- Leave internal architecture, private functions, algorithms and unspecified
  design details to the implementer. Do not require pixel-perfect reproduction,
  arbitrary coverage targets or general business-rule, CLI or API testing under
  this opt-in. Preserve any stricter agreed requirements.

# Procedure

## Step 1 — Identify the UI contract

- The chatbot identifies the relevant approved decisions and reference
  artifacts in the proposal and handoff. Keep the scope concise and identify
  mandatory human decisions through the normal approval rules.
- With SPEC_FIRST or HTML_MOCKUP active, use their approved artifacts and
  preserve their validation gates. Do not treat unvalidated drafts as contracts.

## Step 2 — Prepare contract tests

- The chatbot writes or updates the contract tests directly using the worker
  access tool, within the approved scope and without concurrent coding-agent
  edits, before the corresponding UI implementation. Do not delegate initial
  contract test authoring to the coding agent or its subagents. Reuse existing
  tests that already protect the decisions.
- Use the smallest meaningful assertions and the project's existing test
  infrastructure. Prefer observable structure and behavior; use targeted visual
  regression checks when proportionate and supported.
- Read back the prepared tests and record their protected paths and contents
  before launching dependent tasks. With BATCH active, include direct test
  preparation as a prerequisite in the plan; complete it before launching
  dependent implementation tasks. Preserve normal approval and scope rules.
- In every relevant handoff, identify the approved UI contract and protected
  test files as read-only for the coding agent and any subagents. Require the
  agent to report apparent gaps or mistakes instead of editing these files.
  Allow additional technical tests in separate authorized files.
- When execution is authorized, check the pre-implementation baseline. A new
  test should expose missing or divergent behavior; an existing passing test
  may protect behavior that must remain unchanged.
- Do not introduce new dependencies solely to satisfy this opt-in. If automated
  protection or direct test authoring is impractical, use proportionate
  alternative validation and report the limitation. Do not block unrelated
  work just because a secondary check cannot be automated. Preserve mandatory
  acceptance criteria and approvals.

## Step 3 — Implement and validate

- The coding agent implements freely within the agreed UI contract. Do not
  weaken or remove contract assertions to make the implementation pass.
  Obtain explicit human approval before modifying protected tests. The chatbot
  corrects tests that misrepresent an agreed decision, explains the correction
  and preserves the contract. A change to the agreed contract requires human
  approval.
- Run the prepared tests and relevant declared checks when authorized.
  Respect `!test manual` and all project testing and isolation rules: test
  preparation may continue, but do not execute tests without authorization.
- On review, the chatbot must verify that the protected tests remain unchanged
  from their approved baseline. Report unauthorized modifications as contract
  violations; do not silently accept them or claim verified conformity.
- Report protected UI decisions, test results, alternative verification,
  untested decisions and any remaining divergence. Do not claim unexecuted
  tests passed or treat automated checks as a substitute for required human
  visual validation.
