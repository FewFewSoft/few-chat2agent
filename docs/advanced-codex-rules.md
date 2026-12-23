# Advanced Codex rules

Configure optional native Codex CLI command restrictions on the worker.
Few chat to agent does not install these rules.

## Configuration

For local Codex CLI, the worker account's usual user rules file is
`~/.codex/rules/default.rules`. When the worker sets a custom `CODEX_HOME`,
use `$CODEX_HOME/rules/default.rules`. Create the file if needed, then add a
Starlark entry. This example denies matching `docker` requests under Codex's
execution policy.

```python
prefix_rule(
    pattern=["docker"],
    decision="forbidden",
    justification="Docker is not allowed on this worker.",
)
```

Restart Codex after configuring rules. A more permissive matching rule cannot override a
matching `forbidden` rule. Few chat to agent installs no native rules. Codex
loads rules from its own active configuration layers, including trusted
project layers. [Native Codex rules reference](https://learn.chatgpt.com/docs/agent-configuration/rules)

## Troubleshooting

- For a native policy rejection, confirm the worker account, effective Codex
  home, and active rules layers. With a CLI version that supports the checker,
  inspect the decision without executing the target command.

  ```bash
  codex execpolicy check --pretty --rules ~/.codex/rules/default.rules -- docker version
  ```

  Substitute the actual file path for a custom Codex home. Pass multiple
  `--rules` flags to check multiple files. For an unexpected match or
  nonmatch, check the exact argument prefix and how Codex evaluates compound
  commands. Managed policy may independently restrict a request.
Native rules govern the command requests Codex evaluates under its execution
policy. Enforcement across scripts, other processes, and launchers requires
OS permissions and isolation.
