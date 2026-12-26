# HTML mockups

## Purpose

Apply exclusively to HTML/CSS frontends, regardless of framework. Native and
terminal interfaces are outside its scope.

## Activation

Activate only on an explicit human request for HTML_MOCKUP. There is no
alias. Activation alone does not authorize implementation.

## Mockup organization and preview

- Use `mockups/` as the reference directory for HTML/CSS mockups, with a
  `mockups/index.html` linking to every mockup.
- Share common styles, visual components and navigation elements. Maintain
  exactly one reference version per screen after human validation; preserve the
  previous validated reference until its replacement is explicitly approved.
- Include a shared yellow preview banner on every mockup, including the index,
  displaying exactly: **⚠ WARNING — THIS IS NOT THE ACTUAL APPLICATION**.
  Include a link back to the mockup index in this banner except on the index
  itself. Mark the banner explicitly in the source with
  `DO NOT IMPLEMENT THIS BANNER`. It is preview-only and excluded from the
  application's visual and functional fidelity contract. Place the full-width
  banner above the mockup interface, with styling deliberately independent
  of the application theme.
- Present the index as a gallery with direct access to every reference screen.
  Link navigation to actual existing mockups where available instead of
  duplicating screens or recreating fake destinations.
- Simulate only interactions and states needed for UX validation; do not
  recreate the complete application or its business logic. Use synthetic data
  exclusively. Each reload restores a deterministic initial state. Mockups
  must be viewable without the application backend; do not call business APIs,
  use persistent storage or perform real operations. Fidelity concerns
  validated visual, editorial and UX behavior, not architectural equivalence.

## Phase 1 — Mockup

Create or modify a high-fidelity HTML/CSS mockup with relevant interactions
and states. Present the mockup for explicit human validation before any
implementation based on it. If changes are requested, revise the mockup and
obtain explicit validation of the revised version.

## Phase 2 — Implementation and fidelity verification

After explicit validation of the mockup and authorization to implement, use
the validated mockup, excluding the preview-only banner and its navigation,
as the graphical, ergonomic, editorial and functional source of truth. Reuse its HTML structures and CSS as much as possible,
regardless of the implementation framework.

- Preserve dimensions, spacing, alignment, colors, typography and responsive
  behavior.
- Preserve exact text, including labels, descriptions, tooltips, messages,
  capitalization and punctuation.
- Preserve interactions and all relevant states.
- Do not invent, reword, add or remove anything without prior validation. Do
  not add technical data absent from the mockup.
- Report incompatibilities instead of improvising. Present spontaneous
  improvements as proposals requiring validation before incorporation.

Compare the mockup and implementation sources and perform necessary functional
checks. Do not take systematic screenshots or run costly automated visual
audits. Static comparison cannot establish pixel-perfect rendering. Request
final human visual validation and provide a short report of corrections and
remaining divergences.

In HEADLESS mode, defer incompatibilities requiring human validation and
continue independent authorized tasks. Do not bypass either validation phase.

# Commands

## !prototype

Create or update a separately viewable HTML/CSS prototype of the requested scope.
For an existing application, inspect and reuse its components, layout, styling,
assets, and frontend libraries where feasible. For an existing prototype, derive
a revised candidate from the application when synchronization is requested; keep
the validated reference unchanged until the human approves its replacement.
Never legitimize unapproved divergences. For a new project with no selected
stack, use native HTML/CSS and minimal JavaScript by default. Discuss a new
JavaScript library with the human only if actually needed; respect the agreed
stack. Use synthetic data, relevant states and interactions. Do not change
functional application code while preparing the prototype.
