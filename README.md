# Few chat to agent

The missing link between AI chatbots and coding agents.

**Why choose one when both work better together?**

<p align="center">
  <img src="assets/references/elfew-agent-supervisor.png" alt="Elfew coordinating AI chatbots and coding agents" width="480">
</p>

Supported setup: ChatGPT + Codex CLI + Linux. The local control plane is engine-neutral; Codex is the currently supported execution engine.

Discuss your project with ChatGPT, then let it orchestrate Codex through
[Remote Desktop Commander](https://github.com/wonderwhy-er/DesktopCommanderMCP).

## Features

- Chatbot-driven coding agent orchestration.
- Interactive task monitoring and optional asynchronous notifications.
- Local SQLite-backed orchestration over a private Unix socket.
- Two independent persistent user services: the control plane and Desktop Commander.
- Optional collaboration workflows.

## Architecture

![Architecture](architecture.svg)

## Security considerations

Remote commands and coding agents operate with the worker account's permissions.

Remote Desktop Commander provides AI chatbots with remote command execution and filesystem access. From a security perspective, this may resemble a backdoor, although access is explicitly authorized by the user. This is a deliberate trade-off that enables the workflow.

The following table provides a brief, non-exhaustive overview of possible worker isolation strategies and their main trade-offs.

| Tier | Worker environment | Pros | Cons | Main risks |
| --- | --- | --- | --- | --- |
| **−1** | Personal host account (strongly discouraged) | No additional setup | No dedicated isolation | Personal data exposure; credential compromise; unintended modification of personal files |
| **0** | Dedicated, unprivileged user account | Simple; low overhead | Shared operating system and network | Privilege escalation; access to shared resources; private network exposure |
| **1** | Isolated container with restricted network access; no privileged access, Docker socket access or sensitive host mounts | Lightweight; reproducible; disposable | Shared host kernel; additional configuration | Container escape; unsafe mounts or permissions; network misconfiguration |
| **2** | Dedicated VM with an external firewall restricting access to the host and private network (recommended) | Stronger isolation; independent OS; easy recovery with snapshots | Higher resource usage; additional maintenance | Hypervisor escape; unsafe host integration; firewall misconfiguration |

Tier numbering is an arbitrary, illustrative classification. Higher tiers suggest stronger isolation, but actual security depends on implementation and configuration.

**Consider the consequences before sharing credentials,
accounts or connection tokens, or granting access to
sensitive resources.**

Securing the worker is the user's responsibility. Detailed security
configuration is intentionally left outside the scope of this project.
Ask your preferred AI chatbot for guidance on securing your worker environment.

## Requirements

Use a dedicated, unprivileged worker account on a host, virtual machine or container.

| Component | Requirement | Tested version |
| --- | --- | --- |
| Linux distribution | Linux | Debian 13 (trixie) |
| Python | Python ≥ 3.11 with Linux `pidfd` support | 3.13.5 |
| Bash | Required | 5.2.37 |
| tmux | Required | 3.5a-3 |
| Git | Required | 2.47.3 |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Required | 0.11.13 |
| [nvm](https://github.com/nvm-sh/nvm#installing-and-updating) | Required | 0.40.4 |
| [Node.js](https://nodejs.org/en/download) | Latest LTS recommended, selected as nvm default | 26.13.1 |
| npm | Required | 11.20.0 |
| [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) | Installed and authenticated | N/A |
| [Remote Desktop Commander](https://desktopcommander.app/help/getting-started/what-is-desktop-commander) | Installed using nvm and authenticated | N/A |
| systemd user manager | Required for persistent setup | 257.13 |

Debian 13 (trixie) is the reference Linux distribution. The listed versions reflect prior worker qualification, not a new end-to-end qualification of the control plane. Tested versions are not strict version pins.

ChatGPT requires the [Remote Desktop Commander plugin](https://chatgpt.com/plugins/remote-desktop-commander).

## Getting started

For a smooth, non-interactive workflow, configure Codex permissions in `~/.codex/config.toml` according to your worker's isolation level and intended usage. Few chat to agent does not change this file.

For example, to allow edits within the workspace without interactive approvals:

```toml
sandbox_mode = "workspace-write"
approval_policy = "never"
```

If your tasks require network access, consider enabling `network_access` under `[sandbox_workspace_write]`, subject to your worker's network restrictions. Overly restrictive permissions can prevent handoffs from completing. See [Codex approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security) for more information. For additional native Codex settings, refer to the official [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference).

1. Clone this repository.
2. Run `uv tool install --python /usr/bin/python3 --editable .` to install the tool.
3. Optionally inspect the plan with `few-chat2agent setup --dry-run`.
4. Run `few-chat2agent setup` from your terminal. Confirm first-time commissioning; setup installs the reminder and enables and starts both user services. Already active services are not implicitly restarted.
5. Reconnect via SSH and copy the login banner instructions into ChatGPT.

Use your distribution's system Python 3 with `pidfd` support: some alternative builds lack the functions required for safe task cancellation.

You can then discuss your project and ask ChatGPT to coordinate implementation
with Codex.

## Task monitoring

Run `few-chat2agent monitor` in your SSH terminal to see active tasks,
recent completions, and available Codex quota information.

**This is the recommended way to monitor asynchronous tasks.**

![Task monitor showing Codex quotas, active work, and recent completions](assets/monitor.png)

## Configuration

Copy the [commented configuration sample](conf.samples/few-chat2agent.jsonc) into `conf/` at the checkout root and customize it there.

I personally use GPT-6.2 Sol with medium reasoning effort for both ChatGPT and Codex. This is my preferred balance between quality, responsiveness and quota consumption.

Explicitly selecting a model helps avoid unexpected changes in quota consumption.

**Ask your preferred AI chatbot for guidance on which model might be best for your workflow.**

The SSH login banner displays the selected engine’s available model catalog and both service states. While a service is starting or stopping, it suggests `journalctl --user -u UNIT -f` (Ctrl+C stops following logs).

## Third-party services

Few chat to agent is an independent project and is not affiliated with OpenAI or Desktop Commander.

At the time of writing, Desktop Commander Remote offers 10,000 free tool calls per month. Continued usage beyond this limit before the monthly reset requires a paid subscription, separate from your AI chatbot subscription.

These limits are indicative and subject to change by the service provider. See [Desktop Commander plans and limits](https://desktopcommander.app/help/account-billing/plans-and-tool-call-limits) for current information.

## Uninstall

Wait for worker activities to finish. From your human terminal, run:

```bash
few-chat2agent uninstall
```

After successful removal of the managed reminder and both user services (stop, disable, remove), remove the Python tool separately:

```bash
uv tool uninstall few-chat2agent
```

Stopping Desktop Commander disconnects remote access.
Uninstall preserves the checkout, configuration, local npm installation, credentials, SQLite database, backups, history and coordination data. Resolve any reported ambiguity or refusal before retrying.

## License

- Software: [Apache 2.0](LICENSE).
- Original FewFewSoft artwork and art direction: [CC BY-SA 4.0](assets/references/LICENSE).
