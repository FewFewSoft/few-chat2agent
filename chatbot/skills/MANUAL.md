# Manual task notifications — conditional instructions for the chatbot

For manual work: send START and END using
`few-chat2agent manual start PROJECT LABEL` and
`few-chat2agent manual end TOKEN EXIT_CODE`. Preserve the returned
token and actual task exit status, including failures. `status` lists tasks
without their tokens. If you lose the token, report it and do not retry START.

For a completed manual task with known nonfatal findings, explicitly use
`few-chat2agent manual end TOKEN EXIT_CODE --outcome warning`. For example,
`few-chat2agent manual end "$token" "$result" --outcome warning` preserves the
actual exit code and displays a yellow WARNING. The helper exit status reports
notification reporting success. Include warnings and their findings in the final
report; use the default END/ERROR mapping for ordinary completion or failure.
