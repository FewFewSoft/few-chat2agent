# Few chat to agent

The missing link between AI chatbots and coding agents.

**Why choose one when both work better together?**

Apache 2.0 ([license](LICENSE)).

Supported combination: ChatGPT and Codex CLI on a Linux worker.

Discuss your project with ChatGPT, then let it orchestrate Codex through
[Remote Desktop Commander](https://github.com/wonderwhy-er/DesktopCommanderMCP).

## Architecture

![Architecture](docs/assets/architecture.svg)

## Requirements

Prepare a Linux (Debian) worker account with Bash, `dirname`, Git, uv, Python
3.11 or newer, readable Linux procfs, NVM with a default Node.js and npm,
and an installed, authenticated Codex CLI. Connect Remote Desktop Commander
on the ChatGPT side. Persistent mode requires a reachable systemd user manager
and `/usr/bin/bash` (also required by the hook). tmux is optional for live inspection.

Remote commands and coding agents operate with the worker account's permissions.
Consider the consequences before sharing credentials or connection tokens or
granting access to sensitive resources.

## Getting started

1. From the checkout root, run `uv tool install --editable .` to install the tool.
   Keep the checkout in place and the uv tool executable directory on PATH.
   Run `few-chat2agent --version` to display the installed version.
   Run `few-chat2agent` to check requirements. Persistent-only checks may fail
   on a one-shot worker.
2. Choose a startup mode and follow its human terminal instructions:
   - [One-shot](docs/one-shot-startup.md): temporary foreground session.
   - [Persistent](docs/persistent-setup.md): SSH reminder and systemd user service.

Once connected, give ChatGPT the [system prompt](chatbot/SYSTEM_PROMPT.md)
using the absolute path displayed by the startup command.
You can then discuss your project and ask ChatGPT to coordinate implementation
with Codex.

## Configuration

Copy the [commented configuration sample](conf.samples/few-chat2agent.jsonc)
into `conf/` at the checkout root and customize it there. Keep local settings private.
See [advanced Codex rules](docs/advanced-codex-rules.md) for native command restrictions.

## Uninstall

Wait for worker activities to finish. From your human terminal, run:

```bash
few-chat2agent uninstall
```

After successful removal of the managed reminder and service, remove the Python tool separately:

```bash
uv tool uninstall few-chat2agent
```

Stopping the service disconnects Remote Desktop Commander.
Uninstall preserves the checkout, configuration, local npm installation, credentials,
backups and coordination data. Resolve any reported ambiguity or refusal before retrying.
