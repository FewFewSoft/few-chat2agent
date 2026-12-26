# Inline notifications

## Purpose

Track authorized direct chatbot work through task notifications.

## Activation

This opt-in extends [FOUNDATION.md](../FOUNDATION.md). Activate it only when the
human explicitly requests INLINE_NOTIFICATIONS by name. It is inactive by default,
and activation alone authorizes no work. Retain the selection in conversation
only until the human deactivates it or changes scope.

## Workflow

For authorized direct chatbot work (not read-only consultation or managed
coding-agent runs), follow project-specific maintenance restrictions, then send
START and END through the verified CLI using
`few-chat2agent manual start PROJECT LABEL` and
`few-chat2agent manual end TOKEN EXIT_CODE`. Preserve the returned token and
actual task exit status, including failures. `status` lists tasks without their
tokens. If the token is lost, report it and do not retry START.

For completed manual work with known nonfatal findings, explicitly use
`few-chat2agent manual end TOKEN EXIT_CODE --outcome warning`. For example,
`few-chat2agent manual end "$token" "$result" --outcome warning` preserves the
actual exit code and displays a yellow WARN without the numeric code. The
helper exit status describes successful notification reporting. Include warnings and their findings in the final
report; use the default END/ERROR mapping for ordinary completion or failure.

This opt-in never changes automatic coding-agent task notifications, mandatory
project-specific maintenance broadcasts, or normal conversation reporting.
