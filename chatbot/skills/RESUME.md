# Coding agent session resumption — conditional instructions for the chatbot

When the human asks to continue or correct earlier coding agent work, consider resuming
that coding agent session rather than starting a new one. Use the public `few-chat2agent run` optional
`--resume SESSION_ID` argument only with an explicitly identified, valid session ID
from the relevant prior task; never guess an ID, resume an unrelated session,
or silently fall back to a fresh session if resumption fails. If the ID is
unknown, ask the human or use an explicitly authorized lookup of task metadata.
Treat a resumed session as potentially stale: supply a clear new task describing
current intent via `--task TEXT` or `--task-file FILE` and instruct the coding agent to re-check repository state and AGENTS.md.
Declare every external dependency for the new task with `--repo-ro NAME`
or `--repo-rw NAME` before the prompt source, even if it was selected earlier.
Use existing directory basenames under the worker account's HOME and report
missing or invalid repositories. Keep nested handoffs within the current
scope and declare each dependency and mode explicitly. Follow the external repository rules in [SYSTEM_PROMPT.md](../SYSTEM_PROMPT.md).
Do not resume a session with another active task, and do not infer permission to
commit, push, or edit additional repositories from session history. Keep the
same asynchronous handoff and START/END notification rules as fresh tasks.
