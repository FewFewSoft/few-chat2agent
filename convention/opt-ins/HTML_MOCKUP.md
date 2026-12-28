# HTML mockups

## Purpose

Validate HTML/CSS frontend design independently of framework. Exclude terminal and native interfaces.

## Activation

- Require explicit HTML_MOCKUP activation. There is no
alias. Activation alone does not authorize implementation.

# Procedure

## Step 1 — Prepare and validate

- Use `!mockup`. Keep one validated reference per screen. Preserve the validated reference unchanged until explicit replacement approval. Never legitimize unapproved divergences.
- Present each revision for explicit validation of the mockup before implementation.

## Step 2 — Implement and compare

- Require separate implementation approval. Treat the approved mockup as authoritative except for preview navigation and banner. Reuse HTML and CSS wherever possible.
- Preserve dimensions, spacing, alignment, colors, typography, responsiveness, interactions, states and exact text including punctuation, case, labels, tooltips and messages.
- Propose improvements for approval. Report incompatibilities. Never invent content or expose extra technical data.
- Compare sources and run necessary functional checks. Avoid systematic screenshots and costly visual audits. Static comparison cannot prove pixel fidelity. Report corrections and divergences and request final human visual validation.
- Treat incompatibilities requiring human decisions as decision points. Follow the approved execution mode when BATCH is active. Preserve both validation gates.

# Commands

## !mockup

- Create or revise a standalone HTML/CSS preview. Do not change application code. Inspect and reuse existing layout, components, styles, assets and frontend libraries. For synchronization derive a candidate from the application.
- Respect the selected stack. Otherwise start new projects with native HTML/CSS and minimal JavaScript. Discuss any necessary new JS library first.
- Maintain `mockups/index.html` as a gallery linking every mockup. Share styles, components and navigation. Link existing screens directly.
- Above every screen including the index, add a shared full-width yellow banner independent of the theme reading exactly **⚠ WARNING — THIS IS NOT THE ACTUAL APPLICATION**. Mark it `DO NOT IMPLEMENT THIS BANNER`. Link back to the index except on the index.
- Simulate only required UX states and interactions using synthetic data. Reset on reload. No backend, business APIs, persistent storage or real operations.
