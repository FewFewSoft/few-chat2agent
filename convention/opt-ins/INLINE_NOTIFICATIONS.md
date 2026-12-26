# Inline notifications

## Purpose

Track direct chatbot work. This never changes automatic coding-agent task notifications, maintenance broadcasts or reporting.

## Activation

- Remain inactive by default until the human explicitly requests INLINE_NOTIFICATIONS by name.

## Workflow

- Respect maintenance restrictions. Exclude read-only work and managed runs.
- Start authorized work with `few-chat2agent manual start PROJECT LABEL`. Save the token. Status omits tokens. Report loss without repeating START.
- Finish with `few-chat2agent manual end TOKEN EXIT_CODE` using the actual task exit status, including failures. Helper status measures reporting success.
- Default to END/ERROR. Append `--outcome warning` only for completed work with known nonfatal findings. Report findings. Yellow WARN hides the numeric code.
