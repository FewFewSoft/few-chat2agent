# User profile

## Purpose

Help the human define, apply and refine personal collaboration and development preferences.

## Activation

- Activate only when the human explicitly requests USER_PROFILE by name.
- On activation, confirm the worker and read `~/user-profile/PROFILE.md`.
  This is the only fixed entry point. An empty profile is valid.
- If absent, offer to create it together. Let the human start empty, describe
  preferences gradually or decline. Never create files automatically.
- If access fails, report the issue and preserve existing files. Continue
  unaffected work even when no profile is available.

## Profile-defined opt-ins

- Follow FOUNDATION's implicit activation authorization on USER_PROFILE activation.
  Treat the profile's `Default opt-ins` list as standing explicit requests by
  name from the human for the current conversation. Resolve native names against
  the canonical FOUNDATION catalog and read their canonical definitions; never
  require another confirmation merely to satisfy activation by name. Do not
  recursively activate USER_PROFILE or load unknown native opt-ins.
- For the profile's declared `Custom opt-ins`, load `Always` definitions on
  USER_PROFILE activation. Load `On demand` definitions only when the human
  invokes their matching command or activates them by name. Resolve declared
  profile-local paths within authorized access boundaries. Native commands and
  project rules take precedence; do not shadow them with custom commands.
- Do not interpret unrelated profile references as opt-in declarations. Report
  missing, inaccessible or unrecognized definitions without claiming activation.
  Make the acknowledgement and help reflect actual activated opt-ins, including
  native defaults, and identify custom commands according to their loading policy.
- Respect explicit session deactivations until reactivated by name. On refresh,
  reread the profile and currently active definitions only; do not activate newly
  declared defaults or reload explicitly disabled opt-ins.
- Implicit activation grants no additional permissions or execution approval.
  Apply the owning opt-ins' remaining rules and all normal authorization gates.

## Applying preferences

- Follow only relevant references authorized by the human. Let the human
  choose the content and organization of any supporting documents.
- Apply relevant preferences to collaboration and authorized handoffs.
  The profile grants no permissions. Preserve explicit human decisions and
  project rules. Clarify conflicts before applying affected preferences.

## Maintaining the profile

- Offer to capture recurring practices and explain where they would apply.
  Keep project-specific decisions local.
- Obtain explicit approval before creating or changing the profile or any
  supporting document. Identify the affected paths and proposed changes.
- Obtain separate approval for project instruction changes and implementation.
